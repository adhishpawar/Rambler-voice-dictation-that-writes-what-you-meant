import asyncio
from types import SimpleNamespace

import pytest

from rambler.asr_base import AsrEvent
from rambler.asr_gemini import GeminiLiveASR, map_message, reconcile
from rambler.usage import UsageTracker

FRAME = b"\x01\x00" * 480        # 30 ms


class FakeTransport:
    def __init__(self, on_end=(), fail_send_after=None):
        self.q: asyncio.Queue = asyncio.Queue()
        self.on_end, self.fail_send_after = list(on_end), fail_send_after
        self.sent: list[int] = []
        self.started = self.ended = 0
        self.closed = False

    def push(self, ev):
        self.q.put_nowait(ev)

    async def send_audio(self, pcm):
        if self.fail_send_after is not None and len(self.sent) >= self.fail_send_after:
            raise ConnectionError("boom")
        self.sent.append(len(pcm))

    async def activity_start(self): self.started += 1

    async def activity_end(self):
        self.ended += 1
        for ev in self.on_end:
            self.push(ev)

    async def events(self):
        while True:
            ev = await self.q.get()
            if ev is None:
                return
            yield ev

    async def close(self):
        self.closed = True
        self.q.put_nowait(None)


class Factory:
    def __init__(self, *transports):
        self.transports, self.calls = list(transports), 0

    async def __call__(self):
        self.calls += 1
        if not self.transports:
            raise ConnectionError("no more")
        return self.transports.pop(0)


async def next_event(it, timeout=2.0):
    return await asyncio.wait_for(it.__anext__(), timeout)


async def until_final(it):
    out = []
    while True:
        ev = await next_event(it)
        out.append(ev)
        if ev.kind == "final":
            return out


def make(tr, **kw):
    kw.setdefault("backoff_s", 0.01)
    kw.setdefault("finalize_timeout_s", 0.2)
    return GeminiLiveASR(Factory(tr), **kw)


async def test_cumulative_partials_then_one_final():
    tr = FakeTransport(on_end=[("final_part", "Hi there."), ("done",)])
    asr = make(tr); await asr.connect(); it = asr.events()
    await asr.activity_start()
    tr.push(("interim", "Hi")); tr.push(("interim", "Hi there"))
    await asyncio.sleep(0.05)
    await asr.activity_end()
    assert await until_final(it) == [AsrEvent("partial", "Hi"), AsrEvent("partial", "Hi there"),
                                     AsrEvent("final", "Hi there.")]
    await asr.close()


def test_clean_transcript_turns_brace_tokens_back_into_spoken_words():
    from rambler.asr_gemini import clean_transcript
    assert clean_transcript("Hi Rahul {comma} new line I will see you tomorrow {fullstop}") == \
        "Hi Rahul comma new line I will see you tomorrow full stop"
    assert clean_transcript("First item {comma} new paragraph {second item") == "First item comma new paragraph second item"
    assert clean_transcript("{newline} next") == "new line next"
    assert clean_transcript("plain text, kept.") == "plain text, kept."
    assert clean_transcript("Hi,\nthere") == "Hi,\nthere"


def test_reconcile():
    assert reconcile("Hi Rahul, new line I will", "Hi Rahul, I will") == "Hi Rahul, new line I will"
    assert reconcile("and colon cancer", "and cancer") == "and colon cancer"
    assert reconcile("and colon cancer", "and cancer:") == "and cancer:"          # symbol present: Gemini converted it
    assert reconcile("Hi, new line", "Hi,\n") == "Hi,\n"
    assert reconcile("so and so", "So and so.") == "So and so."
    assert reconcile("", "x") == "x" and reconcile("only interim", "") == "only interim"


async def test_final_falls_back_to_interim_when_words_dropped():
    tr = FakeTransport(on_end=[("final_part", "Hi Rahul, I will see you."), ("done",)])
    asr = make(tr); await asr.connect(); it = asr.events()
    await asr.activity_start()
    tr.push(("interim", "Hi Rahul, comma new line I will see you.")); await asyncio.sleep(0.05)
    await asr.activity_end()
    assert (await until_final(it))[-1] == AsrEvent("final", "Hi Rahul, comma new line I will see you.")
    await asr.close()


