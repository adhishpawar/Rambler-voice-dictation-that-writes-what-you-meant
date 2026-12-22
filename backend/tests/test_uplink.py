import asyncio

import pytest

from fakes import SILENCE, SPEECH, FakeASR, FakeVAD
from rambler.asr_base import AsrEvent
from rambler.problems import NETWORK, QUOTA
from rambler.rooms.room import Room
from rambler.rooms.store import RoomStore
from rambler.rooms.uplink import AUDIO, HEADER, PAUSE, Speaker
from rambler.runs import Run
from rambler.speech import SpeechPipeline
from rambler.usage import UsageTracker
from test_room import FakeProcessor

LOUD, QUIET = SPEECH * 3, SILENCE * 3        # 90 ms


def packet(seq, pcm=LOUD, kind=AUDIO, at=None):
    return HEADER.pack(kind, seq, 90 * seq if at is None else at) + pcm


class Rig:
    """One room and one speaker; restart() rebuilds both from the same database file."""

    def __init__(self, tmp_path):
        FakeASR.instances.clear()
        self.time, self.asr_factory, self.problems = 1_100_000, FakeASR, []
        self.path, self.usage = tmp_path / "r.db", UsageTracker(tmp_path / "u.jsonl")
        self.store = RoomStore(self.path)
        self.id = self.store.create_room("Plan", "0482", 0)
        self.pid = self.store.add_participant(self.id, "Ann", "violet", "t", "d", True, 0)
        self.build()

    def build(self):
        self.room = Room(self.store, self.store.room(self.id), FakeProcessor(), lambda: self.time)
        self.frames = []
        self.sp = Speaker(self.room, self.store, self.pid, self.pipeline, Run(self.usage), lambda: self.time,
                          on_problem=self.problems.append, retry_s=0.01)
        self.sp.connected = True

    def pipeline(self, emit):
        p = SpeechPipeline(lambda: self.asr_factory(), FakeVAD(), emit, short_ms=300, long_ms=1000,
                           min_speech_ms=250, commands=False)
        feed = p.feed

        async def spy(frame, at_ms=0, seq=0, **kw):
            self.frames.append(seq)
            await feed(frame, at_ms, seq, **kw)
        p.feed = spy
        return p

    def use(self, asr_factory):
        """Another speech service from the start; the pipeline makes its adapter when it is built."""
        self.asr_factory = asr_factory
        self.build()
        self.sp.open(1, 1_000_000, None)

    async def restart(self):
        await self.sp.close(); await self.room.close(); self.store.close()
        self.store = RoomStore(self.path)
        self.build()
        await self.room.recover()

    async def send(self, seqs, pcm=LOUD):
        for s in seqs:
            self.sp.receive(packet(s, pcm))
        await self.settle()

    async def settle(self):
        await self.sp.idle(); await asyncio.sleep(0.01); await self.room.drain()

    def rows(self): return [(m.text, m.status) for m in self.store.messages(self.id)]

    def saved(self):
        p = self.store.participants(self.id)[0]
        return None if p["audio_stream"] is None else (p["audio_stream"], p["audio_saved"])


@pytest.fixture
async def rig(tmp_path):
    r = Rig(tmp_path)
    assert r.sp.open(1, 1_000_000, None) == 0
    yield r
    await r.sp.close(); await r.room.close(); r.store.close()


async def test_repeated_packets_are_ignored(rig):
    await rig.send(range(6)); await rig.send(range(3, 9))
    assert rig.frames == [s for s in range(9) for _ in range(3)]


async def test_missing_numbers_become_a_visible_gap(rig):
    await rig.send(range(6)); await rig.send([139])
    gaps = [m for m in rig.store.messages(rig.id) if m.status == "gap"]
    assert len(gaps) == 1 and gaps[0].ended_at - gaps[0].started_at == 12_000
    assert ("Hello!", "clean") in rig.rows()                       # what was said before the gap is closed and kept


