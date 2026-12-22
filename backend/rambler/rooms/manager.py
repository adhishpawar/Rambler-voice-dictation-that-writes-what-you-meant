"""All live sessions: codes, seats, speakers, and what happens after a restart or when everybody has gone."""
from __future__ import annotations

import asyncio
import collections
import hashlib
import logging
import secrets
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field

from ..asr_base import ASRAdapter
from ..config import get_settings
from ..processor import ContentProcessor
from ..runs import Run
from ..speech import SpeechPipeline
from ..usage import UsageTracker
from ..vad import VAD
from .room import Outbox, Room
from .store import RoomStore
from .uplink import Speaker

log = logging.getLogger("rambler.rooms")
MAX_PEOPLE = 3
CODES = [f"{n:04d}" for n in range(10_000)]
COLOURS = ("cyan", "violet", "mint")
WRONG_CODES, WRONG_WINDOW_MS = 5, 60_000
SEAT_MS, EMPTY_MS = 120_000, 600_000         # offline before the seat is free; empty before the session ends
LAST_WORDS_S = 15                            # audio that is still waiting when a session ends


class RoomError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


FULL = "This session is full (3 people)."
UNKNOWN_CODE = "That code isn't active. Check it with the host."


def digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


@dataclass
class Live:
    room: Room
    speakers: dict[int, Speaker] = field(default_factory=dict)       # kept after someone leaves, for the cost
    boxes: dict[int, Outbox] = field(default_factory=dict)           # the one connection of each person
    offline_since: dict[int, int] = field(default_factory=dict)
    empty_since: int = 0
    ending: asyncio.Task | None = None


