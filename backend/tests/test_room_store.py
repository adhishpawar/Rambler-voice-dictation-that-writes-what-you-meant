import sqlite3

import pytest

from rambler.rooms.store import Message, RoomStore


@pytest.fixture
def store(tmp_path):
    s = RoomStore(tmp_path / "sub" / "r.db")
    yield s
    s.close()


def msg(at=1000, text="hi", pid=None, status="raw"):
    return Message(participant_id=pid, started_at=at, raw=text, text=text, status=status)


def setup(store, code="0482"):
    room = store.create_room("Plan", code, 1)
    pid = store.add_participant(room, "Ann", "violet", "tok" + code, "dev", True, 2)
    return room, pid


def test_constructing_does_not_create_a_file(tmp_path):
    RoomStore(tmp_path / "x.db")
    assert not (tmp_path / "x.db").exists()


def test_code_keeps_leading_zeros(store):
    setup(store)
    assert store.live_rooms()[0]["code"] == "0482"


def test_two_live_rooms_cannot_share_a_code(store):
    setup(store)
    with pytest.raises(sqlite3.IntegrityError):
        store.create_room("Other", "0482", 1)


def test_everything_survives_reopen(store):
    room, pid = setup(store)
    m = msg(pid=pid)
    store.save(room, "message", {}, 5, message=m, audio=(pid, 7, 41))
    m.text, m.status = "Hi.", "clean"
    store.save(room, "message", {}, 6, message=m)
    before = store.messages(room), store.events_after(room, 0)
    store.close()
    again = RoomStore(store.path)
    assert (again.messages(room), again.events_after(room, 0)) == before
    p = again.participants(room)[0]
    assert (p["name"], p["audio_stream"], p["audio_saved"]) == ("Ann", 7, 41)
    assert len(before[0]) == 1 and before[0][0].text == "Hi." and before[0][0].raw == "hi"
    again.close()


def test_messages_sort_by_spoken_time(store):
    room, _ = setup(store)
    for at in (3000, 1000, 2000, 2000):
        store.save(room, "message", {}, 5, message=msg(at))
    got = store.messages(room)
    assert [m.started_at for m in got] == [1000, 2000, 2000, 3000] and got[1].id < got[2].id


def test_removed_messages_are_not_listed(store):
    room, _ = setup(store)
    store.save(room, "message", {}, 5, message=msg(status="removed"))
    assert store.messages(room) == [] and len(store.events_after(room, 0)) == 1


def test_events_after_returns_only_newer_in_order(store):
    room, pid = setup(store)
    seqs = [store.save(room, "muted", {"participant_id": pid, "on": bool(i)}, 5 + i) for i in range(3)]
    assert seqs == [1, 2, 3]
    assert [(e["seq"], e["type"], e["on"]) for e in store.events_after(room, 1)] == [(2, "muted", True), (3, "muted", True)]


def test_event_numbers_are_per_room(store):
    a, _ = setup(store, "0001"); b, _ = setup(store, "0002")
    store.save(a, "muted", {}, 1)
    assert store.save(b, "muted", {}, 1) == 1


def test_failed_save_changes_nothing(store):
    room, pid = setup(store)
    m = msg()
    with pytest.raises(TypeError):
        store.save(room, "message", {"bad": object()}, 5, message=m, audio=(pid, 1, 9))
    assert store.messages(room) == [] and store.events_after(room, 0) == [] and m.id == 0
    assert store.participants(room)[0]["audio_saved"] is None


def test_ending_frees_the_code(store):
    room, _ = setup(store)
    store.end_room(room, 9)
    assert store.live_rooms() == [] and store.room(room)["ended_at"] == 9
    assert store.create_room("Next", "0482", 10) != room


def test_history_by_device(store):
    a, _ = setup(store, "0001")
    b = store.create_room("Other", "0002", 3)
    store.add_participant(b, "Bo", "mint", "t2", "dev2", True, 3)
    assert [r["id"] for r in store.rooms_for_device("dev")] == [a]
    assert [r["id"] for r in store.rooms_for_device("dev", everyone=True)] == [b, a]
    assert store.rooms_for_device("dev")[0]["people"] == ["Ann"]


def test_delete_removes_all_rows_of_that_room_only(store):
    a, pa = setup(store, "0001"); b, pb = setup(store, "0002")
    for r, p in ((a, pa), (b, pb)):
        store.save(r, "message", {}, 5, message=msg(pid=p))
    store.delete_room(a)
    assert store.room(a) is None and store.messages(a) == [] and store.events_after(a, 0) == [] and store.participants(a) == []
    assert len(store.messages(b)) == 1 and len(store.participants(b)) == 1