async def test_saved_stays_behind_open_sentence(rig):
    await rig.send(range(40), QUIET); await rig.send(range(40, 60))
    assert rig.sp.acks["received"] == 59 and rig.sp.acks["saved"] == 36          # 37-39 are its pre-roll
    await rig.send(range(60, 75), QUIET)
    assert rig.sp.acks["saved"] > 60 and rig.rows() == [("Hello!", "clean")]


async def test_reconnect_resumes_from_received(rig):
    await rig.send(range(10))
    assert rig.sp.open(1, 1_000_000, rig.saved()) == 10


async def test_after_restart_resumes_from_saved(rig):
    await rig.send(range(40), QUIET); await rig.send(range(40, 50))
    acks = rig.sp.take_acks()
    await rig.restart()
    assert rig.rows() == []                                        # the open sentence will be sent again
    assert rig.sp.open(1, 1_000_000, rig.saved()) == acks["saved"] + 1 == 37
    await rig.send(range(37, 50)); await rig.send(range(50, 65), QUIET)
    assert rig.rows() == [("Hello!", "clean")]


async def test_restart_does_not_duplicate_a_finished_sentence(rig):
    await rig.send(range(20)); await rig.send(range(20, 35), QUIET)
    await rig.restart()
    start = rig.sp.open(1, 1_000_000, rig.saved())
    assert start > 20
    await rig.send(range(start, 60), QUIET)
    assert rig.rows() == [("Hello!", "clean")]


async def test_two_restarts_never_ask_for_packets_the_device_dropped(rig):
    await rig.send(range(40), QUIET)
    first = rig.sp.take_acks()["saved"]
    await rig.restart(); rig.sp.open(1, 1_000_000, rig.saved())
    await rig.send([first + 1], QUIET); assert rig.sp.take_acks()["saved"] >= first


async def test_reload_starts_a_new_stream(rig):
    await rig.send(range(20))
    assert rig.sp.open(2, 1_050_000, rig.saved()) == 0
    await rig.settle()
    assert rig.rows() == [("Hello!", "clean")]
    await rig.send(range(15)); await rig.send(range(15, 30), QUIET)
    assert rig.rows() == [("Hello!", "clean")] * 2
    assert rig.sp.acks["received"] == 29 and rig.saved()[0] == 2 and rig.saved()[1] < 29


async def test_pause_closes_the_sentence(rig):
    await rig.send(range(10))
    rig.sp.receive(packet(10, b"", PAUSE)); await rig.settle()
    assert rig.rows() == [("Hello!", "clean")] and rig.sp.acks["received"] == 10


@pytest.mark.parametrize("connected,wait", [(True, 5_000), (False, 90_000)])
async def test_silent_connection_closes_the_sentence(rig, connected, wait):
    await rig.send(range(10)); rig.sp.connected = connected
    rig.time += wait - 100; rig.sp.tick(); await rig.settle()
    assert rig.rows()[0][1] == "speaking"
    rig.time += 200; rig.sp.tick(); await rig.settle()
    assert rig.rows() == [("Hello!", "clean")]


async def test_time_uses_corrected_device_clock(rig):
    for i in range(10):
        rig.sp.receive(packet(i, at=1500 + 90 * i))
    await rig.settle()
    assert rig.store.messages(rig.id)[0].started_at == 1_001_500


async def test_future_time_is_limited_to_now(rig):
    rig.sp.set_origin(9_000_000)
    await rig.send(range(10))
    assert rig.store.messages(rig.id)[0].started_at == rig.time


async def test_a_sentence_never_ends_before_it_begins(rig):
    rig.sp.set_origin(9_000_000)                                  # every packet gets the same limited time
    await rig.send(range(8)); await rig.send(range(8, 22), QUIET)
    m = rig.store.messages(rig.id)[0]
    assert m.status == "clean" and m.ended_at >= m.started_at


