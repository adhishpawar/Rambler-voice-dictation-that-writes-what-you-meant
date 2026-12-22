"""One live shared session. Everything that changes the transcript passes through one queue and one worker,
which stores the change first and then shows it to everybody."""
from __future__ import annotations

import asyncio
import collections
import logging
from collections.abc import Callable
from typing import Any

from ..fastpath import sentence_case
from ..normalize import strip_fillers
from ..processor import ContentProcessor
from ..record_check import clean_for_record
from ..runs import Utterance
from ..speech import SpeechEvent
from ..usage import current_utterance
from .store import Message, RoomStore

log = logging.getLogger("rambler.room")
PARTIAL_EVERY_MS = 500
LATE_MS = 3000
MAX_UNSENT = 2000
MAX_EDIT = 5000
SAVE_PROBLEM = {"type": "problem", "code": "storage", "title": "The session could not be saved",
                "hint": "Check the free disk space on the computer that runs Rambler.", "blocking": False}


class Outbox:
    """What one device still has to receive. Changes are kept in order; of a partial, the people list or an
    audio confirmation only the newest is worth sending."""

    def __init__(self) -> None:
        self._queue: collections.deque[dict] = collections.deque()
        self._latest: dict[Any, dict] = {}
        self._ready = asyncio.Event()
        self.overflowed = False
        self.close_code: int | None = None           # set: send what is queued, then close with this code

    def push(self, msg: dict) -> None:
        kind = msg["type"]
        if kind in ("partial", "people", "ack"):
            self._latest[(kind, msg.get("id"))] = msg
        else:
            if kind == "message":
                self._latest.pop(("partial", msg["id"]), None)
            self._queue.append(msg)
            self.overflowed = self.overflowed or len(self._queue) > MAX_UNSENT
        self._ready.set()

    def close(self, code: int) -> None:
        self.close_code = code
        self._ready.set()

    def pop(self) -> dict | None:
        if self._queue:
            return self._queue.popleft()
        if self._latest:
            return self._latest.pop(next(iter(self._latest)))
        return None

    async def next(self) -> dict | None:
        """The next message; None once the connection should close."""
        while True:
            if self.overflowed:
                return None
            if (msg := self.pop()) is not None:
                return msg
            if self.close_code is not None:
                return None
            self._ready.clear()
            await self._ready.wait()


def as_wire(event: dict) -> dict | None:
    """A stored event as devices see it; None for entries that only matter to the log."""
    m = event.get("message")
    return {"type": "message", "seq": event["seq"], **m} if m else None


