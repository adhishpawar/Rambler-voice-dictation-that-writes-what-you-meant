import json

import pytest

from rambler.runs import Run, build_summary
from rambler.usage import UsageTracker, current_utterance

LLM, ASR = "gemini-3.5-flash-lite", "gemini-3.5-transcribe-live"


@pytest.fixture
def tracker(tmp_path):
    return UsageTracker(tmp_path / "u.jsonl")


def record(utt, tracker, model, tin, tout, **extra):
    token = current_utterance.set(utt)
    try:
        tracker.record(model, tin, tout, **extra)
    finally:
        current_utterance.reset(token)


def done(utt, kind="content", path="llm"):
    return utt.complete(kind=kind, path=path, action="Added text", said="hi")


def test_call_inside_utterance_lands_in_its_run(tracker):
    run = Run(tracker)
    u = run.new_utterance()
    record(u, tracker, ASR, 250, 29, kind="asr", audio_s=10.0, estimated=True)
    record(u, tracker, LLM, 1000, 100)
    snap = run.snapshot()
    rows = {r["purpose"]: r for r in snap["rows"]}
    assert rows["speech"]["estimated"] and rows["speech"]["audio_s"] == 10.0
    assert not rows["cleanup"]["estimated"] and rows["cleanup"]["tokens_in"] == 1000
    assert rows["cleanup"]["usd"] == pytest.approx(0.00055)
    assert snap["total"]["usd"] == pytest.approx(rows["speech"]["usd"] + rows["cleanup"]["usd"])
    logged = [json.loads(l) for l in tracker.path.read_text().splitlines()]
    assert all(r["run_id"] == run.id for r in logged)
    act = done(u)
    assert act["type"] == "activity" and act["tokens_in"] == 1250 and act["tokens_out"] == 129


def test_call_outside_a_run_is_only_logged(tracker):
    run = Run(tracker)
    tracker.record(LLM, 5, 5)
    assert run.snapshot()["rows"] == []


def test_cost_stays_with_its_own_run(tracker):
    old, new = Run(tracker), Run(tracker)
    u = old.new_utterance()
    old.request_stop()
    new.new_utterance()
    record(u, tracker, LLM, 100, 10)
    assert old.snapshot()["total"]["tokens_in"] == 100 and new.snapshot()["total"]["tokens_in"] == 0


def test_stopping_until_last_utterance_completes(tracker):
    run = Run(tracker)
    a, b = run.new_utterance(), run.new_utterance()
    assert run.state == "running"
    run.request_stop()
    done(a)
    assert run.state == "stopping"
    done(b, kind="ignored", path="ignored")
    done(b, kind="ignored", path="ignored")              # idempotent
    assert run.state == "stopped" and run.snapshot()["counts"]["ignored"] == 1


def test_duration_freezes_when_stopped(tracker):
    run = Run(tracker)
    run.request_stop()
    first = run.snapshot()["duration_s"]
    assert run.state == "stopped" and run.snapshot()["duration_s"] == first


def test_unpriced_model_is_flagged(tracker):
    run = Run(tracker)
    record(run.new_utterance(), tracker, "mystery", 10, 10)
    row = run.snapshot()["rows"][0]
    assert row["priced"] is False and row["usd"] == 0 and row["tokens_in"] == 10


def test_inr_only_with_a_rate(tracker):
    run = Run(tracker, usd_inr=80.0)
    record(run.new_utterance(), tracker, LLM, 1_000_000, 0)
    snap = run.snapshot()
    assert snap["total"]["inr"] == pytest.approx(24.0) and snap["usd_inr"] == 80.0
    assert Run(tracker).snapshot()["total"]["inr"] is None


def test_summary_names_counts_cost_and_speech_share(tracker):
    run = Run(tracker, usd_inr=80.0)
    a, b, c = run.new_utterance(), run.new_utterance(), run.new_utterance()
    record(a, tracker, ASR, 1_000_000, 0, kind="asr", audio_s=31.0)   # $3.50
    record(b, tracker, LLM, 0, 200_000)                               # $0.50
    done(a, kind="command", path="grammar"); done(b); done(c, path="fast")
    text = run.snapshot()["summary"]
    for part in ("3 utterances", "31 s of speech", "1 command", "1 sent to the cleanup model", "1 took the instant path",
                 "$4.0000", "₹320.00", "speech is 88%"):
        assert part in text, (part, text)


def test_empty_run_summary(tracker):
    assert "No speech yet" in build_summary(Run(tracker).snapshot())
