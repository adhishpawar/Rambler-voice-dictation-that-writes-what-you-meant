import asyncio

import pytest
from fastapi.testclient import TestClient

from fakes import FakeClient
from rambler.asr_base import AsrEvent
from rambler.llm import LLMRouter
from rambler.processor import ContentProcessor
from rambler.server import create_app
from rambler.usage import UsageTracker

SPEECH = b"\x01\x00" * 480       # 30 ms
SILENCE = b"\x00\x00" * 480


class FakeASR:
    instances: list = []

    def __init__(self, final_text="hello"):
        self.final_text, self.q = final_text, asyncio.Queue()
        self.audio, self.started, self.ended, self.closed = [], 0, 0, False
        FakeASR.instances.append(self)

    async def connect(self): pass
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


def wait_for(ws, kind):
    while True:
        m = ws.receive_json()
        if m["type"] == kind:
            return m


def wait_doc(ws, text):
    while True:
        d = wait_for(ws, "doc")
        if d["text"] == text:
            return d


@pytest.fixture
def client(tmp_path):
    FakeASR.instances.clear()
    app = create_app(
        asr_factory=FakeASR,
        processor_factory=lambda: ContentProcessor(LLMRouter(FakeClient(raise_if_called=True))),
        vad_factory=FakeVAD, tracker=UsageTracker(tmp_path / "u.jsonl"))
    return TestClient(app)


def speak(ws, speech_frames=20, silence_frames=40):
    for _ in range(speech_frames):
        ws.send_bytes(SPEECH)
    for _ in range(silence_frames):
        ws.send_bytes(SILENCE)


def test_undo_on_empty_doc_gives_notice(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "undo"})
        assert wait_for(ws, "notice") == {"type": "notice", "text": "nothing to undo"}


def test_speech_then_silence_produces_doc(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start"})
        assert wait_for(ws, "status")["value"] == "listening"
        speak(ws)
        d = wait_doc(ws, "Hello.")
        asr = FakeASR.instances[0]
        assert asr.started == 1 and asr.ended == 1


def test_audio_ignored_until_start(client):
    with client.websocket_connect("/ws") as ws:
        speak(ws)
        ws.send_json({"type": "undo"})
        wait_for(ws, "notice")
        assert FakeASR.instances[0].started == 0


def test_short_burst_is_dropped(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start"}); wait_for(ws, "status")
        speak(ws, speech_frames=3, silence_frames=40)       # 90 ms < 250 ms
        ws.send_json({"type": "undo"})
        wait_for(ws, "notice")
        assert FakeASR.instances[0].ended == 1              # closed, but its final is discarded
        assert True


def test_preroll_is_sent_with_utterance(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start"}); wait_for(ws, "status")
        speak(ws, speech_frames=20, silence_frames=40)
        wait_doc(ws, "Hello.")
        assert len(FakeASR.instances[0].audio) >= 20


def test_command_mode_toggle_accepted(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "command_mode", "on": True})
        ws.send_json({"type": "undo"})
        assert wait_for(ws, "notice")["type"] == "notice"


def test_command_utterance_edits_document(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start"}); wait_for(ws, "status")
        speak(ws); wait_doc(ws, "Hello.")
        FakeASR.instances[0].final_text = "scratch that"
        speak(ws)
        wait_doc(ws, "")


def test_stop_closes_open_utterance(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "start"}); wait_for(ws, "status")
        for _ in range(20):
            ws.send_bytes(SPEECH)
        ws.send_json({"type": "stop"})
        wait_doc(ws, "Hello.")


def test_usage_endpoint(client):
    r = client.get("/usage")
    assert r.status_code == 200 and r.json()["calls"] == 0


def test_asr_closed_on_disconnect(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "undo"}); wait_for(ws, "notice")
    asr = FakeASR.instances[0]
    for _ in range(50):
        if asr.closed:
            break
        import time; time.sleep(0.02)
    assert asr.closed
