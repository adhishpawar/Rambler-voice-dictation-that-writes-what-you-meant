"""Prove that a shared session loses nothing: real server process, real sockets, three simulated people.

    python scripts/room_check.py                     about 45 s, internet upload of 1600 kbit/s
    python scripts/room_check.py --kbit 200          a very slow connection
    python scripts/room_check.py --minutes 30        the long run
    python scripts/room_check.py --serve 8031        only the server, to try the pages in a browser

Google is replaced by a local stand-in that recognises numbered test sentences, so nothing is billed. Its link is
limited to --kbit, shared by everybody, as the internet connection of the computer that runs Rambler would be.
On the way every device is cut off once, and the server is killed and started again once."""
from __future__ import annotations

import argparse
import asyncio
import collections
import json
import random
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import numpy as np                                                    # noqa: E402

from rambler.rooms.uplink import AUDIO, HEADER, PACKET_MS             # noqa: E402

SAMPLES = 480 * 3
CLICK = 30_000
BASE_LEVEL, STEP = 2000, 8                                            # sentence n is a tone of level 2000 + 8n


# ---- stand-in for Google ----------------------------------------------------------------------------------
class SlowLink:
    def __init__(self, kbit: float):
        self.rate, self.free_at = kbit * 1000 / 8, 0.0

    async def send(self, size: int) -> None:
        now = time.monotonic()
        self.free_at = max(self.free_at, now) + size / self.rate
        await asyncio.sleep(self.free_at - now)