class Room:
    def __init__(self, store: RoomStore, row: dict, processor: ContentProcessor, now: Callable[[], int]):
        self.id, self.title, self.code, self.created_at = row["id"], row["title"], row["code"], row["created_at"]
        self.state = "open"
        self.last_seq = store.last_seq(self.id)
        self._store, self._processor, self._now = store, processor, now
        self._messages = {m.id: m for m in store.messages(self.id)}
        self._by_utt: dict[Utterance, Message] = {}
        self._people: dict[int, dict] = {}
        self._boxes: dict[Outbox, int] = {}
        self._partial_at: dict[int, int] = {}
        self._queue: asyncio.Queue = asyncio.Queue()
        self._worker: asyncio.Task | None = None
        self._cleanups: set[asyncio.Task] = set()
        for p in store.participants(self.id):
            if p["left_at"] is None:
                self.add_person(p)

    # ---- people and devices ----------------------------------------------
    def add_person(self, p: dict) -> None:
        self._people[p["id"]] = {"id": p["id"], "name": p["name"], "colour": p["colour"], "connected": False,
                                 "muted": True, "silent": False, "delay_s": 0}
        self._send_people()

    def remove_person(self, participant_id: int) -> None:
        if self._people.pop(participant_id, None):
            self._send_people()

    def set_person(self, participant_id: int, **changes) -> None:
        p = self._people.get(participant_id)
        if p and any(p[k] != v for k, v in changes.items()):
            p.update(changes)
            self._send_people()

    def is_muted(self, participant_id: int) -> bool:
        p = self._people.get(participant_id)
        return p is None or p["muted"]

    def people(self) -> list[dict]:
        talking = {m.participant_id for m in self._by_utt.values()}
        return [{"id": p["id"], "name": p["name"], "colour": p["colour"], "delay_s": p["delay_s"],
                 "state": "offline" if not p["connected"] else "speaking" if p["id"] in talking
                 else "muted" if p["muted"] else "silent" if p["silent"] else "listening"} for p in self._people.values()]

    def _send_people(self) -> None:
        self.broadcast({"type": "people", "people": self.people()})

    def attach(self, participant_id: int) -> Outbox:
        box = Outbox()
        self._boxes[box] = participant_id
        return box

    def detach(self, box: Outbox) -> None:
        self._boxes.pop(box, None)

    def broadcast(self, msg: dict) -> None:
        for box in self._boxes:
            box.push(msg)

    # ---- inputs ------------------------------------------------------------
    async def put(self, participant_id: int, ev: SpeechEvent, audio: tuple[int, int] | None = None) -> None:
        """Returns once the event is stored. `audio` is (stream, last packet no longer needed)."""
        if ev.kind == "partial":
            self._on_partial(participant_id, ev)
        elif ev.kind != "status":
            position = (participant_id, *audio) if audio else None
            await self._do(lambda: self._on_speech(participant_id, ev, position))

    async def edit(self, participant_id: int, message_id: int, text: str) -> bool:
        return bool(await self._do(lambda: self._on_edit(participant_id, message_id, text)))

    async def gap(self, participant_id: int, at_ms: int, seconds: int) -> None:
        m = Message(participant_id, at_ms, at_ms + seconds * 1000, status="gap")
        await self._do(lambda: self._save("gap", {}, m))

    async def log(self, kind: str, participant_id: int | None = None, **payload) -> None:
        await self._do(lambda: self._save(kind, {"participant_id": participant_id, **payload}))

    async def recover(self) -> None:
        """After a restart: devices send unfinished speech again, so its rows go; unfinished cleanups restart."""
        for m in list(self._messages.values()):
            if m.status == "pending":
                self._start_cleanup(m, None)
            elif m.status == "speaking":
                await self._do(lambda m=m: self._finish(m, "removed"))

    async def drain(self) -> None:
        """Wait until the queue is empty and no cleanup is running."""
        while True:
            await self._queue.join()
            if not self._cleanups:
                return
            running = set(self._cleanups)
            await asyncio.gather(*running, return_exceptions=True)
            self._cleanups -= running              # finished tasks may not have removed themselves yet

    async def end(self, wait_s: float = 10.0) -> None:
        if self.state != "open":
            return
        self.state = "ending"
        deadline = asyncio.get_running_loop().time() + wait_s
        while self._by_utt and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.02)
        for utt in list(self._by_utt):
            await self._do(lambda utt=utt: self._finish(self._by_utt.pop(utt), "failed"))
        self.state = "ended"
        await self.drain()
        await self._do(self._on_ended)

    async def close(self) -> None:
        """Stop working without ending the session."""
        for task in (self._worker, *self._cleanups):
            if task:
                task.cancel()
        await asyncio.gather(*(t for t in (self._worker, *self._cleanups) if t), return_exceptions=True)
        self._worker = None

    # ---- the one writer ----------------------------------------------------
    async def _do(self, action: Callable[[], Any]) -> Any:
        if self._worker is None:
            self._worker = asyncio.create_task(self._work())
        done = asyncio.get_running_loop().create_future()
        self._queue.put_nowait((action, done))
        return await done

    async def _work(self) -> None:
        while True:
            action, done = await self._queue.get()
            result = None
            try:
                result = action()
            except Exception:                              # noqa: BLE001 - one bad write must not stop the session
                log.exception("room %s: a change could not be stored", self.id)
                self.broadcast(SAVE_PROBLEM)
            finally:
                if not done.done():
                    done.set_result(result)
                self._queue.task_done()

    def _save(self, kind: str, payload: dict, m: Message | None = None,
              audio: tuple[int, int, int] | None = None) -> None:
        self.last_seq = self._store.save(self.id, kind, payload, self._now(), message=m, audio=audio)
        if m is not None:
            self._messages[m.id] = m
            self.broadcast({"type": "message", "seq": self.last_seq, **m.as_dict()})

    def _finish(self, m: Message, status: str, audio: tuple[int, int, int] | None = None) -> None:
        m.status = status
        self._save("message", {}, m, audio)

    def _on_partial(self, participant_id: int, ev: SpeechEvent) -> None:
        m = self._by_utt.get(ev.utt) if ev.utt else None
        if m and m.id and self._now() - self._partial_at.get(participant_id, -PARTIAL_EVERY_MS) >= PARTIAL_EVERY_MS:
            self._partial_at[participant_id] = self._now()
            self.broadcast({"type": "partial", "id": m.id, "text": ev.text})

    def _on_speech(self, participant_id: int, ev: SpeechEvent, audio: tuple[int, int, int] | None) -> None:
        if self.state == "ended" or ev.utt is None:
            return
        m = self._by_utt.get(ev.utt)
        if m is None:
            m = Message(participant_id, ev.utt.start_ms, late=self._now() - ev.utt.start_ms > LATE_MS)
        if ev.kind == "started":
            self._by_utt[ev.utt] = m                       # first, so that the text finds it if saving fails
            self._send_people()
            self._save("message", {}, m)
            return

        if self._by_utt.pop(ev.utt, None):
            self._send_people()
        m.ended_at = max(m.started_at, ev.utt.end_ms)
        text = ev.text.strip() if ev.kind == "final" else ""
        plain = sentence_case(strip_fillers(text))
        if plain:
            m.raw, m.text = text, plain
            self._finish(m, "pending" if ev.complete else "failed", audio)
            if ev.complete:
                self._start_cleanup(m, ev.utt)
        elif not ev.complete:
            self._finish(m, "failed", audio)
        elif m.id:
            self._finish(m, "removed", audio)
        elif audio:
            self._store.save_audio(*audio)

    def _start_cleanup(self, m: Message, utt: Utterance | None) -> None:
        async def clean() -> None:
            text, accepted = await clean_for_record(self._processor, m.raw)
            await self._do(lambda: self._on_cleaned(m, text, accepted))

        token = current_utterance.set(utt)                 # the task inherits it: the cost is this speaker's
        try:
            task = asyncio.create_task(clean())
        finally:
            current_utterance.reset(token)
        self._cleanups.add(task)
        task.add_done_callback(self._cleanups.discard)

    def _on_cleaned(self, m: Message, text: str, accepted: bool) -> None:
        if m.status == "pending" and not m.edited:         # otherwise the person has corrected it meanwhile
            m.text = text or m.text
            self._finish(m, "clean" if accepted else "raw")

    def _on_edit(self, participant_id: int, message_id: int, text: str) -> bool:
        m = self._messages.get(message_id)
        if self.state == "ended" or m is None or m.participant_id != participant_id \
                or m.status not in ("pending", "clean", "raw", "failed"):
            return False
        old, new = m.text, text.strip()[:MAX_EDIT]
        if new == old:
            return True
        m.edited, m.status = True, "clean" if new else "removed"
        m.text = new
        self._save("edited", {"old": old, "new": new}, m)
        return True

    def _on_ended(self) -> None:
        self._save("ended", {})
        self._store.end_room(self.id, self._now())
        self.code = None
        self.broadcast({"type": "ended"})
