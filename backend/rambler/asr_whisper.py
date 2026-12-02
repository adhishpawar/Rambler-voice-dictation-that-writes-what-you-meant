"""ASRAdapter that talks to the standalone Whisper service (asr_service/) over WebSocket."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from .asr_base import AsrEvent

log = logging.getLogger("rambler.asr")
BYTES_PER_SEC = 16000 * 2


class WhisperRemoteASR:
    """State flags are updated *before* sending; on any connection failure we reconnect and replay
    the current utterance (start + buffered audio [+ end]), so no speech is lost."""

    def __init__(self, url: str, max_retries: int = 3, backoff_s: float = 0.2, buffer_cap_s: float = 30.0):
        self.url, self.max_retries, self.backoff_s = url, max_retries, backoff_s
        self.cap = int(buffer_cap_s * BYTES_PER_SEC)
        self._ws: ClientConnection | None = None
        self._reader: asyncio.Task | None = None
        self._q: asyncio.Queue[AsrEvent | None] = asyncio.Queue()
        self._buf = bytearray()
        self._in_utt = False
        self._awaiting_final = False
        self._closed = False
        self._recover_lock = asyncio.Lock()

    # ---- lifecycle ------------------------------------------------------
    async def connect(self) -> None:
        await self._open()

    async def close(self) -> None:
        self._closed = True
        if self._reader:
            self._reader.cancel()
        if self._ws:
            await self._ws.close()
        await self._q.put(None)

    async def _open(self) -> None:
        self._ws = await connect(self.url, max_size=None)
        self._reader = asyncio.create_task(self._read(self._ws))

    # ---- adapter API ----------------------------------------------------
    async def activity_start(self) -> None:
        self._buf.clear()
        self._in_utt, self._awaiting_final = True, False
        await self._send(json.dumps({"type": "start"}))

    async def send_audio(self, pcm: bytes) -> None:
        if not self._in_utt:
            return
        self._buf.extend(pcm)
        if len(self._buf) > self.cap:
            del self._buf[: len(self._buf) - self.cap]
        await self._send(pcm)

    async def activity_end(self) -> None:
        self._in_utt, self._awaiting_final = False, True
        await self._send(json.dumps({"type": "end"}))

    async def events(self) -> AsyncIterator[AsrEvent]:
        while True:
            ev = await self._q.get()
            if ev is None:
                return
            yield ev

    # ---- internals ------------------------------------------------------
    async def _send(self, data: str | bytes) -> None:
        try:
            assert self._ws is not None
            await self._ws.send(data)
        except (WebSocketException, OSError):
            await self._recover(self._ws)

    async def _read(self, ws: ClientConnection) -> None:
        try:
            async for msg in ws:
                d = json.loads(msg)
                if d["type"] == "final":
                    self._awaiting_final = False
                await self._q.put(AsrEvent(d["type"], d.get("text", "")))
        except (WebSocketException, OSError):
            pass
        if not self._closed:
            await self._recover(ws)

    async def _recover(self, failed: ClientConnection | None) -> None:
        async with self._recover_lock:
            if self._closed or self._ws is not failed:
                return                                   # someone else already recovered
            await self._q.put(AsrEvent("status", "reconnecting"))
            for attempt in range(1, self.max_retries + 1):
                await asyncio.sleep(self.backoff_s * attempt)
                try:
                    await self._open()
                    await self._replay()
                    return
                except (WebSocketException, OSError) as e:
                    log.warning("ASR reconnect %d/%d failed: %s", attempt, self.max_retries, e)
            self._closed = True
            await self._q.put(AsrEvent("status", "error"))
            await self._q.put(None)

    async def _replay(self) -> None:
        assert self._ws is not None
        if not (self._in_utt or self._awaiting_final):
            return
        await self._ws.send(json.dumps({"type": "start"}))
        if self._buf:
            await self._ws.send(bytes(self._buf))
        if self._awaiting_final and not self._in_utt:
            await self._ws.send(json.dumps({"type": "end"}))