async def test_receive_does_not_wait_for_slow_speech_service(rig):
    gate = asyncio.Event()

    class Slow(FakeASR):
        async def send_audio(self, pcm): await gate.wait()
    rig.use(Slow)
    for i in range(100):
        rig.sp.receive(packet(i))
    await asyncio.sleep(0.02)
    assert rig.sp.acks["received"] == 99 and rig.sp.acks["saved"] == -1
    gate.set(); await rig.settle()
    assert len(rig.frames) == 300


async def test_malformed_packet_is_ignored(rig):
    for bad in (b"abc", packet(0, kind=7), packet(0, b"\x01\x00\x01"), packet(0, b""), packet(0, LOUD * 9)):
        rig.sp.receive(bad)
    await rig.settle()
    assert rig.frames == [] and rig.sp.acks["received"] == -1


class Refusing(FakeASR):
    """connect() fails with `error` until `failures` runs out."""
    error, failures = ConnectionError("no route"), 2

    async def connect(self):
        if type(self).failures > 0:
            type(self).failures -= 1
            raise type(self).error
        await super().connect()


async def test_short_network_loss_when_connecting_loses_nothing(rig):
    Refusing.error, Refusing.failures = ConnectionError("no route"), 2
    rig.use(Refusing)
    await rig.send(range(20)); await rig.send(range(20, 35), QUIET)
    assert rig.rows() == [("Hello!", "clean")] and rig.problems == []


async def test_no_credit_is_reported_and_the_time_is_shown_as_missing(rig):
    Refusing.error, Refusing.failures = RuntimeError("quota exceeded"), 1
    rig.use(Refusing)
    await rig.send(range(30))
    assert [p.code for p in rig.problems] == ["quota"]
    rig.time += 31_000                                               # tried again after 30 s
    await rig.send(range(30, 50)); await rig.send(range(50, 65), QUIET)
    got = rig.store.messages(rig.id)
    assert [m.status for m in got] == ["gap", "clean"] and got[0].started_at == 1_000_000


async def test_connection_that_dies_marks_the_sentence_failed(rig):
    await rig.send(range(10))
    await FakeASR.instances[-1].q.put(AsrEvent("status", "error", problem=NETWORK)); await asyncio.sleep(0.1)
    assert rig.rows() == [("", "failed")] and rig.problems == [NETWORK]


async def test_counts_for_the_host(rig):
    await rig.send(range(10)); await FakeASR.instances[-1].q.put(AsrEvent("status", "reconnecting"))
    await rig.send([32]); await rig.settle()
    s = rig.sp.stats()
    assert s["reconnects"] == 1 and s["missing_s"] == 2 and s["usd"] == 0


async def test_unmuted_without_audio_is_shown(rig):
    rig.room.set_person(rig.pid, connected=True, muted=False)
    state = lambda: rig.room.people()[0]["state"]
    await rig.send([0], QUIET); rig.sp.tick(); assert state() == "listening"
    rig.time += 5_100; rig.sp.tick(); assert state() == "silent"
    await rig.send([1], QUIET); assert state() == "listening"
    rig.time += 5_100; rig.room.set_person(rig.pid, muted=True); rig.sp.tick(); assert state() == "muted"


async def test_giving_up_shows_the_speech_that_was_still_waiting(rig):
    class Stuck(FakeASR):
        async def send_audio(self, pcm): await asyncio.Event().wait()
    rig.use(Stuck)
    for i in range(100):
        rig.sp.receive(packet(i))
    await asyncio.sleep(0.02)
    await asyncio.wait_for(rig.sp.give_up(), 1); await rig.room.drain()
    [gap] = [m for m in rig.store.messages(rig.id) if m.status == "gap"]
    assert 8_000 <= gap.ended_at - gap.started_at <= 9_000
    rig.sp.receive(packet(100)); await asyncio.wait_for(rig.sp.finish(), 1)         # nothing starts again


async def test_a_short_noise_without_an_answer_leaves_no_message(rig):
    class Mute(FakeASR):
        async def activity_end(self): await self.q.put(AsrEvent("final", "", complete=False))
    rig.use(Mute)
    await rig.send(range(1)); await rig.send(range(1, 15), QUIET)
    assert rig.rows() == []
