"""The audio of one person in a shared session: numbered packets in, speech events for the room out.

A Speaker outlives its network connection. Packets are confirmed twice: `received` once they are here, and
`saved` once no text depends on them any more, i.e. they are not needed even after a restart."""
from __future__ import annotations

import asyncio
import logging
import struct
from collections.abc import Callable
from dataclasses import dataclass

from ..problems import Problem, classify
from ..runs import Run
from ..speech import PREROLL_FRAMES, SpeechEvent, SpeechPipeline
from .room import Room
from .store import RoomStore

log = logging.getLogger("rambler.uplink")
HEADER = struct.Struct("<BII")               # kind, number, capture time in ms since the stream began
AUDIO, PAUSE = 1, 0                          # PAUSE carries no audio: muted, or capture stopped
FRAME_BYTES, FRAME_MS, FRAMES = 960, 30, 3
PACKET_MS = FRAME_MS * FRAMES
KEEP = -(-PREROLL_FRAMES // FRAMES)          # packets that may still become the pre-roll of a sentence
IDLE_MS, OFFLINE_MS = 5_000, 90_000          # an open sentence is closed after this long without audio
RETRY_AFTER_MS = 30_000                      # pause after the speech service has failed for good
CONNECT_TRIES = 8


@dataclass
class _Packet:
    kind: int
    pos: int                                 # like the packet number, but goes on counting over a page reload
    at: int                                  # server time, UTC ms
    pcm: bytes


@dataclass
class _Gap:
    at: int
    seconds: int


class Speaker:
    def __init__(self, room: Room, store: RoomStore, participant_id: int,
                 pipeline_factory: Callable[[Callable], SpeechPipeline], run: Run, now: Callable[[], int],
                 joined_at: int = 0, on_problem: Callable[[Problem], None] = lambda p: None, retry_s: float = 1.0):
        self.room, self.store, self.id, self.run, self._now = room, store, participant_id, run, now
        self.connected = False
        self.on_problem = on_problem
        self.reconnects = self.missing_s = 0
        self.text_delay_ms: int | None = None
        self._joined_at, self._retry_s = joined_at, retry_s
        self._pipe = pipeline_factory(self._on_speech)
        self._stream: int | None = None
        self._base = 0                       # position of packet 0 of the current stream
        self._received = -1                  # number within the stream
        self._floor = -1                     # already saved when the stream was opened
        self._origin = 0
        self._done_pos = -1                  # last position given to the pipeline
        self._storing: list[int] = []        # first positions of sentences whose text is being stored
        self._stored: tuple[int, int] | None = None
        self._last_packet_at = now()
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self._down_until = 0                 # the speech service failed; leave it alone until then
        self._lost_from: int | None = None   # audio since then could not be transcribed
        self._lost_to = 0
        self._over = False                   # the session has ended: start nothing any more

    # ---- connection side (never waits) -------------------------------------
    def open(self, stream: int, origin_ms: int, saved: tuple[int, int] | None) -> int:
        """A device connected. Returns the number of the first packet it should send."""
        self.set_origin(origin_ms)
        if stream != self._stream:
            if self._stream is not None:
                self._put(None)              # the page was reloaded: what it was saying ends here
            self._base += self._received + 1
            self._stream = stream
            self._received = saved[1] if saved and saved[0] == stream else -1
            self._floor = self._received
            if self._done_pos < 0:           # nothing processed yet: earlier packets were, before a restart
                self._done_pos = self._received
        self._last_packet_at = self._now()
        return self._received + 1

    def set_origin(self, origin_ms: int) -> None:
        self._origin = origin_ms

    def receive(self, packet: bytes) -> None:
        if len(packet) < HEADER.size:
            return
        kind, seq, capture_ms = HEADER.unpack_from(packet)
        pcm = packet[HEADER.size:]
        if (kind == AUDIO and not (0 < len(pcm) <= FRAME_BYTES * FRAMES and len(pcm) % 2 == 0)) \
                or (kind == PAUSE and pcm) or kind not in (AUDIO, PAUSE) or seq <= self._received:
            return
        now = self._now()
        at = max(self._joined_at, min(self._origin + capture_ms, now))
        missing = seq - self._received - 1
        if missing:
            seconds = max(1, round(missing * PACKET_MS / 1000))
            self._put(_Gap(max(self._joined_at, at - missing * PACKET_MS), seconds))
        self._received, self._last_packet_at = seq, now
        self._put(_Packet(kind, self._base + seq, at, pcm))
        lag = (now - at - PACKET_MS) // 1000
        self.room.set_person(self.id, silent=False, delay_s=lag if kind == AUDIO and lag >= 3 else 0)

    @property
    def stream(self) -> int | None:
        return self._stream

    @property
    def acks(self) -> dict:
        return {"received": self._received, "saved": self._saved()}

    def take_acks(self) -> dict | None:
        """What to confirm to the device now; None before a stream is open."""
        if self._stream is None:
            return None
        acks = self.acks
        position = (self._stream, acks["saved"])
        if position != self._stored:                 # stored first: after a restart we may ask for the next one
            self.store.save_audio(self.id, *position)
            self._stored = position
        return acks

    def tick(self) -> None:
        """Call about once a second: closes a sentence whose audio has stopped coming."""
        quiet_ms = self._now() - self._last_packet_at
        if self._pipe.speaking and self._queue.empty() and quiet_ms >= (IDLE_MS if self.connected else OFFLINE_MS):
            self._put(None)
        # Unmuted, but nothing arrives: others should not think this person is being recorded.
        self.room.set_person(self.id, silent=self.connected and not self.room.is_muted(self.id) and quiet_ms >= IDLE_MS)

    def stats(self) -> dict:
        total = self.run.snapshot()["total"]
        return {"usd": total["usd"], "speech_s": total["audio_s"], "text_delay_ms": self.text_delay_ms,
                "reconnects": self.reconnects, "missing_s": self.missing_s}

    # ---- lifecycle ---------------------------------------------------------
    async def finish(self) -> None:
        """Close an open sentence once everything received so far is processed."""
        self._put(None)
        await self.idle()

    async def idle(self) -> None:
        await self._queue.join()

    async def give_up(self) -> None:
        """The session ends now: speech that is still waiting is shown as missing."""
        for item in await self._stop():
            if isinstance(item, _Packet) and item.kind == AUDIO:
                self._lost_from = item.at if self._lost_from is None else self._lost_from
                self._lost_to = item.at + PACKET_MS
            elif isinstance(item, _Gap):
                await self._gap(item.at, item.seconds)
        await self._show_lost()

    async def close(self) -> None:
        await self._stop()
        await self._pipe.close()

    async def _stop(self) -> list:
        """Returns what was still waiting."""
        self._over = True
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        left = []
        while not self._queue.empty():               # also releases whoever waits in idle()
            left.append(self._queue.get_nowait())
            self._queue.task_done()
        return left

    # ---- processing --------------------------------------------------------
    def _put(self, item: _Packet | _Gap | None) -> None:
        if self._over:
            return
        if self._task is None:
            self._task = asyncio.create_task(self._work())
        self._queue.put_nowait(item)

    async def _work(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                if isinstance(item, _Packet) and item.kind == AUDIO:
                    await self._audio(item)
                else:                                # a pause, a gap, or None: the sentence ends here
                    await self._pipe.finish()
                    await self._show_lost()
                    if isinstance(item, _Gap):
                        await self._gap(item.at, item.seconds)
            except Exception:                        # noqa: BLE001 - the next packet gets a new chance
                log.exception("participant %s: audio could not be processed", self.id)
            finally:
                if isinstance(item, _Packet):
                    self._done_pos = item.pos
                self._queue.task_done()

    async def _audio(self, p: _Packet) -> None:
        if not self._pipe.started and not await self._connect():
            self._lost_from = p.at if self._lost_from is None else self._lost_from
            self._lost_to = p.at + PACKET_MS
            return
        await self._show_lost()
        for i in range(0, len(p.pcm), FRAME_BYTES):
            await self._pipe.feed(p.pcm[i:i + FRAME_BYTES], p.at + FRAME_MS * (i // FRAME_BYTES), p.pos)

    async def _connect(self) -> bool:
        """Audio waits in the queue meanwhile, so a short network problem loses nothing."""
        if self._now() < self._down_until:
            return False
        for attempt in range(1, CONNECT_TRIES + 1):
            try:
                await self._pipe.start(self.run)
                return True
            except Exception as e:                   # noqa: BLE001
                problem = classify(e)
                log.warning("speech connection failed (%s): %s", problem.code, e)
                if not problem.retryable or attempt == CONNECT_TRIES:
                    break
                await asyncio.sleep(self._retry_s * attempt)
        self._failed(problem)
        return False

    def _failed(self, problem: Problem | None) -> None:
        self._down_until = self._now() + RETRY_AFTER_MS
        if problem:
            self.on_problem(problem)

    async def _show_lost(self) -> None:
        if self._lost_from is not None:
            start, self._lost_from = self._lost_from, None
            await self._gap(start, max(1, round((self._lost_to - start) / 1000)))

    async def _gap(self, at: int, seconds: int) -> None:
        self.missing_s += seconds
        await self.room.gap(self.id, at, seconds)

    async def _on_speech(self, ev: SpeechEvent) -> None:
        if ev.kind == "status":
            if ev.text == "reconnecting":
                self.reconnects += 1
            elif ev.text == "error":
                self._failed(ev.problem)
        elif ev.kind in ("started", "partial") or ev.utt is None:
            await self.room.put(self.id, ev)
        else:
            position = (self._stream or 0, self._saved())        # the pipeline has already let go of this one
            self._storing.append(ev.utt.first_seq)
            try:
                await self.room.put(self.id, ev, position)
            finally:
                self._storing.remove(ev.utt.first_seq)
            if ev.kind == "final":
                self.text_delay_ms = max(0, self._now() - ev.utt.end_ms)

    def _saved(self) -> int:
        """Last packet of this stream that no unfinished sentence needs."""
        needed = [u.first_seq for u in self._pipe.outstanding] + self._storing
        pos = min(needed) - 1 if needed else self._done_pos - KEEP
        return max(self._floor, pos - self._base)
