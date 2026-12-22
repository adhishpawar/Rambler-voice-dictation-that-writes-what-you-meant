import asyncio

import pytest

from rambler.ops import InsertContent
from rambler.processor import ProcessResult
from rambler.rooms.room import Outbox, Room
from rambler.rooms.store import RoomStore
from rambler.runs import Run
from rambler.speech import SpeechEvent
from rambler.usage import UsageTracker


class FakeProcessor:
    """Adds a full stop. An utterance named in `hold` waits for its event first."""

    def __init__(self): self.hold: dict[str, asyncio.Event] = {}

    async def process(self, buffer, raw, mode, force_content=False):
        if raw in self.hold:
            await self.hold[raw].wait()
        return ProcessResult([InsertContent(text=raw[:1].upper() + raw[1:] + "!")], used_llm=True)


class Rig:
    def __init__(self, tmp_path):
        self.time = 10_000
        self.store = RoomStore(tmp_path / "r.db")
        self.id = self.store.create_room("Plan", "0482", 0)
        self.people = [self.store.add_participant(self.id, n, "violet", n, n, n == "Ann", 0) for n in ("Ann", "Bo")]
        self.proc = FakeProcessor()
        self.room = Room(self.store, self.store.room(self.id), self.proc, lambda: self.time)
        self.run = Run(UsageTracker(tmp_path / "u.jsonl"))
        self.a, self.b = self.people

    def utt(self, start=9000, end=9500):
        u = self.run.new_utterance()
        u.start_ms, u.end_ms = start, end
        return u

    async def start(self, who, start=9000):
        u = self.utt(start, start + 500)
        await self.room.put(who, SpeechEvent("started", u))
        return u

    async def final(self, who, u, text, **kw):
        await self.room.put(who, SpeechEvent("final", u, text, **kw))

    async def say(self, who, text, start=9000):
        await self.final(who, await self.start(who, start), text)

    def saved(self): return [(m.participant_id, m.text, m.status) for m in self.store.messages(self.id)]


@pytest.fixture
async def rig(tmp_path):
    r = Rig(tmp_path)
    yield r
    await r.room.close()
    r.store.close()


def unsent(box):
    out = []
    while (m := box.pop()) is not None:
        out.append(m)
    return out


def messages(box): return [m for m in unsent(box) if m["type"] == "message"]


async def test_final_becomes_raw_then_clean(rig):
    box = rig.room.attach(rig.a)
    await rig.say(rig.a, "um we ship friday"); await rig.room.drain()
    got = messages(box)
    assert [m["status"] for m in got] == ["speaking", "pending", "clean"]
    assert got[1]["text"] == "We ship friday."
    assert {m["raw"] for m in got[1:]} == {"um we ship friday"}
    assert [m["seq"] for m in got] == [1, 2, 3]


async def test_accepted_cleanup_ends_clean(rig):
    await rig.say(rig.a, "we ship friday"); await rig.room.drain()
    assert rig.saved() == [(rig.a, "We ship friday!", "clean")]


async def test_overlapping_speakers_stay_separate(rig):
    ua, ub = await rig.start(rig.a, 9000), await rig.start(rig.b, 9100)
    await rig.final(rig.b, ub, "no tuesday"); await rig.final(rig.a, ua, "ship friday")
    await rig.room.drain()
    assert rig.saved() == [(rig.a, "Ship friday!", "clean"), (rig.b, "No tuesday!", "clean")]


async def test_late_sentence_takes_its_spoken_place(rig):
    await rig.say(rig.a, "second", 9000); await rig.say(rig.b, "first", 6000); await rig.room.drain()
    got = rig.store.messages(rig.id)
    assert [(m.text, m.late) for m in got] == [("First!", True), ("Second!", False)]


async def test_slow_cleanup_does_not_block_others(rig):
    gate = rig.proc.hold["slow one"] = asyncio.Event()
    await rig.say(rig.a, "slow one"); await rig.say(rig.b, "quick one", 9100)
    await asyncio.sleep(0.05)
    assert [s[2] for s in rig.saved()] == ["pending", "clean"]
    gate.set(); await rig.room.drain()


async def test_filler_only_speech_is_removed(rig):
    box = rig.room.attach(rig.a)
    await rig.say(rig.a, "um uh"); await rig.room.drain()
    assert rig.saved() == [] and messages(box)[-1]["status"] == "removed"


async def test_incomplete_transcript_is_marked_failed(rig):
    await rig.final(rig.a, await rig.start(rig.a), "", complete=False)
    await rig.room.put(rig.b, SpeechEvent("ignored", await rig.start(rig.b, 9100), complete=False))
    assert rig.saved() == [(rig.a, "", "failed"), (rig.b, "", "failed")]


async def test_part_of_an_incomplete_transcript_is_kept(rig):
    await rig.final(rig.a, await rig.start(rig.a), "we ship", complete=False); await rig.room.drain()
    assert rig.saved() == [(rig.a, "We ship.", "failed")]


async def test_short_utterance_that_never_started_still_appears(rig):
    await rig.final(rig.a, rig.utt(), "yes"); await rig.room.drain()
    assert rig.saved() == [(rig.a, "Yes!", "clean")]


