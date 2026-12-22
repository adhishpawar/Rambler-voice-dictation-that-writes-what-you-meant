import asyncio

from rambler.asr_base import AsrEvent


class FakeClient:
    def __init__(self, response: str = "", delay: float = 0, raise_if_called: bool = False):
        self.response, self.delay, self.raise_if_called = response, delay, raise_if_called
        self.calls = 0

    async def generate_json(self, system, prompt, schema, timeout_s):
        self.calls += 1
        if self.raise_if_called:
            raise AssertionError("LLM must not be called")
        if self.delay:
            await asyncio.sleep(self.delay)
        return self.response


SPEECH = b"\x01\x00" * 480       # 30 ms
SILENCE = b"\x00\x00" * 480


class FakeASR:
    instances: list = []

    def __init__(self, final_text="hello"):
        self.final_text, self.q = final_text, asyncio.Queue()
        self.audio, self.started, self.ended, self.closed = [], 0, 0, False
        self.connects = 0
        FakeASR.instances.append(self)

    async def connect(self): self.connects += 1
    async def close(self): self.closed = True; await self.q.put(None)
    async def send_audio(self, pcm): self.audio.append(pcm)
    async def activity_start(self): self.started += 1

    async def activity_end(self):
        self.ended += 1
        await self.q.put(AsrEvent("final", self.final_text))

    async def events(self):
        while True:
            ev = await self.q.get()
            if ev is None:
                return
            yield ev


class FakeVAD:
    def is_speech(self, frame): return any(frame)