async def test_missing_generation_complete_times_out_to_final():
    tr = FakeTransport(on_end=[("final_part", "Hello.")])               # no "done"
    asr = make(tr, finalize_timeout_s=0.1); await asr.connect(); it = asr.events()
    await asr.activity_start(); await asr.activity_end()
    assert (await until_final(it))[-1] == AsrEvent("final", "Hello.")
    await asr.close()


async def test_final_is_emitted_shortly_after_the_transcript_without_waiting_for_done():
    import time
    tr = FakeTransport(on_end=[("final_part", "New line.")])            # "done" would only come much later
    asr = make(tr, finalize_timeout_s=2.0, grace_s=0.1); await asr.connect(); it = asr.events()
    await asr.activity_start(); await asr.activity_end()
    t0 = time.monotonic()
    assert (await until_final(it))[-1] == AsrEvent("final", "New line.")
    assert time.monotonic() - t0 < 0.6
    await asr.close()


async def test_empty_utterance_gives_empty_final():
    asr = make(FakeTransport(), finalize_timeout_s=0.05); await asr.connect(); it = asr.events()
    await asr.activity_start(); await asr.activity_end()
    assert (await until_final(it))[-1] == AsrEvent("final", "")
    await asr.close()


async def test_audio_is_batched_to_100ms_and_flushed_on_end():
    tr = FakeTransport(on_end=[("done",)])
    asr = make(tr); await asr.connect(); it = asr.events()
    await asr.activity_start()
    for _ in range(4):                                                  # 4 x 960 B = 3840 B
        await asr.send_audio(FRAME)
    assert tr.sent == [3200]
    await asr.activity_end()
    assert tr.sent == [3200, 640]
    await until_final(it); await asr.close()


async def test_audio_outside_utterance_is_ignored():
    tr = FakeTransport()
    asr = make(tr); await asr.connect()
    await asr.send_audio(FRAME * 10)
    assert tr.sent == []
    await asr.close()


async def test_reconnect_replays_utterance():
    first = FakeTransport(fail_send_after=1)
    second = FakeTransport(on_end=[("final_part", "Hi."), ("done",)])
    asr = GeminiLiveASR(Factory(first, second), backoff_s=0.01, finalize_timeout_s=0.5)
    await asr.connect(); it = asr.events()
    await asr.activity_start()
    for _ in range(8):                                                  # 7680 B: 2 chunks, 2nd one fails
        await asr.send_audio(FRAME)
    await asr.activity_end()
    evs = await until_final(it)
    assert AsrEvent("status", "reconnecting") in evs and evs[-1] == AsrEvent("final", "Hi.")
    assert second.started == 1 and sum(second.sent) == 7680 and second.ended >= 1
    await asr.close()


async def test_gives_up_after_retries():
    first = FakeTransport(fail_send_after=0)
    asr = GeminiLiveASR(Factory(first), max_retries=2, backoff_s=0.01)   # factory has nothing left
    await asr.connect(); it = asr.events()
    await asr.activity_start()
    for _ in range(4):
        await asr.send_audio(FRAME)
    seen = [ev async for ev in it]
    assert AsrEvent("status", "reconnecting") in seen and seen[-1] == AsrEvent("status", "error")


async def test_long_session_is_renewed_between_utterances():
    a, b = FakeTransport(), FakeTransport()
    f = Factory(a, b)
    asr = GeminiLiveASR(f, session_max_s=0.0, finalize_timeout_s=0.05)
    await asr.connect()
    await asr.activity_start()
    assert f.calls == 2 and a.closed and b.started == 1
    await asr.close()