class RoomManager:
    def __init__(self, store: RoomStore, processor_factory: Callable[[], ContentProcessor],
                 asr_factory: Callable[[], ASRAdapter], vad_factory: Callable[[], VAD], tracker: UsageTracker,
                 now: Callable[[], int]):
        self.store, self.now = store, now
        self.live: dict[int, Live] = {}
        self._processor_factory, self._asr_factory, self._vad_factory = processor_factory, asr_factory, vad_factory
        self._tracker = tracker
        self._wrong: dict[str, collections.deque[int]] = {}
        self._clock: asyncio.Task | None = None
        self._background: set[asyncio.Task] = set()

    # ---- lifecycle ---------------------------------------------------------
    async def start(self) -> None:
        for row in self.store.live_rooms():
            live = self._open(row)
            for p in self.store.participants(row["id"]):
                if p["left_at"] is None:
                    self._seat(live, p)
            await live.room.recover()
        self._clock = asyncio.create_task(self._tick_forever())

    async def close(self) -> None:
        if self._clock:
            self._clock.cancel()
        for task in self._background:
            task.cancel()
        await self.settled()
        for live in self.live.values():
            for sp in live.speakers.values():
                await sp.close()
            await live.room.close()
        self.live.clear()
        self.store.close()

    async def _tick_forever(self) -> None:
        while True:
            await asyncio.sleep(1)
            try:
                await self.tick()
            except Exception:                              # noqa: BLE001 - must keep running
                log.exception("housekeeping failed")

    def _start(self, work: Coroutine) -> None:
        task = asyncio.create_task(work)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def settled(self) -> None:
        await asyncio.gather(*self._background, return_exceptions=True)

    async def tick(self) -> None:
        """Never waits for one person's audio: the others need their turn."""
        now = self.now()
        for room_id, live in list(self.live.items()):
            for sp in live.speakers.values():
                sp.tick()
            for pid, since in list(live.offline_since.items()):
                if now - since >= SEAT_MS:
                    self._start(self.leave(live, pid))
            if live.boxes:
                live.empty_since = now
            elif now - live.empty_since >= EMPTY_MS and live.ending is None:
                self._start(self.end(room_id))

    # ---- sessions ----------------------------------------------------------
    async def create(self, title: str, name: str, device: str) -> tuple[Live, str]:
        used = {live.room.code for live in self.live.values()}
        free = [c for c in CODES if c not in used]
        if not free:
            raise RoomError(503, "Too many live sessions. End one first.")
        room_id = self.store.create_room(title, secrets.choice(free), self.now())
        live = self._open(self.store.room(room_id))
        await live.room.log("created", title=title)
        return live, await self._add(live, name, device, is_host=True)

    async def join(self, code: str, name: str, device: str, address: str) -> tuple[Live, str]:
        now, wrong = self.now(), self._wrong.setdefault(address, collections.deque())
        while wrong and now - wrong[0] >= WRONG_WINDOW_MS:
            wrong.popleft()
        if len(wrong) >= WRONG_CODES:
            raise RoomError(429, "Too many wrong codes. Try again in a minute.")
        live = next((x for x in self.live.values() if x.room.state == "open" and x.room.code == code), None)
        if live is None:
            wrong.append(now)
            raise RoomError(404, UNKNOWN_CODE)
        return live, await self._add(live, name, device, is_host=False)

    def person(self, room_id: int, token: str) -> dict | None:
        return self.store.participant_by_token(room_id, digest(token)) if token else None

    async def end(self, room_id: int) -> None:
        """Wait for the last words, store the end and disconnect everybody. Safe to call more than once."""
        live = self.live.get(room_id)
        if live is None:
            return
        if live.ending is None:
            live.ending = asyncio.create_task(self._end(live))
        await asyncio.shield(live.ending)

    async def _end(self, live: Live) -> None:
        try:
            await asyncio.wait_for(asyncio.gather(*(sp.finish() for sp in live.speakers.values())),
                                   LAST_WORDS_S)
        except asyncio.TimeoutError:
            log.warning("room %s: some audio was still waiting when the session ended", live.room.id)
            for sp in live.speakers.values():
                await sp.give_up()
        await live.room.end()
        for box in live.boxes.values():
            box.close(1000)
        live.boxes.clear()                                 # audio on its way is not read any more
        for sp in live.speakers.values():
            await sp.close()
        await live.room.close()
        self.live.pop(live.room.id, None)

    async def delete(self, room_id: int) -> None:
        await self.end(room_id)
        self.store.delete_room(room_id)

    # ---- people ------------------------------------------------------------
    async def _add(self, live: Live, name: str, device: str, is_host: bool) -> str:
        self._check_seat(live)
        known = {p["name"].casefold() for p in self.store.participants(live.room.id)}
        unique, n = name, 2
        while unique.casefold() in known:
            unique, n = f"{name} ({n})", n + 1
        taken = {p["colour"] for p in live.room.people()}
        colour = next((c for c in COLOURS if c not in taken), COLOURS[0])
        token = secrets.token_urlsafe(24)
        pid = self.store.add_participant(live.room.id, unique, colour, digest(token), digest(device), is_host, self.now())
        self._seat(live, self.store.participant_by_token(live.room.id, digest(token)))
        await live.room.log("joined", pid, name=unique)
        return token

    async def take_seat(self, live: Live, p: dict) -> None:
        """Someone who left, or was offline for long, is back with their old token."""
        if p["left_at"] is not None:
            self._check_seat(live)
            self.store.set_left(p["id"], None)
            self._seat(live, p)
            await live.room.log("joined", p["id"], name=p["name"])

    async def leave(self, live: Live, participant_id: int) -> None:
        if live.offline_since.pop(participant_id, None) is None and participant_id not in live.boxes:
            return
        if box := live.boxes.pop(participant_id, None):
            live.room.detach(box)
            box.close(1000)
        self.store.set_left(participant_id, self.now())
        live.room.remove_person(participant_id)
        live.speakers[participant_id].connected = False
        await live.room.log("left", participant_id)
        await live.speakers[participant_id].finish()

    @staticmethod
    def _check_seat(live: Live) -> None:
        if len(live.room.people()) >= MAX_PEOPLE:
            raise RoomError(409, FULL)

    def _seat(self, live: Live, p: dict) -> None:
        live.room.add_person(p)
        live.offline_since[p["id"]] = self.now()
        if p["id"] not in live.speakers:
            live.speakers[p["id"]] = Speaker(live.room, self.store, p["id"], self._pipeline,
                                             Run(self._tracker, get_settings().usd_inr), self.now, p["joined_at"])

    def _open(self, row: dict) -> Live:
        live = Live(Room(self.store, row, self._processor_factory(), self.now), empty_since=self.now())
        self.live[row["id"]] = live
        return live

    def _pipeline(self, emit) -> SpeechPipeline:
        s = get_settings()
        return SpeechPipeline(self._asr_factory, self._vad_factory(), emit, short_ms=s.short_silence_ms,
                              long_ms=s.long_silence_ms, min_speech_ms=s.min_speech_ms, commands=False)
