"""Per-connection utterance streaming on top of a (non-streaming) Whisper transcriber."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Protocol

log = logging.getLogger("asr_service")
BYTES_PER_SEC = 16000 * 2


class Transcriber(Protocol):
    def transcribe(self, pcm: bytes, final: bool) -> str: ...


class UtteranceStreamer:
    """start() → feed()* → end(). While active, re-decodes the growing buffer to emit partials;
    end() decodes the whole utterance and emits exactly one final (possibly empty).

    All model calls go through a single-thread executor, so they never run concurrently."""

    def __init__(self, transcriber: Transcriber, emit: Callable[[dict], Awaitable[None]],
                 executor: ThreadPoolExecutor, partial_interval_s: float = 0.5, min_new_audio_s: float = 0.3):
        self.t, self.emit, self.executor = transcriber, emit, executor
        self.interval, self.min_new = partial_interval_s, min_new_audio_s
        self.buf = bytearray()
        self.active = False
        self._gen = 0
        self._task: asyncio.Task | None = None

    async def _decode(self, pcm: bytes, final: bool) -> str:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.executor, self.t.transcribe, pcm, final)

    async def start(self) -> None:
        await self._stop_partials()
        self.buf = bytearray()
        self.active = True
        self._gen += 1
        self._task = asyncio.create_task(self._partial_loop(self._gen))

    def feed(self, pcm: bytes) -> None:
        if self.active:
            self.buf.extend(pcm)

    async def end(self) -> None:
        if not self.active:
            await self.emit({"type": "final", "text": ""})
            return
        self.active = False
        gen = self._gen
        await self._stop_partials()
        pcm = bytes(self.buf)
        text = ""
        if len(pcm) >= BYTES_PER_SEC * 0.1:
            try:
                text = await self._decode(pcm, True)
            except Exception:
                log.exception("final decode failed")
        await self.emit({"type": "final", "text": text.strip()})

    async def _partial_loop(self, gen: int) -> None:
        last = 0
        while True:
            await asyncio.sleep(self.interval)
            n = len(self.buf)
            if n - last < BYTES_PER_SEC * self.min_new:
                continue
            last = n
            try:
                text = (await self._decode(bytes(self.buf[:n]), False)).strip()
            except Exception:
                log.exception("partial decode failed")
                continue
            if text and self.active and gen == self._gen:
                await self.emit({"type": "partial", "text": text})

    async def _stop_partials(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
