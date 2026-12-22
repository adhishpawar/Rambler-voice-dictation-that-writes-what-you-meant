import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from fakes import FakeASR, FakeClient, FakeVAD
from rambler.llm import LLMRouter
from rambler.processor import ContentProcessor
from rambler.rooms.store import Message
from rambler.server import create_app
from rambler.usage import UsageTracker

T0 = 1_797_933_734_000                    # 2026-12-22 10:02:14 UTC


class World:
    """An app on a temporary database whose clock only moves when told to."""

    def __init__(self, tmp_path, **kw):
        self.path, self.time, self.kw = tmp_path, T0, kw
        FakeASR.instances.clear()

    def app(self):
        return create_app(asr_factory=self.kw.get("asr_factory", FakeASR),
                          processor_factory=lambda: ContentProcessor(LLMRouter(FakeClient("{}"))),
                          vad_factory=FakeVAD, tracker=UsageTracker(self.path / "u.jsonl"),
                          db_path=self.path / "r.db", now=lambda: self.time, public_url="https://192.168.1.20:8443")

    def client(self, address="192.168.1.50", base="http://192.168.1.20:8443"):
        return TestClient(self.app(), base_url=base, client=(address, 5000))


def dev(name): return {"X-Rambler-Device": f"device-of-{name}"}


def create(c, name="Ann", title="Plan"):
    r = c.post("/api/rooms", json={"title": title, "name": name}, headers=dev(name))
    assert r.status_code == 200, r.text
    return SimpleNamespace(**r.json())


def join(c, code, name="Bo", device=None):
    return c.post("/api/rooms/join", json={"code": code, "name": name}, headers=dev(device or name))


@pytest.fixture
def world(tmp_path): return World(tmp_path)


@pytest.fixture
def c(world):
    with world.client() as client:
        client.world = world
        client.manager = client.app.state.rooms
        yield client


def tick(c, ms):
    c.world.time += ms
    c.portal.call(c.manager.tick)
    c.portal.call(c.manager.settled)


def test_create_list_join(c):
    room = create(c)
    assert re.fullmatch(r"\d{4}", room.code)
    listed = c.get("/api/rooms")
    assert listed.json() == [{"id": room.id, "title": "Plan", "host": "Ann", "started_at": T0, "people": 1, "max": 3}]
    assert room.code not in listed.text.replace(str(T0), "")
    joined = join(c, room.code)
    assert joined.status_code == 200 and joined.json()["id"] == room.id and joined.json()["token"] != room.token
    assert c.get("/api/rooms").json()[0]["people"] == 2


def test_code_with_spaces_works(c):
    room = create(c)
    assert join(c, f" {room.code[:2]} {room.code[2:]} ").status_code == 200


def test_names_and_titles_are_tidied(c):
    room = create(c, "Ann", "   ")
    assert c.get("/api/rooms").json()[0]["title"] == "Untitled session"
    assert join(c, room.code, "   ").status_code == 422
    assert join(c, room.code, " " + "x" * 50, "x").status_code == 200
    assert c.post("/api/rooms", json={"title": "a", "name": "b"}).status_code == 400          # no device


def test_fourth_person_is_refused(c):
    room = create(c); join(c, room.code, "Bo"); join(c, room.code, "Cy")
    r = join(c, room.code, "Di")
    assert (r.status_code, r.json()["detail"]) == (409, "This session is full (3 people).")


def test_seat_frees_after_two_minutes_offline(c):
    room = create(c); join(c, room.code, "Bo"); join(c, room.code, "Cy")
    tick(c, 119_000); assert join(c, room.code, "Di").status_code == 409
    tick(c, 2_000); assert join(c, room.code, "Di").status_code == 200


def test_code_stops_working_when_session_ends(c):
    room = create(c)
    c.portal.call(c.manager.end, room.id)
    r = join(c, room.code)
    assert (r.status_code, r.json()["detail"]) == (404, "That code isn't active. Check it with the host.")
    assert c.get("/api/rooms").json() == []


def test_sixth_wrong_code_in_a_minute_is_refused(c):
    room = create(c)
    wrong = f"{(int(room.code) + 1) % 10_000:04d}"
    assert [join(c, wrong).status_code for _ in range(6)] == [404] * 5 + [429]
    assert join(c, room.code).status_code == 429
    c.world.time += 61_000
    assert join(c, room.code).status_code == 200


def test_all_codes_used_returns_503(c, monkeypatch):
    monkeypatch.setattr("rambler.rooms.manager.CODES", ["0482"])
    assert create(c).code == "0482"
    assert c.post("/api/rooms", json={"title": "b", "name": "b"}, headers=dev("b")).status_code == 503


def test_same_name_gets_a_number(c):
    room = create(c, "Sam"); join(c, room.code, "sam", "other")
    assert [p["name"] for p in c.manager.live[room.id].room.people()] == ["Sam", "sam (2)"]


