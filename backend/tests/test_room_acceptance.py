"""The promises of a shared session, through the real HTTP and WebSocket routes.
scripts/room_check.py proves the same with a server process that is killed, over a slow connection."""
import pytest

from fakes import SILENCE, SPEECH
from rambler.rooms.uplink import AUDIO, HEADER
from test_room_api import T0, World, create, join
from test_room_ws import Device

ORIGIN = T0 - 60_000


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    w.time = ORIGIN                                              # joined, then spoke for up to a minute
    return w


def talk_until_now(world): world.time = T0


def sentences(count, loud=8, quiet=14):
    """Packets of `count` sentences, as a device records them, and when each sentence began."""
    pcm = ([SPEECH * 3] * loud + [SILENCE * 3] * quiet) * count
    return ([HEADER.pack(AUDIO, i, 90 * i) + p for i, p in enumerate(pcm)],
            [ORIGIN + 90 * (loud + quiet) * n for n in range(count)])


def transcript(c, room):
    return c.get(f"/api/rooms/{room.id}/transcript", headers={"Authorization": f"Bearer {room.token}"}).json()


def begins(messages): return [m["started_at"] for m in messages]


def test_a_drop_loses_nothing_and_keeps_the_order(world):
    with world.client() as c:
        room = create(c)
        talk_until_now(world)
        packets, began = sentences(12)
        d = Device(c, room.id, room.token)
        for p in packets[:50]:
            d.ws.send_bytes(p)
        d.sync(); d.close()
        d = Device(c, room.id, room.token)                       # 214 packets (19 s) were recorded meanwhile
        assert d.welcome["next_audio"] == 50
        for p in packets[40:]:                                   # some are sent twice
            d.ws.send_bytes(p)
        while sum(m["type"] == "message" and m["status"] == "clean" for m in d.got) < 10:
            d.got.append(d.ws.receive_json())
        got = transcript(c, room)["messages"]
        d.close()
    assert [m["status"] for m in got] == ["clean"] * 12
    assert all(abs(a - b) <= 400 for a, b in zip(begins(got), began)) and begins(got) == sorted(begins(got))


def test_overlapping_speakers_stay_separate(world):
    with world.client() as c:
        room = create(c)
        people = [room.token] + [join(c, room.code, n).json()["token"] for n in ("Bo", "Cy")]
        devices = [Device(c, room.id, t) for t in people]
        packets, _ = sentences(3)
        for p in packets:                                        # all three at the same moment
            for d in devices:
                d.ws.send_bytes(p)
        for d in devices:
            for _ in range(9):
                d.wait("message", status="clean")
        got = transcript(c, room)["messages"]
        for d in devices:
            d.close()
    ids = [d.welcome["me"]["id"] for d in devices]
    assert len(set(ids)) == 3 and [sum(m["participant_id"] == i for m in got) for i in ids] == [3, 3, 3]


def test_a_restart_keeps_every_text(world):
    packets, _ = sentences(4)
    with world.client() as c:
        room = create(c)
        talk_until_now(world)
        d = Device(c, room.id, room.token)
        for p in packets[:50]:                                   # two sentences and the start of the third
            d.ws.send_bytes(p)
        for _ in range(2):
            d.wait("message", status="clean")
        d.sync()
        while (saved := d.wait("ack")["saved"]) < 40:
            pass
        d.close()
    with world.client() as c:
        d = Device(c, room.id, room.token)
        wanted = d.welcome["next_audio"]
        assert wanted <= saved + 1 <= 50                         # the device still has everything the server wants
        for p in packets[wanted:]:
            d.ws.send_bytes(p)
        for _ in range(2):
            d.wait("message", status="clean")
        got = [m for m in transcript(c, room)["messages"] if m["status"] != "removed"]
        d.close()
    assert [m["status"] for m in got] == ["clean"] * 4 and len(set(begins(got))) == 4