class StandIn:
    """A LiveTransport: answers each utterance with the sentence number hidden in its loudness."""

    def __init__(self, link: SlowLink):
        self.link, self.q, self.audio = link, asyncio.Queue(), bytearray()

    async def activity_start(self): self.audio.clear()

    async def send_audio(self, pcm):
        await self.link.send(len(pcm) * 4 // 3 + 160)                 # base64 inside JSON
        self.audio.extend(pcm)

    async def delivered(self): await self.link.send(0)

    async def activity_end(self):
        x = np.abs(np.frombuffer(bytes(self.audio), dtype=np.int16))
        levels = collections.Counter(x[x >= BASE_LEVEL].tolist())
        spoken = [n for n, count in levels.items() if count > SAMPLES and (n - BASE_LEVEL) % STEP == 0]
        if np.count_nonzero(x >= BASE_LEVEL) < 2 * SAMPLES:
            return                                                    # like Google: noise gets no answer
        text = " and ".join(f"sentence {(n - BASE_LEVEL) // STEP}" for n in sorted(spoken))
        await asyncio.sleep(0.3)
        self.q.put_nowait(("final_part", text or f"I heard {len(self.audio) / 32000:.0f} seconds of sound"))
        self.q.put_nowait(("done",))

    async def events(self):
        while (ev := await self.q.get()) is not None:
            yield ev

    async def close(self): self.q.put_nowait(None)


def serve(port: int, db: str, kbit: float) -> None:
    import uvicorn
    from rambler.asr_gemini import GeminiLiveASR
    from rambler.llm import LLMRouter
    from rambler.processor import ContentProcessor
    from rambler.server import create_app
    from rambler.usage import UsageTracker

    class NoModel:
        async def generate_json(self, *a, **kw): return "{}"

    link = SlowLink(kbit)

    async def connect(): return StandIn(link)
    tracker = UsageTracker(Path(db).with_name("usage.jsonl"))
    app = create_app(
        asr_factory=lambda: GeminiLiveASR(connect, "stand-in", tracker, finalize_timeout_s=20, retry_final=True,
                                          max_retries=10, backoff_s=0.5, buffer_cap_s=31),
        processor_factory=lambda: ContentProcessor(LLMRouter(NoModel())), tracker=tracker, db_path=db, public_url="")
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


# ---- three people -----------------------------------------------------------------------------------------
class Person:
    """Speaks numbered sentences into a device that behaves like frontend/src/uplink.ts and connection.ts."""

    def __init__(self, port: int, name: str, rng: random.Random, numbers: list[int], gap_s: float, offline: tuple[float, float]):
        self.port, self.name, self.offline = port, name, offline
        self.stream = rng.getrandbits(32)
        self.packets: dict[int, bytes] = {}
        self.seq = self.sent = 0
        self.received = -1
        self.spoken: dict[int, float] = {}                             # sentence -> when it began, seconds from start
        self.script: list[int] = []                                    # level of each packet, 0 = silence
        for n in numbers:
            self.script += [0] * round((gap_s * rng.uniform(0.6, 1.4) + 1.3) * 1000 / PACKET_MS)
            if n % 2:                                                  # a click, over well before the sentence
                self.script[-14] = CLICK
            self.spoken[n] = len(self.script) * PACKET_MS / 1000
            self.script += [BASE_LEVEL + STEP * n] * round(rng.uniform(0.7, 1.3) * 1000 / PACKET_MS)
        self.script += [0] * 20
        self.done = asyncio.Event()
        self.paused_s = 0.0                                            # the computer slept or was far too busy

    async def record(self, t0: float) -> None:
        self.t0 = t0
        for i, amp in enumerate(self.script):
            await asyncio.sleep(max(0.0, t0 + (i + 1) * PACKET_MS / 1000 - time.monotonic()))
            late = time.monotonic() - t0 - (i + 1) * PACKET_MS / 1000
            self.paused_s = max(self.paused_s, late)
            self.packets[i] = HEADER.pack(AUDIO, i, i * PACKET_MS) + np.full(SAMPLES, amp, np.int16).tobytes()
            self.seq = i + 1
        while self.packets and max(self.packets) > self.received:
            await asyncio.sleep(0.1)
        self.done.set()

    async def stay_connected(self, room: int, token: str) -> None:
        import websockets
        while not self.done.is_set():
            if self.offline[0] <= time.monotonic() - self.t0 < sum(self.offline):
                await asyncio.sleep(0.1)
                continue
            try:
                async with websockets.connect(f"ws://127.0.0.1:{self.port}/api/rooms/{room}/ws") as ws:
                    await self.talk(ws, token)
            except (OSError, websockets.WebSocketException, asyncio.TimeoutError):
                await asyncio.sleep(0.5)

    async def talk(self, ws, token: str) -> None:
        origin = round((time.time() - (time.monotonic() - self.t0)) * 1000)
        await ws.send(json.dumps({"type": "hello", "token": token, "stream": self.stream, "origin_ms": origin}))
        while (m := json.loads(await asyncio.wait_for(ws.recv(), 10)))["type"] != "welcome":
            pass
        self.sent = m["next_audio"]
        self.received = self.sent - 1

        async def read():
            async for raw in ws:
                m = json.loads(raw)
                if m["type"] == "ack":
                    self.received = max(self.received, m["received"])
                    for s in [s for s in self.packets if s <= m["saved"]]:
                        del self.packets[s]
        reader = asyncio.create_task(read())
        await ws.send(json.dumps({"type": "mute", "on": False}))
        try:
            while not self.done.is_set() and not reader.done():
                if self.offline[0] <= time.monotonic() - self.t0 < sum(self.offline):
                    ws.transport.abort()
                    return
                while self.sent < self.seq:
                    self.sent = max(self.sent, min(self.packets, default=self.sent))
                    await ws.send(self.packets[self.sent])
                    self.sent += 1
                await asyncio.sleep(0.03)
        finally:
            reader.cancel()


def call(port: int, method: str, path: str, body=None, token=""):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api{path}", method=method,
                                 data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json", "X-Rambler-Device": "room-check-device",
                                          "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or "null")


async def start_server(port: int, db: str, kbit: float) -> subprocess.Popen:
    p = subprocess.Popen([sys.executable, __file__, "--serve", str(port), "--db", db, "--kbit", str(kbit)], cwd=ROOT)
    for _ in range(150):
        try:
            await asyncio.to_thread(call, port, "GET", "/info")
            return p
        except OSError:
            await asyncio.sleep(0.1)
    p.kill()
    raise SystemExit("the server did not start")


async def check(port: int, kbit: float, seconds: float, seed: int) -> bool:
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db = str(Path(tmp) / "check.db")
        server = await start_server(port, db, kbit)
        try:
            room = call(port, "POST", "/rooms", {"title": "Check", "name": "P0"})
            tokens = [room["token"]] + [call(port, "POST", "/rooms/join", {"code": room["code"], "name": f"P{i}"})["token"]
                                        for i in (1, 2)]
            # An utterance is about 2.3 s of audio (1 s of silence closes it) at 354 kbit/s. Leave a slow link 25% spare.
            gap = max(2.0, 3 * 2.3 * 354 / kbit * 1.25 - 2.3)
            count = max(2, round(seconds / (gap + 2.3)))
            people = [Person(port, f"P{i}", rng, [i + 3 * k for k in range(count)], gap,
                             (seconds * (0.2 + 0.2 * i), min(30.0, seconds / 5))) for i in range(3)]
            t0 = time.monotonic()
            wall0 = time.time()
            tasks = [asyncio.create_task(x) for p, t in zip(people, tokens) for x in (p.record(t0), )]
            tasks += [asyncio.create_task(p.stay_connected(room["id"], t)) for p, t in zip(people, tokens)]

            await asyncio.sleep(seconds * 0.8)
            server.kill(); server.wait()
            await asyncio.sleep(1)
            server = await start_server(port, db, kbit)
            await asyncio.wait_for(asyncio.gather(*tasks), seconds * 3 + 120)

            expected = {n: (p.name, wall0 + at) for p in people for n, at in p.spoken.items()}
            deadline = time.monotonic() + 60 + seconds * 0.2
            while True:                                                # the last texts may still be on their way
                got = await asyncio.to_thread(call, port, "GET", f"/rooms/{room['id']}/transcript", None, room["token"])
                texts = [m for m in got["messages"] if m["status"] != "gap"]
                if (len(texts) >= len(expected) and all(m["status"] in ("clean", "raw") for m in texts)) \
                        or time.monotonic() > deadline:
                    break
                await asyncio.sleep(0.5)
            took = time.monotonic() - t0 - max(len(p.script) for p in people) * PACKET_MS / 1000
            call(port, "POST", "/rooms", {"title": "Still works", "name": "P0"})
        finally:
            server.kill(); server.wait()

    names = {p["id"]: p["name"] for p in got["people"]}
    shown = [(int(w), names[m["participant_id"]], m["started_at"] / 1000, m["ended_at"] / 1000) for m in texts
             for w in m["text"].replace(".", "").split() if w.isdigit() and "seconds" not in m["text"]]
    counts = collections.Counter(n for n, *_ in shown)
    lost = sorted(set(expected) - set(counts))
    # A device that stops for 5 s in mid-sentence gets two messages, one for each part. Parts do not overlap in time;
    # a repeat does.
    split = repeated = 0
    for n in counts:
        parts = sorted((a, b) for k, _, a, b in shown if k == n)
        for (_, end), (begin, _) in zip(parts, parts[1:]):
            split, repeated = (split + 1, repeated) if begin >= end - 0.05 else (split, repeated + 1)
    result = {
        "sentences": len(expected), "shown": len(counts), "lost": len(lost),
        "repeated": repeated, "split": split,
        "wrong_speaker": sum(expected[n][0] != who for n, who, *_ in shown if n in expected),
        # Sentences that began within 0.2 s of each other may stand either way round.
        "out_of_order": sum(expected[a[0]][1] > expected[b[0]][1] + 0.2 for a, b in zip(shown, shown[1:])),
        "gaps": sum(m["status"] == "gap" for m in got["messages"]), "failed": sum(m["status"] == "failed" for m in texts),
    }
    worst = max((abs(min(a for k, _, a, _ in shown if k == n) - expected[n][1]) for n in counts), default=0)
    paused = max(p.paused_s for p in people)
    print(f"{kbit:.0f} kbit/s, {seconds:.0f} s: {result}, largest time error {worst * 1000:.0f} ms, "
          f"last text {took:.0f} s after the last word" + (f", lost {lost}" if lost else "")
          + (f". The computer stood still for up to {paused:.0f} s: turn off sleep for a clean run" if paused > 2 else ""))
    return all(result[k] == 0 for k in ("lost", "repeated", "wrong_speaker", "out_of_order", "gaps", "failed")) and (paused > 2 or not split)


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--kbit", type=float, default=1600)
    a.add_argument("--minutes", type=float, default=0.5)
    a.add_argument("--port", type=int, default=8032)
    a.add_argument("--seed", type=int, default=1)
    a.add_argument("--serve", type=int, metavar="PORT")
    a.add_argument("--db", default="")
    args = a.parse_args()
    if args.serve:
        serve(args.serve, args.db or str(Path(tempfile.mkdtemp()) / "demo.db"), args.kbit)
    else:
        sys.exit(0 if asyncio.run(check(args.port, args.kbit, args.minutes * 60, args.seed)) else 1)