def test_history_is_per_device_and_host_machine_sees_all(world):
    with world.client() as c:
        create(c, "Ann", "One"); two = create(c, "Bo", "Two")
        assert [(r["title"], r["is_host"]) for r in c.get("/api/history", headers=dev("Ann")).json()] == [("One", True)]
        assert c.get("/api/history", headers=dev("nobody")).json() == []
        assert c.get(f"/api/rooms/{two.id}/transcript", headers=dev("Ann")).status_code == 403
        assert c.get(f"/api/rooms/{two.id}/transcript", headers=dev("Bo")).status_code == 200
        assert c.get("/api/rooms/99/transcript", headers=dev("Bo")).status_code == 404
    with world.client("127.0.0.1", "http://localhost:8443") as c:
        assert [r["title"] for r in c.get("/api/history", headers=dev("nobody")).json()] == ["Two", "One"]
        assert c.get(f"/api/rooms/{two.id}/transcript", headers=dev("nobody")).status_code == 200


def test_loopback_with_foreign_host_name_is_not_host_machine(world):
    with world.client("127.0.0.1", "http://evil.example") as c:
        create(c)
        assert c.get("/api/history", headers=dev("nobody")).json() == []


def add(c, room_id, pid, at, text, status="clean", ended=None):
    m = Message(pid, at, ended or at + 500, raw=text, text=text, status=status)
    c.manager.store.save(room_id, "message", {}, at, message=m)


def test_text_export(c):
    room = create(c)
    c.manager.store._db.execute("UPDATE participant SET name='Priya'")
    pid = c.manager.store.participants(room.id)[0]["id"]
    add(c, room.id, pid, T0 + 5000, "Not Friday.")
    add(c, room.id, pid, T0 + 9000, "", "failed"); add(c, room.id, pid, T0 + 10_000, "We", "failed")
    add(c, room.id, pid, T0 + 11_000, "", "gap", T0 + 23_000)
    url = f"/api/rooms/{room.id}/transcript?format=txt"
    text = c.get(url + "&tz=Asia/Kolkata", headers=dev("Ann")).text
    assert text.startswith("Plan\n2026-12-22 15:32 (Asia/Kolkata)\n")
    assert "[15:32:19 | 00:00:05] Priya: Not Friday.\n" in text
    assert "Priya: (speech not transcribed)\n" in text and "Priya: We (part may be missing)\n" in text
    assert "Priya: (about 12 s of speech missing)\n" in text
    for tz in ("Not/AZone", "../../etc/passwd"):
        assert "[10:02:19 | 00:00:05]" in c.get(url, params={"format": "txt", "tz": tz}, headers=dev("Ann")).text


def test_json_transcript(c):
    room = create(c)
    add(c, room.id, c.manager.store.participants(room.id)[0]["id"], T0 + 5000, "Hi.")
    j = c.get(f"/api/rooms/{room.id}/transcript", headers={"Authorization": f"Bearer {room.token}"}).json()
    assert j["title"] == "Plan" and [p["name"] for p in j["people"]] == ["Ann"]
    assert [(m["text"], m["started_at"]) for m in j["messages"]] == [("Hi.", T0 + 5000)]
    assert "token_hash" not in str(j) and "code" not in j


def test_only_host_can_delete(c):
    room = create(c); bo = join(c, room.code).json()
    url = f"/api/rooms/{room.id}"
    assert c.delete(url, headers={"Authorization": f"Bearer {bo['token']}"}).status_code == 403
    assert c.delete(url).status_code == 403
    assert c.delete(url, headers={"Authorization": f"Bearer {room.token}"}).status_code == 204
    assert c.manager.store.room(room.id) is None and c.get("/api/rooms").json() == []


def test_stats_are_for_the_host(c):
    room = create(c); bo = join(c, room.code).json()
    url = f"/api/rooms/{room.id}/stats"
    assert c.get(url, headers={"Authorization": f"Bearer {bo['token']}"}).status_code == 403
    s = c.get(url, headers={"Authorization": f"Bearer {room.token}"}).json()
    assert s["usd"] == 0 and [p["name"] for p in s["people"]] == ["Ann", "Bo"]


def test_stats_add_up_cost_of_all_speakers(c):
    room = create(c); join(c, room.code)
    for sp in c.manager.live[room.id].speakers.values():
        sp.run.add({"model": "gemini-3.5-transcribe-live", "kind": "asr", "in": 1_000_000, "out": 0, "audio_s": 2.0})
    s = c.get(f"/api/rooms/{room.id}/stats", headers={"Authorization": f"Bearer {room.token}"}).json()
    assert (s["usd"], s["speech_s"]) == (7.0, 4.0)


def test_live_room_survives_restart_and_empty_room_ends(world):
    with world.client() as c:
        room = create(c)
    with world.client() as c:
        c.world, c.manager = world, c.app.state.rooms
        assert join(c, room.code).status_code == 200
        tick(c, 599_000); assert len(c.get("/api/rooms").json()) == 1
        tick(c, 2_000); assert c.get("/api/rooms").json() == []
        assert c.manager.store.room(room.id)["ended_at"] == world.time


def test_info_returns_public_url(c):
    assert c.get("/api/info").json() == {"public_url": "https://192.168.1.20:8443", "missing_key": False}


def test_solo_app_does_not_create_a_database(tmp_path):
    World(tmp_path).client()
    assert not (tmp_path / "r.db").exists()
