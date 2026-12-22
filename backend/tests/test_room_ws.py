import asyncio
import json
import sqlite3
import time

import pytest
from starlette.websockets import WebSocketDisconnect

from fakes import SILENCE, SPEECH, FakeASR
from rambler.rooms import socket
from rambler.rooms.uplink import AUDIO, HEADER
from test_room_api import T0, World, create, join, tick


@pytest.fixture
def world(tmp_path): return World(tmp_path)


@pytest.fixture
def c(world):
    with world.client() as client:
        client.world, client.manager = world, client.app.state.rooms
        yield client


class Device:
    """One browser tab. Keeps everything it receives."""

    def __init__(self, c, room_id, token, stream=1, last_event=None, hello=True):
        self.cm = c.websocket_connect(f"/api/rooms/{room_id}/ws")
        self.ws, self.seq, self.got = self.cm.__enter__(), 0, []
        if hello:
            self.ws.send_json({"type": "hello", "token": token, "stream": stream, "last_event": last_event,
                               "origin_ms": T0 - 60_000})
            self.welcome = self.wait("welcome")
            self.seq = self.welcome["next_audio"]

    def wait(self, kind, **match):
        for m in self.got:
            if m["type"] == kind and all(m.get(k) == v for k, v in match.items()):
                self.got.remove(m)
                return m
        while True:
            m = self.ws.receive_json()
            if m["type"] == kind and all(m.get(k) == v for k, v in match.items()):
                return m
            self.got.append(m)

    def sync(self):
        """Everything sent so far has been read by the server."""
        self.ws.send_json({"type": "ping", "t": 7}); self.wait("pong")

    def speak(self, loud=8, quiet=14):
        for pcm in [SPEECH * 3] * loud + [SILENCE * 3] * quiet:
            self.ws.send_bytes(HEADER.pack(AUDIO, self.seq, 90 * self.seq) + pcm)
            self.seq += 1

    def send(self, **m): self.ws.send_json(m)

    def closed(self):
        with pytest.raises(WebSocketDisconnect) as e:
            while True:
                self.got.append(self.ws.receive_json())
        self.close()
        return e.value.code

    def close(self):
        if self.cm:                                             # an open client connection would block the teardown
            cm, self.cm = self.cm, None
            cm.__exit__(None, None, None)


@pytest.fixture
def pair(c):
    room = create(c, "Ann"); bo = join(c, room.code, "Bo").json()
    a, b = Device(c, room.id, room.token), Device(c, room.id, bo["token"])
    a.room, a.token, b.token = room, room.token, bo["token"]
    yield a, b
    for d in (a, b):
        d.close()


def test_two_people_see_each_other(pair):
    a, b = pair
    assert (a.welcome["me"]["name"], a.welcome["me"]["is_host"], b.welcome["me"]["is_host"]) == ("Ann", True, False)
    assert a.welcome["room"]["code"] == a.room.code and a.welcome["messages"] == []
    a.speak()
    for d in pair:
        m = d.wait("message", status="clean")
        assert (m["text"], m["participant_id"]) == ("Hello.", a.welcome["me"]["id"])


def test_everyone_starts_muted_and_can_unmute(pair):
    a, b = pair
    a.sync()
    state = lambda d: {p["name"]: p["state"] for p in d.wait("people")["people"]}
    while state(b) != {"Ann": "muted", "Bo": "muted"}:
        pass
    a.send(type="mute", on=False)
    assert state(b)["Ann"] == "listening"


def test_acks_reach_the_device(pair):
    a, _ = pair
    a.speak()
    while (ack := a.wait("ack"))["received"] < 21 or ack["saved"] < 10:
        pass


def test_reconnect_gets_only_missed_changes(c, pair):
    a, b = pair
    a.speak(); seen = b.wait("message", status="clean")["seq"]; b.close()
    a.speak(); a.wait("message", status="clean"); last = a.wait("message", status="clean")["seq"]
    again = Device(c, a.room.id, b.token, stream=1, last_event=seen)
    assert "messages" not in again.welcome
    assert [m["seq"] for m in again.welcome["events"]] == list(range(seen + 1, last + 1))
    assert again.welcome["last_event"] >= last
    again.close()
    fresh = Device(c, a.room.id, b.token, stream=2, last_event=10_000)       # nonsense number: send everything
    assert len(fresh.welcome["messages"]) == 2
    fresh.close()