async def test_edit_wins_over_running_cleanup(rig):
    gate = rig.proc.hold["ship friday"] = asyncio.Event()
    await rig.say(rig.a, "ship friday")
    mid = rig.store.messages(rig.id)[0].id
    assert await rig.room.edit(rig.a, mid, "  Ship Monday. ")
    gate.set(); await rig.room.drain()
    m = rig.store.messages(rig.id)[0]
    assert (m.text, m.raw, m.edited) == ("Ship Monday.", "ship friday", True)
    e = [e for e in rig.store.events_after(rig.id, 0) if e["type"] == "edited"]
    assert [(x["old"], x["new"]) for x in e] == [("Ship friday.", "Ship Monday.")]


async def test_cannot_edit_someone_elses_message(rig):
    await rig.say(rig.a, "ship friday"); await rig.room.drain()
    before = rig.saved()
    assert not await rig.room.edit(rig.b, rig.store.messages(rig.id)[0].id, "x")
    assert not await rig.room.edit(rig.a, 999, "x")
    assert rig.saved() == before


async def test_blank_edit_removes_the_message(rig):
    await rig.say(rig.a, "ship friday"); await rig.room.drain()
    assert await rig.room.edit(rig.a, rig.store.messages(rig.id)[0].id, "  ")
    assert rig.saved() == []


async def test_partials_are_limited_and_replaced(rig):
    box = rig.room.attach(rig.b)
    u = await rig.start(rig.a)
    for i in range(10):
        rig.time += 10
        await rig.room.put(rig.a, SpeechEvent("partial", u, f"word {i}"))
    assert [m["text"] for m in unsent(box) if m["type"] == "partial"] == ["word 0"]
    rig.time += 500
    await rig.room.put(rig.a, SpeechEvent("partial", u, "newer"))
    rig.time += 500
    await rig.room.put(rig.a, SpeechEvent("partial", u, "newest"))
    assert [m["text"] for m in unsent(box)] == ["newest"]


async def test_final_drops_an_unsent_partial(rig):
    box = rig.room.attach(rig.b)
    u = await rig.start(rig.a)
    await rig.room.put(rig.a, SpeechEvent("partial", u, "ship"))
    await rig.final(rig.a, u, "ship friday"); await rig.room.drain()
    assert not any(m["type"] == "partial" for m in unsent(box))


async def test_slow_device_does_not_delay_others(rig):
    stuck, good = rig.room.attach(rig.a), rig.room.attach(rig.b)
    for i in range(5):
        await rig.say(rig.a, f"sentence {i}")
    await rig.room.drain()
    assert len(messages(good)) == 15 and not stuck.overflowed


def test_outbox_overflow():
    box = Outbox()
    for i in range(2001):
        box.push({"type": "message", "id": i})
    assert box.overflowed


async def test_store_failure_does_not_stop_the_room(rig, monkeypatch):
    box = rig.room.attach(rig.b)
    real, calls = rig.store.save, []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk full")
        return real(*a, **kw)
    monkeypatch.setattr(rig.store, "save", flaky)
    await rig.say(rig.a, "one"); await rig.say(rig.a, "two", 9200); await rig.room.drain()
    assert [s[1] for s in rig.saved()] == ["One!", "Two!"]
    assert any(m["type"] == "problem" for m in unsent(box))


async def test_audio_position_is_stored_with_the_text(rig):
    u = await rig.start(rig.a)
    await rig.room.put(rig.a, SpeechEvent("final", u, "hello"), audio=(7, 41))
    p = rig.store.participants(rig.id)[0]
    assert (p["audio_stream"], p["audio_saved"]) == (7, 41)


async def test_gap_is_visible(rig):
    await rig.room.gap(rig.a, 9000, 12)
    m = rig.store.messages(rig.id)[0]
    assert (m.status, m.started_at, m.ended_at) == ("gap", 9000, 21_000)


async def test_people_show_who_speaks(rig):
    box = rig.room.attach(rig.b)
    rig.room.set_person(rig.a, connected=True, muted=False)
    await rig.start(rig.a)
    people = [m for m in unsent(box) if m["type"] == "people"][-1]["people"]
    assert [(p["name"], p["state"]) for p in people] == [("Ann", "speaking"), ("Bo", "offline")]


async def test_end_waits_for_outstanding_text(rig):
    u = await rig.start(rig.a)
    ending = asyncio.create_task(rig.room.end())
    await asyncio.sleep(0.1)
    await rig.final(rig.a, u, "last words"); await ending
    assert rig.saved() == [(rig.a, "Last words!", "clean")] and rig.store.room(rig.id)["ended_at"]


async def test_end_marks_sentences_without_text_as_failed(rig):
    box = rig.room.attach(rig.b)
    u = await rig.start(rig.a)
    await rig.room.end(wait_s=0.05)
    assert rig.saved() == [(rig.a, "", "failed")] and "ended" in [m["type"] for m in unsent(box)]
    await rig.final(rig.a, u, "too late")
    assert rig.saved() == [(rig.a, "", "failed")]


async def test_reload_finishes_what_a_restart_interrupted(rig):
    rig.proc.hold["ship friday"] = asyncio.Event()
    await rig.say(rig.a, "ship friday"); await rig.start(rig.b, 9100)
    await rig.room.close()
    rig.proc.hold.clear()
    again = Room(rig.store, rig.store.room(rig.id), rig.proc, lambda: rig.time)
    await again.recover(); await again.drain()
    assert rig.saved() == [(rig.a, "Ship friday!", "clean")]
    await again.close()