async def test_usage_is_recorded(tmp_path):
    tracker = UsageTracker(tmp_path / "u.jsonl")
    tr = FakeTransport(on_end=[("final_part", "Hi."), ("done",)])
    asr = GeminiLiveASR(Factory(tr), model="m", tracker=tracker, finalize_timeout_s=0.5)
    await asr.connect(); it = asr.events()
    await asr.activity_start()
    for _ in range(10):
        await asr.send_audio(FRAME)
    await asr.activity_end(); await until_final(it)
    tot = tracker.totals()
    assert tot["calls"] == 1 and tot["asr_audio_s"] == pytest.approx(0.3)
    await asr.close()


def test_map_message_ignores_model_output():
    sc = SimpleNamespace(model_turn="It is 5 pm", interim_input_transcription=None, input_transcription=None,
                         generation_complete=False, turn_complete=False)
    assert map_message(SimpleNamespace(server_content=sc, usage_metadata=None)) == []
    sc2 = SimpleNamespace(model_turn=None, interim_input_transcription=SimpleNamespace(text="hi"),
                          input_transcription=SimpleNamespace(text="Hi."), generation_complete=True, turn_complete=False)
    assert map_message(SimpleNamespace(server_content=sc2, usage_metadata=None)) == [
        ("interim", "hi"), ("final_part", "Hi."), ("done",)]


# ---- issue #2: the next utterance starts before the previous final has arrived ------------------
def collect(asr):
    finals, events = [], []

    async def read():
        async for ev in asr.events():
            events.append(ev)
            if ev.kind == "final":
                finals.append(ev.text)

    return finals, events, asyncio.create_task(read())


def reply(tr, text):
    tr.push(("final_part", text)); tr.push(("done",))


async def say(asr, frames=4):
    await asr.activity_start()
    for _ in range(frames):
        await asr.send_audio(FRAME)


async def test_early_second_utterance_gets_its_own_final():
    tr = FakeTransport()
    asr = make(tr, finalize_timeout_s=1.0); await asr.connect()
    finals, _, reader = collect(asr)
    await say(asr); await asr.activity_end()
    await say(asr)                                              # before the first reply
    reply(tr, "FIRST."); await asyncio.sleep(0.3)
    await asr.activity_end(); reply(tr, "SECOND."); await asyncio.sleep(0.3)
    assert finals == ["FIRST.", "SECOND."]
    assert tr.started == 2 and sum(tr.sent) == 2 * 4 * len(FRAME)         # no audio lost
    reader.cancel(); await asr.close()


async def test_second_utterance_can_finish_before_the_first_reply():
    tr = FakeTransport()
    asr = make(tr, finalize_timeout_s=1.0); await asr.connect()
    finals, _, reader = collect(asr)
    await say(asr); await asr.activity_end()
    await say(asr); await asr.activity_end()                    # both spoken, nothing back yet
    reply(tr, "FIRST."); await asyncio.sleep(0.3)
    reply(tr, "SECOND."); await asyncio.sleep(0.3)
    assert finals == ["FIRST.", "SECOND."] and tr.ended == 2
    reader.cancel(); await asr.close()


async def test_first_reply_timing_out_does_not_merge_utterances():
    tr = FakeTransport()
    asr = make(tr, finalize_timeout_s=0.1); await asr.connect()
    finals, _, reader = collect(asr)
    await say(asr); await asr.activity_end()
    await say(asr)
    await asyncio.sleep(0.9)                                    # the first never answers
    await asr.activity_end(); reply(tr, "SECOND."); await asyncio.sleep(0.3)
    assert finals == ["", "SECOND."]
    reader.cancel(); await asr.close()


async def test_late_done_of_the_first_does_not_empty_the_second():
    tr = FakeTransport()
    asr = make(tr, finalize_timeout_s=1.0, grace_s=0.05); await asr.connect()
    finals, _, reader = collect(asr)
    await say(asr); await asr.activity_end()
    await say(asr); await asr.activity_end()
    tr.push(("final_part", "FIRST.")); await asyncio.sleep(0.2)          # final sent after the grace period
    tr.push(("done",)); await asyncio.sleep(0.1)                         # its "done" trails behind
    reply(tr, "SECOND."); await asyncio.sleep(0.3)
    assert finals == ["FIRST.", "SECOND."]
    reader.cancel(); await asr.close()


