import asyncio

import pytest

from fakes import SILENCE, SPEECH, FakeASR, FakeVAD
from rambler.asr_base import AsrEvent
from rambler.problems import QUOTA
from rambler.runs import Run
from rambler.speech import SpeechPipeline
from rambler.usage import UsageTracker


class Rig:
    def __init__(self, tmp_path, commands=False):
        FakeASR.instances.clear()
        self.events = []
        self.run = Run(UsageTracker(tmp_path / "u.jsonl"))
        self.pipe = SpeechPipeline(FakeASR, FakeVAD(), self.emit, short_ms=300, long_ms=1000, min_speech_ms=250,
                                   commands=commands)
        self.n = 0

    async def emit(self, ev): self.events.append(ev)

    async def feed(self, frame, count):
        for _ in range(count):
            await self.pipe.feed(frame, at_ms=1000 + 30 * self.n, seq=self.n)
            self.n += 1
        await asyncio.sleep(0.01)

    @property
    def kinds(self): return [e.kind for e in self.events]


@pytest.fixture
async def rig(tmp_path):
    r = Rig(tmp_path)
    await r.pipe.start(r.run)
    yield r
    await r.pipe.close()


async def test_started_waits_for_min_speech(rig):
    await rig.feed(SPEECH, 8)
    assert rig.kinds == []
    await rig.feed(SPEECH, 5)
    assert rig.kinds == ["started"]


async def test_short_burst_never_starts(rig):
    await rig.feed(SPEECH, 3); await rig.feed(SILENCE, 40)
    assert rig.kinds == ["ignored"]
    assert rig.pipe.outstanding == []


async def test_final_carries_its_utterance_times(rig):
    await rig.feed(SPEECH, 20); await rig.feed(SILENCE, 40)
    final = rig.events[-1]
    assert (final.kind, final.text) == ("final", "hello")
    assert (final.utt.start_ms, final.utt.end_ms, final.utt.first_seq) == (1000, 1600, 0)


async def test_first_seq_includes_the_preroll(rig):
    await rig.feed(SILENCE, 30); await rig.feed(SPEECH, 10)
    utt = rig.events[0].utt
    assert utt.first_seq == 21 and utt.start_ms == 1900


async def test_finish_closes_open_utterance(rig):
    await rig.feed(SPEECH, 20)
    assert rig.pipe.speaking and len(rig.pipe.outstanding) == 1
    await rig.pipe.finish(); await asyncio.sleep(0.01)
    assert rig.kinds == ["started", "final"] and not rig.pipe.speaking and rig.pipe.outstanding == []


@pytest.mark.parametrize("commands,finals", [(True, 1), (False, 0)])
async def test_only_commands_shorten_the_silence(tmp_path, commands, finals):
    r = Rig(tmp_path, commands)
    await r.pipe.start(r.run)
    await r.feed(SPEECH, 20)
    await FakeASR.instances[0].q.put(AsrEvent("partial", "delete last word"))
    await r.feed(SPEECH, 1); await r.feed(SILENCE, 12)            # 360 ms
    assert r.kinds.count("final") == finals
    await r.pipe.close()


async def test_fatal_status_ignores_outstanding(rig):
    await rig.feed(SPEECH, 20)
    await FakeASR.instances[0].q.put(AsrEvent("status", "error", problem=QUOTA)); await asyncio.sleep(0.01)
    assert rig.kinds == ["started", "ignored", "status"]
    assert rig.events[1].complete is False and rig.events[2].problem is QUOTA
    await rig.feed(SPEECH, 5)                                     # not started: nothing happens
    await rig.pipe.start(rig.run)
    assert [a.connects for a in FakeASR.instances] == [1, 1]