def test_reconnect_continues_the_audio(c, pair):
    a, _ = pair
    a.speak(8, 0); a.sync(); a.close()
    again = Device(c, a.room.id, a.token, stream=1)
    assert again.welcome["next_audio"] == 8
    again.speak(0, 14)
    assert again.wait("message", status="clean")["text"] == "Hello."
    again.close()


def test_audio_before_hello_closes_with_4401(c):
    room = create(c)
    d = Device(c, room.id, room.token, hello=False)
    d.sync()                                                    # the clock can be measured first
    d.ws.send_bytes(b"x")
    assert d.closed() == 4401


def test_wrong_token_and_unknown_session(c):
    room = create(c)
    for token in ("nope", None, 5):
        d = Device(c, room.id, "", hello=False)
        d.send(type="hello", token=token, stream=1)
        assert d.closed() == 4401
    assert Device(c, 999, "", hello=False).closed() == 4404


def test_new_tab_takes_over(c, pair):
    a, b = pair
    tab = Device(c, a.room.id, a.token, stream=2)
    assert a.closed() == 4409
    tab.sync()
    assert len(c.manager.live[a.room.id].room.people()) == 2 and a.welcome["me"] == tab.welcome["me"]
    assert {p["name"]: p["state"] for p in c.manager.live[a.room.id].room.people()}["Ann"] == "muted"
    tab.close()


def test_only_host_can_end(c, pair):
    a, b = pair
    b.send(type="end"); b.wait("error"); assert a.room.id in c.manager.live
    a.speak(8, 0); a.send(type="end")
    for d in pair:
        assert d.wait("message", status="clean")["text"] == "Hello."          # the last words are kept
        d.wait("ended")
        assert d.closed() == 1000
    assert a.room.id not in c.manager.live


@pytest.mark.parametrize("path", ["/ws", "/api/rooms/{id}/ws"])
def test_foreign_origin_is_refused(c, path):
    room = create(c)
    url = path.format(id=room.id)
    with c.websocket_connect(url, headers={"Origin": "https://evil.example"}) as ws:
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4403
    with c.websocket_connect(url, headers={"Origin": "http://testserver"}) as ws:
        ws.send_json({"type": "ping", "t": 1} if "rooms" in url else {"type": "undo"})
        assert ws.receive_json()["type"] in ("pong", "status")


class NoCredit(FakeASR):
    async def connect(self): raise RuntimeError("Your prepayment credits are depleted")


def test_speech_failure_reaches_only_that_person(c, pair, monkeypatch):
    a, b = pair
    live = c.manager.live[a.room.id]
    live.speakers[a.welcome["me"]["id"]]._pipe._asr = NoCredit()
    a.speak(); assert a.wait("problem")["code"] == "quota"
    b.speak(); b.wait("message", status="clean"); a.wait("message", status="clean")
    assert not any(m["type"] == "problem" for m in b.got)


def test_edit(pair):
    a, b = pair
    a.speak(); m = a.wait("message", status="clean")
    b.send(type="edit", message_id=m["id"], text="No"); b.wait("error")
    a.send(type="edit", message_id=m["id"], text="Hello there.")
    assert b.wait("message", edited=True)["text"] == "Hello there."


def test_leave_frees_the_seat_and_is_logged(c, pair):
    a, b = pair
    b.send(type="leave"); assert b.closed() == 1000
    a.sync()
    assert [p["name"] for p in c.manager.live[a.room.id].room.people()] == ["Ann"]
    assert "left" in [e["type"] for e in c.manager.store.events_after(a.room.id, 0)]
    for name in ("Cy", "Di"):
        assert join(c, a.room.code, name).status_code == 200
    late = Device(c, a.room.id, b.token, hello=False)
    late.send(type="hello", token=b.token, stream=1)
    assert late.wait("error")["detail"].startswith("This session is full") and late.closed() == 4410