async def test_old_partials_are_not_shown_once_the_next_utterance_began():
    tr = FakeTransport()
    asr = make(tr, finalize_timeout_s=1.0); await asr.connect()
    _, events, reader = collect(asr)
    await say(asr); await asr.activity_end()
    await say(asr)
    tr.push(("interim", "delete last word")); await asyncio.sleep(0.05)
    assert [e for e in events if e.kind == "partial"] == []     # would shorten the new utterance's silence
    reader.cancel(); await asr.close()


async def test_held_utterance_cost_goes_to_its_own_owner(tmp_path):
    from rambler.usage import current_utterance

    class Owner:
        def __init__(self): self.rows, self.run = [], self
        id = "run"
        def add(self, row): pass                        # the tracker already appends to rows

    tracker = UsageTracker(tmp_path / "u.jsonl")
    tr = FakeTransport()
    asr = GeminiLiveASR(Factory(tr), model="m", tracker=tracker, finalize_timeout_s=1.0)
    await asr.connect()
    _, _, reader = collect(asr)
    first, second = Owner(), Owner()

    async def end_for(owner):
        token = current_utterance.set(owner)
        try:
            await asr.activity_end()
        finally:
            current_utterance.reset(token)

    await say(asr); await end_for(first)
    await say(asr); await end_for(second)
    reply(tr, "FIRST."); await asyncio.sleep(0.3)
    reply(tr, "SECOND."); await asyncio.sleep(0.3)
    assert (len(first.rows), len(second.rows)) == (1, 1)
    reader.cancel(); await asr.close()


# ---- slow links: a transcript that comes late, or not at all ------------------------------------
async def finals_after_one_utterance(*transports, wait, answer=None, **kw):
    asr = GeminiLiveASR(Factory(*transports), backoff_s=0.01, **kw)
    await asr.connect()
    _, events, reader = collect(asr)
    await say(asr); await asr.activity_end()
    if answer:
        await answer()
    await asyncio.sleep(wait)
    return asr, [e for e in events if e.kind == "final"], events, reader


async def test_late_transcript_within_room_limit_is_kept():
    tr = FakeTransport()

    async def answer():
        await asyncio.sleep(0.3); reply(tr, "Late but here.")
    asr, finals, _, reader = await finals_after_one_utterance(tr, wait=0.1, answer=answer, finalize_timeout_s=1.0,
                                                              retry_final=True)
    assert [(f.text, f.complete) for f in finals] == [("Late but here.", True)]
    reader.cancel(); await asr.close()


async def test_timeout_retries_once_on_a_new_connection():
    first, second = FakeTransport(), FakeTransport(on_end=[("final_part", "Recovered."), ("done",)])
    asr, finals, _, reader = await finals_after_one_utterance(first, second, wait=0.4, finalize_timeout_s=0.1,
                                                              retry_final=True)
    assert [(f.text, f.complete) for f in finals] == [("Recovered.", True)]
    assert first.closed and sum(second.sent) == 4 * len(FRAME)
    reader.cancel(); await asr.close()


async def test_second_timeout_is_reported_incomplete():
    asr, finals, events, reader = await finals_after_one_utterance(
        FakeTransport(), FakeTransport(), FakeTransport(), wait=0.5, finalize_timeout_s=0.1, retry_final=True)
    assert [(f.text, f.complete) for f in finals] == [("", False)]
    assert not any(e.text == "error" for e in events)
    reader.cancel(); await asr.close()


async def test_retry_that_cannot_connect_is_reported_incomplete():
    asr, finals, _, reader = await finals_after_one_utterance(FakeTransport(), wait=0.4, finalize_timeout_s=0.1,
                                                              retry_final=True)
    assert [(f.text, f.complete) for f in finals] == [("", False)]
    reader.cancel(); await asr.close()


