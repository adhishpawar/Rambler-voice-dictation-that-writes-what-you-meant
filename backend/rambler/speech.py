"""Speech in, events out: voice detection, utterance boundaries and one ASR connection for one speaker."""
from __future__ import annotations

import asyncio
import collections
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from .asr_base import ASRAdapter
from .endpointer import Endpointer
from .problems import Problem
from .runs import Run, Utterance
from .usage import current_utterance
from .vad import VAD

PREROLL_FRAMES = 10                      # ~300 ms of audio kept so the first syllable is not clipped


@dataclass
class SpeechEvent:
    """`started` comes once there is enough speech not to be noise, so an `ignored` burst never starts.
    An utterance ends with exactly one `final` or `ignored`."""
    kind: Literal["started", "partial", "final", "ignored", "status"]
    utt: Utterance | None = None
    text: str = ""
    problem: Problem | None = None
    complete: bool = True                # False: the words were lost, not merely empty


class SpeechPipeline:
    def __init__(self, asr_factory: Callable[[], ASRAdapter], vad: VAD,
                 emit: Callable[[SpeechEvent], Awaitable[None]], *, short_ms: int, long_ms: int,
                 min_speech_ms: int, commands: bool):
        self._factory, self._vad, self._emit = asr_factory, vad, emit
        self._min_speech_ms, self._commands = min_speech_ms, commands
        self._ep = Endpointer(short_ms, long_ms, min_speech_ms)
        self._asr = asr_factory()
        self._preroll: collections.deque[tuple[bytes, int]] = collections.deque(maxlen=PREROLL_FRAMES)
        self._utts: collections.deque[Utterance] = collections.deque()
        self._pump: asyncio.Task | None = None
        self._run: Run | None = None
        self._announced = False

    @property
    def started(self) -> bool:
        """Whether there is a live speech connection."""
        return self._pump is not None

    @property
    def speaking(self) -> bool:
        return self._ep.speaking

    @property
    def outstanding(self) -> list[Utterance]:
        return list(self._utts)

    async def start(self, run: Run) -> None:
        """Begin a run. Connects if there is no connection; a connection error propagates."""
        if self._pump is None:
            await self._asr.connect()
            self._pump = asyncio.create_task(self._pump_events(self._asr))
        self._run = run
        self._ep.reset()
        self._preroll.clear()

    async def feed(self, frame: bytes, at_ms: int = 0, seq: int = 0, command_mode: bool = False) -> None:
        if self._pump is None or self._run is None:
            return
        frame_ms = max(1, len(frame) // 32)                    # PCM16 @ 16 kHz = 32 bytes/ms
        ev = self._ep.feed(self._vad.is_speech(frame), frame_ms)
        self._preroll.append((frame, seq))
        utt = self._utts[-1] if self._utts else None
        if ev == "start":
            utt = self._run.new_utterance()
            utt.command_mode = command_mode
            utt.start_ms, utt.first_seq = at_ms, self._preroll[0][1]
            self._utts.append(utt)
            self._announced = False
            await self._asr.activity_start()
            for f, _ in list(self._preroll):
                await self._asr.send_audio(f)
            self._preroll.clear()
        elif self._ep.speaking or ev in ("end", "drop"):
            await self._asr.send_audio(frame)
            self._preroll.clear()
        if utt and (self._ep.speaking or ev == "end"):
            utt.end_ms = at_ms + frame_ms - self._ep.silence_ms
            if not self._announced and self._ep.speech_ms >= self._min_speech_ms:
                self._announced = True
                await self._emit(SpeechEvent("started", utt))
        if ev in ("end", "drop"):
            await self._end_utterance(ev == "drop")

    async def finish(self) -> None:
        """Close an utterance that is still open; its text follows as usual."""
        if self._ep.speaking:
            await self._end_utterance(False)
            self._ep.reset()
        self._preroll.clear()

    async def close(self) -> None:
        if self._pump:
            self._pump.cancel()
            self._pump = None
        try:
            await self._asr.close()
        except Exception:
            pass

    async def _end_utterance(self, dropped: bool) -> None:
        utt = self._utts[-1] if self._utts else None
        if utt:
            utt.dropped = dropped
            utt.speech_end = time.monotonic() - self._ep.silence_ms / 1000
        token = current_utterance.set(utt)          # the ASR cost of this audio belongs to it
        try:
            await self._asr.activity_end()
        finally:
            current_utterance.reset(token)

    async def _pump_events(self, source: ASRAdapter) -> None:
        async for ev in source.events():
            if ev.kind == "partial":
                if self._commands:
                    self._ep.update_partial(ev.text)
                await self._emit(SpeechEvent("partial", self._utts[0] if self._utts else None, ev.text))
            elif ev.kind == "final":
                utt = self._utts.popleft() if self._utts else None
                kind = "ignored" if utt and utt.dropped else "final"
                # Noise needs no transcript, so nothing is missing without one.
                await self._emit(SpeechEvent(kind, utt, ev.text, complete=ev.complete or kind == "ignored"))
            elif ev.kind == "status":
                if ev.text == "error":
                    await self._abandon()
                await self._emit(SpeechEvent("status", text=ev.text, problem=ev.problem))

    async def _abandon(self) -> None:
        """The speech connection is gone for good; the next start() opens a new one."""
        self._pump, self._asr = None, self._factory()
        self._ep.reset()
        while self._utts:
            await self._emit(SpeechEvent("ignored", self._utts.popleft(), complete=False))
