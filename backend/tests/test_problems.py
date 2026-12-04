import asyncio

import pytest
from fastapi.testclient import TestClient

from fakes import FakeClient
from rambler.asr_base import AsrEvent
from rambler.asr_gemini import GeminiLiveASR
from rambler.config import get_settings
from rambler.llm import GeminiClient, LLMRouter
from rambler.problems import classify
from rambler.processor import ContentProcessor
from rambler.runs import Run
from rambler.server import create_app
from rambler.session import Session
from rambler.usage import UsageTracker


class ApiError(Exception):
    """Shaped like google.genai.errors.APIError."""

    def __init__(self, code, message):
        super().__init__(f"{code} {message}")
        self.code = code


BAD_KEY_LIVE = ApiError(1007, "None. API key not valid. Please pass a valid API key.")
BAD_KEY_TEXT = ApiError(400, "INVALID_ARGUMENT. {'error': {'message': 'API key not valid. Please pass a valid API key.'}}")
QUOTA = ApiError(429, "RESOURCE_EXHAUSTED. You exceeded your current quota, please check your plan and billing details.")


@pytest.mark.parametrize("error,code", [
    (ValueError("No API key was provided. Please pass a valid API key."), "missing_key"),
    (BAD_KEY_LIVE, "invalid_key"),
    (BAD_KEY_TEXT, "invalid_key"),
    (ApiError(403, "PERMISSION_DENIED."), "invalid_key"),
    (QUOTA, "quota"),
    (ApiError(1011, "You exceeded your current quota"), "quota"),
    (ApiError(403, "PERMISSION_DENIED. This project's billing account is disabled."), "quota"),
    (ApiError(404, "NOT_FOUND. This model is no longer available"), "model"),
    (ConnectionRefusedError("refused"), "network"),
    (asyncio.TimeoutError(), "timeout"),
    (RuntimeError("boom"), "other"),
])
def test_classify(error, code):
    assert classify(error).code == code


def test_retrying_is_pointless_for_key_and_quota_errors():
    assert not classify(QUOTA).retryable and not classify(BAD_KEY_TEXT).retryable
    assert classify(ConnectionResetError()).retryable


def test_user_text_never_contains_the_raw_error():
    info = classify(ApiError(400, "API key not valid: AIzaSECRET"))
    assert "AIza" not in info.title + info.hint


class Raising:
    def __init__(self, error):
        self.error = error

    async def generate_json(self, *a):
        raise self.error


async def test_failed_cleanup_carries_the_problem():
    r = await ContentProcessor(LLMRouter(Raising(QUOTA))).process("", "um hello", "auto")
    assert r.fallback and r.ops[0].text == "Hello." and r.problem.code == "quota"


async def test_bad_model_answer_is_not_an_account_problem():
    r = await ContentProcessor(LLMRouter(FakeClient("garbage"))).process("", "um hello", "auto")
    assert r.fallback and r.problem is None


async def test_missing_key_client_can_be_built_and_fails_only_when_called():
    r = await ContentProcessor(LLMRouter(GeminiClient("", "m"))).process("", "um hello", "auto")
    assert r.problem.code == "missing_key"


async def test_session_tells_the_user_the_text_was_not_cleaned(tmp_path):
    sent = []

    async def send(m):
        sent.append(m)

    s = Session(ContentProcessor(LLMRouter(Raising(QUOTA))), send)
    run = Run(UsageTracker(tmp_path / "u.jsonl"))
    await s.on_final("um hello", run.new_utterance())
    await s.drain()
    problem = next(m for m in sent if m["type"] == "problem")
    assert problem["code"] == "quota" and problem["blocking"] is False
    activity = next(m for m in sent if m["type"] == "activity")
    assert activity["action"].startswith("Inserted without cleanup")


class FailingTransport:
    def __init__(self, error):
        self.error = error

    async def send_audio(self, pcm): pass
    async def activity_start(self): pass
    async def activity_end(self): pass
    async def close(self): pass

    async def events(self):
        raise self.error
        yield


async def collect_until_error(error):
    calls = {"n": 0}

    async def factory():
        calls["n"] += 1
        return FailingTransport(error)

    asr = GeminiLiveASR(factory, max_retries=3, backoff_s=0.001)
    await asr.connect()
    seen = []
    async for ev in asr.events():
        seen.append(ev)
    return seen, calls["n"]


async def test_speech_quota_error_is_not_retried():
    seen, opens = await asyncio.wait_for(collect_until_error(QUOTA), 2)
    assert opens == 1 and [e.text for e in seen] == ["error"] and seen[-1].problem.code == "quota"


async def test_speech_network_error_is_still_retried():
    seen, opens = await asyncio.wait_for(collect_until_error(ConnectionResetError()), 5)
    assert opens > 1


# ---- server -------------------------------------------------------------------------------------
class BadKeyASR:
    async def connect(self): raise BAD_KEY_LIVE
    async def close(self): pass


def app_with(tmp_path, **kw):
    return TestClient(create_app(tracker=UsageTracker(tmp_path / "u.jsonl"), **kw))


def test_missing_key_is_explained_instead_of_crashing(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "")
    with app_with(tmp_path).websocket_connect("/ws") as ws:
        first = ws.receive_json()
        assert (first["type"], first["code"], first["blocking"]) == ("problem", "missing_key", True)
        ws.send_json({"type": "start"})
        assert ws.receive_json()["code"] == "missing_key"
        status = ws.receive_json()
        assert status["value"] == "error" and "API key" in status["detail"]


def test_wrong_key_on_dictate_names_the_cause(tmp_path):
    client = app_with(tmp_path, asr_factory=BadKeyASR,
                      processor_factory=lambda: ContentProcessor(LLMRouter(FakeClient("{}"))))
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start"})
        problem = ws.receive_json()
        assert problem["code"] == "invalid_key" and "GEMINI_API_KEY" in problem["hint"]
        assert ws.receive_json()["detail"] == problem["title"]


class DiesWithQuota:
    def __init__(self): self.q = asyncio.Queue()
    async def connect(self):
        await self.q.put(AsrEvent("status", "error", problem=classify(QUOTA)))
    async def close(self): await self.q.put(None)

    async def events(self):
        while (ev := await self.q.get()) is not None:
            yield ev


def test_speech_dying_mid_run_explains_why(tmp_path):
    client = app_with(tmp_path, asr_factory=DiesWithQuota,
                      processor_factory=lambda: ContentProcessor(LLMRouter(FakeClient("{}"))))
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start"})
        for _ in range(8):
            m = ws.receive_json()
            if m["type"] == "problem":
                break
        assert m["code"] == "quota"