async def test_late_answer_from_old_connection_is_not_given_to_next_utterance():
    old = [FakeTransport(), FakeTransport()]
    new = FakeTransport(on_end=[("final_part", "Second."), ("done",)])
    asr, finals, events, reader = await finals_after_one_utterance(*old, new, wait=0.5, finalize_timeout_s=0.1,
                                                                   retry_final=True)
    for tr in old:
        reply(tr, "First, far too late.")
    await say(asr); await asr.activity_end(); await asyncio.sleep(0.2)
    assert [e.text for e in events if e.kind == "final"] == ["", "Second."]
    reader.cancel(); await asr.close()


async def test_silent_done_is_complete():
    tr = FakeTransport(on_end=[("done",)])
    asr, finals, _, reader = await finals_after_one_utterance(tr, wait=0.1, finalize_timeout_s=0.5, retry_final=True)
    assert [(f.text, f.complete) for f in finals] == [("", True)]
    reader.cancel(); await asr.close()


async def test_failed_renewal_keeps_the_utterance():
    first = FakeTransport(on_end=[("final_part", "Still here."), ("done",)])
    asr = GeminiLiveASR(Factory(first), backoff_s=0.01, finalize_timeout_s=0.2, session_max_s=0)
    await asr.connect()
    finals, _, reader = collect(asr)
    await say(asr); await asr.activity_end(); await asyncio.sleep(0.05)        # renewal fails: no transport left
    assert finals == ["Still here."]
    reader.cancel(); await asr.close()


class Confirming(FakeTransport):
    """Like Google: says when all audio has arrived, and never answers noise."""
    def __init__(self, on_end=(), after=0.0):
        super().__init__(on_end)
        self.after = after

    async def delivered(self): await asyncio.sleep(self.after)


async def test_noise_does_not_hold_up_the_next_utterance():
    tr = Confirming()
    began = asyncio.get_running_loop().time()
    asr, finals, events, reader = await finals_after_one_utterance(tr, wait=0.3, finalize_timeout_s=20, quiet_s=0.1,
                                                              retry_final=True)
    assert [(f.text, f.complete) for f in finals] == [("", True)] and not tr.closed        # not asked again
    tr.on_end = [("final_part", "Next."), ("done",)]
    await say(asr); await asr.activity_end(); await asyncio.sleep(0.1)
    assert events[-1].text == "Next." and asyncio.get_running_loop().time() - began < 1
    reader.cancel(); await asr.close()


async def test_slow_upload_is_not_taken_for_noise():
    tr = Confirming(after=0.4)

    async def answer():
        await asyncio.sleep(0.45); reply(tr, "Slow but here.")
    asr, finals, _, reader = await finals_after_one_utterance(tr, wait=0.2, answer=answer, finalize_timeout_s=20,
                                                              quiet_s=0.15, retry_final=True)
    assert [(f.text, f.complete) for f in finals] == [("Slow but here.", True)]
    reader.cancel(); await asr.close()


async def test_words_heard_live_are_worth_the_long_wait():
    tr = Confirming()
    tr.push(("interim", "Hello the"))

    async def answer():
        await asyncio.sleep(0.4); reply(tr, "Hello there.")
    asr, finals, _, reader = await finals_after_one_utterance(tr, wait=0.2, answer=answer, finalize_timeout_s=20,
                                                              quiet_s=0.1, retry_final=True)
    assert [(f.text, f.complete) for f in finals] == [("Hello there.", True)]
    reader.cancel(); await asr.close()


async def test_live_words_are_used_when_the_final_text_never_comes():
    first, second = Confirming(), Confirming(on_end=[("final_part", "Next."), ("done",)])
    first.push(("interim", "another pair of headphones"))
    asr, finals, events, reader = await finals_after_one_utterance(first, second, wait=0.4, finalize_timeout_s=20,
                                                                   quiet_s=0.1, words_s=0.2, retry_final=True)
    assert [(f.text, f.complete) for f in finals] == [("another pair of headphones", True)]
    reply(first, "Another pair of headphones.")                 # far too late: must not reach the next utterance
    await say(asr); await asr.activity_end(); await asyncio.sleep(0.1)
    assert [e.text for e in events if e.kind == "final"] == ["another pair of headphones", "Next."]
    reader.cancel(); await asr.close()
