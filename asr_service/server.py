"""Standalone Whisper ASR service.

Protocol (WebSocket):
  client → {"type":"start"} | binary PCM16 16 kHz mono | {"type":"end"}
  server → {"type":"partial","text":...} (while active) and {"type":"final","text":...} (once per end)
Run:  python -m asr_service.server --model small.en --port 8765
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from .streamer import Transcriber, UtteranceStreamer

log = logging.getLogger("asr_service")


def make_handler(transcriber: Transcriber, executor: ThreadPoolExecutor | None = None,
                 partial_interval_s: float = 0.5):
    executor = executor or ThreadPoolExecutor(max_workers=1)

    async def handler(ws: ServerConnection) -> None:
        async def emit(msg: dict) -> None:
            try:
                await ws.send(json.dumps(msg))
            except ConnectionClosed:
                pass

        s = UtteranceStreamer(transcriber, emit, executor, partial_interval_s=partial_interval_s)
        try:
            async for msg in ws:
                if isinstance(msg, bytes):
                    s.feed(msg)
                    continue
                kind = json.loads(msg).get("type")
                if kind == "start":
                    await s.start()
                elif kind == "end":
                    await s.end()
        except ConnectionClosed:
            pass
        finally:
            await s._stop_partials()

    return handler


async def run(host: str, port: int, transcriber: Transcriber) -> None:
    async with serve(make_handler(transcriber), host, port, max_size=2**22):
        log.info("ASR service listening on ws://%s:%d", host, port)
        await asyncio.Future()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--model", default="small.en")
    ap.add_argument("--device", default="auto")
    ap.add_argument("--compute-type", default="auto")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    from .engine import FasterWhisperTranscriber
    t = FasterWhisperTranscriber(a.model, a.device, a.compute_type)
    t.warmup()
    asyncio.run(run(a.host, a.port, t))


if __name__ == "__main__":
    main()