def test_coming_back_after_leaving(c, pair):
    a, b = pair
    b.send(type="leave"); b.closed()
    again = Device(c, a.room.id, b.token, stream=3)
    again.speak(); assert a.wait("message", status="clean")["participant_id"] == b.welcome["me"]["id"]
    again.close()


def test_missing_key_still_allows_reading(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from rambler.config import get_settings
    from rambler.server import create_app
    monkeypatch.setattr(get_settings(), "gemini_api_key", "")
    with TestClient(create_app(db_path=tmp_path / "r.db", now=lambda: T0)) as c:
        room = create(c)
        d = Device(c, room.id, room.token)
        d.send(type="mute", on=False)
        p = d.wait("problem")
        assert (p["code"], p["blocking"]) == ("missing_key", True)
        d.sync(); d.close()


def test_bad_json_or_wrong_field_types_do_not_end_the_session(pair):
    a, b = pair
    for text in ("{", "[]", "3", '{"type": 5}', '{"type":"edit","message_id":"x","text":4}', '{"type":"mute"}',
                 '{"type":"clock","origin_ms":"soon"}', '{"type":"clock","origin_ms":1e400}', '{"type":"ping","t":{}}',
                 json.dumps({"type": "nonsense"})):
        a.ws.send_text(text)
    a.sync(); a.speak()
    assert b.wait("message", status="clean")["text"] == "Hello."


def test_slow_hello_may_try_again(c, monkeypatch):
    monkeypatch.setattr(socket, "HELLO_S", 0.1)                 # a phone that was locked while connecting
    room = create(c)
    assert Device(c, room.id, room.token, hello=False).closed() == 4408


def test_silent_connection_is_closed_and_shown_offline(c, monkeypatch):
    monkeypatch.setattr(socket, "SILENT_S", 0.2)                # a frozen page still answers the browser's own pings
    room = create(c)
    d = Device(c, room.id, room.token)
    assert d.closed() == 4408
    assert c.manager.live[room.id].room.people()[0]["state"] == "offline"


def test_reconnecting_while_the_session_is_ending_may_try_again(c, pair):
    a, _ = pair
    c.manager.live[a.room.id].room.state = "ending"
    d = Device(c, a.room.id, a.token, hello=False)
    d.send(type="hello", token=a.token, stream=1)
    assert d.closed() == 1013
    c.manager.live[a.room.id].room.state = "open"


def test_audio_on_its_way_when_the_session_ends_starts_nothing(c, pair):
    a, b = pair
    live, pid = c.manager.live[a.room.id], b.welcome["me"]["id"]
    speaker = live.speakers[pid]

    async def end():
        await c.manager.end(a.room.id)
        speaker.receive(HEADER.pack(AUDIO, 0, 0) + SPEECH * 3)
        await asyncio.sleep(0.02)
        return speaker._task, live.boxes
    assert c.portal.call(end) == (None, {})


def test_confirmations_survive_a_storage_error(c, pair, monkeypatch):
    a, _ = pair
    real, failed = c.manager.store.save_audio, []

    def once(*args):
        if not failed:
            failed.append(1)
            raise sqlite3.OperationalError("database is locked")
        return real(*args)
    monkeypatch.setattr(c.manager.store, "save_audio", once)
    a.speak()
    end = time.monotonic() + 5
    while time.monotonic() < end:
        a.sync()
        if failed and any(m["type"] == "ack" and m["received"] == 21 for m in a.got):
            return
        time.sleep(0.05)
    pytest.fail("no confirmation after the error")


def test_one_failing_speech_service_does_not_hold_up_housekeeping(c, pair):
    a, b = pair

    class Down(FakeASR):
        async def connect(self): raise OSError("no route")
    sp = c.manager.live[a.room.id].speakers[a.welcome["me"]["id"]]
    sp._pipe._asr, sp._retry_s = Down(), 0.1
    a.speak(); a.sync(); a.close()
    while {p["name"]: p["state"] for p in b.wait("people")["people"]}["Ann"] != "offline":
        pass
    c.world.time += 121_000
    began = time.monotonic()
    c.portal.call(c.manager.tick)
    assert time.monotonic() - began < 0.5
    b.sync()
    assert [p["name"] for p in c.manager.live[a.room.id].room.people()] == ["Bo"]
