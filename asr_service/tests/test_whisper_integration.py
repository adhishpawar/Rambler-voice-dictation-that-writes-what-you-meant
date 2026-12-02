import asyncio
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor

from websockets.asyncio.server import serve

from asr_service.server import make_handler
from rambler.asr_base import AsrEvent
from rambler.asr_whisper import WhisperRemoteASR

FRAME = b"\x01\x00" * 960        # 60 ms


class FakeTranscriber:
    def transcribe(self, pcm: bytes, final: bool) -> str:
        if len(pcm) < 3200:
            return ""
        return "hello world" if final else "hello"


@asynccontextmanager
async def running_server(handler=None):
    handler = handler or make_handler(FakeTranscriber(), ThreadPoolExecutor(max_workers=1), partial_interval_s=0.05)
    async with serve(handler, "127.0.0.1", 0) as server:
        yield server.sockets[0].getsockname()[1]


async def next_event(it, timeout=3.0) -> AsrEvent:
    return await asyncio.wait_for(it.__anext__(), timeout)


async def events_until_final(it) -> list[AsrEvent]:
    out = []
    while True:
        ev = await next_event(it)
        out.append(ev)
        if ev.kind == "final":
            return out


async def test_partials_then_one_final():
    async with running_server() as port:
        asr = WhisperRemoteASR(f"ws://127.0.0.1:{port}")
        await asr.connect()
        it = asr.events()
        await asr.activity_start()
        for _ in range(10):
            await asr.send_audio(FRAME); await asyncio.sleep(0.06)
        await asr.activity_end()
        evs = await events_until_final(it)
        assert AsrEvent("partial", "hello") in evs
        assert evs[-1] == AsrEvent("final", "hello world")
        await asr.close()


async def test_short_noise_gives_empty_final():
    async with running_server() as port:
        asr = WhisperRemoteASR(f"ws://127.0.0.1:{port}")
        await asr.connect(); it = asr.events()
        await asr.activity_start(); await asr.send_audio(b"\x01\x00" * 100); await asr.activity_end()
        assert (await events_until_final(it))[-1] == AsrEvent("final", "")
        await asr.close()


async def test_two_utterances_in_a_row():
    async with running_server() as port:
        asr = WhisperRemoteASR(f"ws://127.0.0.1:{port}")
        await asr.connect(); it = asr.events()
        for _ in range(2):
            await asr.activity_start()
            for _ in range(4):
                await asr.send_audio(FRAME)
            await asr.activity_end()
            assert (await events_until_final(it))[-1].text == "hello world"
        await asr.close()


async def test_audio_outside_utterance_is_ignored():
    async with running_server() as port:
        asr = WhisperRemoteASR(f"ws://127.0.0.1:{port}")
        await asr.connect(); it = asr.events()
        await asr.send_audio(FRAME * 5)                  # not started → dropped
        await asr.activity_start(); await asr.activity_end()
        assert (await events_until_final(it))[-1] == AsrEvent("final", "")
        await asr.close()


async def test_reconnect_replays_buffered_audio():
    real = make_handler(FakeTranscriber(), ThreadPoolExecutor(max_workers=1), partial_interval_s=0.05)
    count = {"n": 0}

    async def flaky(ws):
        count["n"] += 1
        if count["n"] == 1:
            await ws.recv()                              # 'start'
            await ws.recv()                              # first audio frame
            await ws.close()
            return
        await real(ws)

    async with running_server(flaky) as port:
        asr = WhisperRemoteASR(f"ws://127.0.0.1:{port}", backoff_s=0.01)
        await asr.connect(); it = asr.events()
        await asr.activity_start(); await asr.send_audio(FRAME)
        assert await next_event(it) == AsrEvent("status", "reconnecting")
        await asyncio.sleep(0.2)                         # let the replay land
        await asr.send_audio(FRAME)
        await asr.activity_end()
        evs = await events_until_final(it)
        # 1 frame = 1920 bytes; only the replayed first frame + the second make >= 3200 bytes
        assert evs[-1] == AsrEvent("final", "hello world")
        await asr.close()


async def test_gives_up_after_retries():
    async with running_server() as port:
        asr = WhisperRemoteASR(f"ws://127.0.0.1:{port}", max_retries=2, backoff_s=0.01)
        await asr.connect(); it = asr.events()
    # server is gone now
    await asr.activity_start()
    await asr.send_audio(FRAME)
    seen = []
    async for ev in it:
        seen.append(ev)
    assert AsrEvent("status", "reconnecting") in seen and seen[-1] == AsrEvent("status", "error")
