"""End-to-end check without a microphone: streams WAV clips (16 kHz mono PCM16) through the real server
(Gemini Live transcription + Gemini cleanup) and prints what the browser would see.
The server runs in-process and is shut down at the end.

Usage: python scripts/e2e_wav.py [clip.wav ...]      (default: a scripted dictation session)"""
import asyncio
import json
import sys
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import uvicorn  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402

from rambler.server import app  # noqa: E402

PORT = 8010
FRAME_MS = 30
WAVS = ROOT / "scripts" / "wavs"
DEFAULT = ["e_filler", "d_command", "b_punct", "f_newline", "a_plain"]


def frames(path: Path) -> list[bytes]:
    with wave.open(str(path)) as w:
        pcm = w.readframes(w.getnframes())
    step = 32 * FRAME_MS
    return [pcm[i:i + step].ljust(step, b"\x00") for i in range(0, len(pcm), step)]


async def stream(ws, fr: list[bytes]) -> None:
    for f in fr:
        await ws.send(f)
        await asyncio.sleep(FRAME_MS / 1000)


async def run_clip(ws, name: str, path: Path) -> None:
    log: list[tuple[float, dict]] = []
    t = {"end": None}

    async def collect():
        async for raw in ws:
            m = json.loads(raw)
            log.append((time.monotonic(), m))

    task = asyncio.create_task(collect())
    print(f"\n>>> speaking: {name}")
    await stream(ws, frames(path))
    t["end"] = time.monotonic()
    await stream(ws, [b"\x00" * (32 * FRAME_MS)] * int(1600 / FRAME_MS))     # 1.6 s of silence
    await asyncio.sleep(4.0)                                                  # let transcription + cleanup finish
    task.cancel()
    last_partial, last_usage = "", None
    for ts, m in log:
        rel = f"{(ts - t['end']) * 1000:+6.0f}ms"
        if m["type"] == "partial":
            last_partial = m["text"]
        elif m["type"] == "doc":
            print(f"  {rel} doc    {m['text']!r}  undo={m['undo_label']!r}")
        elif m["type"] == "activity":
            print(f"  {rel} activity {m['kind']}/{m['path']}: {m['action']!r} {m['latency_ms']} ms, "
                  f"{m['tokens_in']}+{m['tokens_out']} tok, ${m['usd']:.6f}")
        elif m["type"] == "usage":
            last_usage = m
        elif m["type"] in ("notice", "status") and not (m["type"] == "status" and m["value"] in ("processing", "listening")):
            print(f"  {rel} {m['type']:6} {m}")
    print(f"  last partial seen: {last_partial!r}")
    if last_usage:
        print(f"  usage: {last_usage['summary']}")


async def main(names: list[str]) -> None:
    server = uvicorn.Server(uvicorn.Config(app, port=PORT, log_level="warning"))
    srv = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    try:
        async with connect(f"ws://127.0.0.1:{PORT}/ws", max_size=None) as ws:
            await ws.send(json.dumps({"type": "start"}))
            print("status:", await ws.recv())
            for n in names:
                p = Path(n) if n.endswith(".wav") else WAVS / f"{n}.wav"
                await run_clip(ws, p.stem, p)
            await ws.send(json.dumps({"type": "stop"}))
    finally:
        server.should_exit = True
        await srv


if __name__ == "__main__":
    import logging
    args = [a for a in sys.argv[1:] if a != "--trace"]
    if "--trace" in sys.argv:                       # print every Live event with a wall-clock timestamp
        logging.basicConfig(level=logging.WARNING, format="%(asctime)s.%(msecs)03d  %(message)s", datefmt="%H:%M:%S")
        logging.getLogger("rambler.asr.gemini").setLevel(logging.DEBUG)
        logging.getLogger("rambler.session").setLevel(logging.INFO)
    asyncio.run(main(args or DEFAULT))
