import asyncio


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
