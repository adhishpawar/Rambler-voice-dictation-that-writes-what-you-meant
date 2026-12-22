import asyncio

from rambler.fastpath import sentence_case
from rambler.normalize import strip_fillers
from rambler.ops import DeleteLastWord, InsertContent, RemoveLastUtterance
from rambler.processor import ProcessResult
from rambler.session import Session


class FakeProcessor:
    def __init__(self, delays=None, clean=None, command_result=None):
        self.delays, self.clean, self.command_result = delays or {}, clean or {}, command_result

    async def process(self, buffer, utterance, mode, force_content=False):
        await asyncio.sleep(self.delays.get(utterance, 0))
        if mode == "command" and self.command_result:
            return self.command_result
        text = self.clean.get(utterance) or sentence_case(strip_fillers(utterance))
        return ProcessResult([InsertContent(text=text)])


def make_session(**kw):
    sent = []

    async def send(m):
        sent.append(m)

    return Session(FakeProcessor(**kw), send), sent


def last_doc(sent):
    return [m for m in sent if m["type"] == "doc"][-1]["text"]


async def test_order_preserved_with_slow_first_cleanup():
    s, sent = make_session(delays={"one um": 0.3})
    for u in ["one um", "two", "three"]:
        await s.on_final(u)
    await s.drain()
    assert last_doc(sent) == "One. Two. Three."


async def test_command_waits_for_pending_cleanup():
    s, sent = make_session(delays={"be there by seven um": 0.2},
                           clean={"be there by seven um": "Be there by seven."})
    await s.on_final("be there by seven um")
    await s.on_final("change seven to eight")
    await s.drain()
    assert last_doc(sent) == "Be there by eight."


async def test_later_content_not_hit_by_earlier_command():
    s, sent = make_session(delays={"first um": 0.2})
    await s.on_final("first um")
    await s.on_final("delete last word")
    await s.on_final("second")
    await s.drain()
    assert last_doc(sent) == "Second."          # "First." lost its last word, "Second." untouched


async def test_ungrounded_replace_becomes_content():
    s, sent = make_session()
    await s.on_final("hello"); await s.drain()
    await s.on_final("change the date to friday"); await s.drain()
    assert "Change the date to friday" in last_doc(sent)


async def test_reported_instruction_is_content():
    s, sent = make_session()
    await s.on_final("tell priya to change the date to friday"); await s.drain()
    assert last_doc(sent).startswith("Tell priya")


async def test_empty_doc_command_notice():
    s, sent = make_session()
    await s.on_final("delete last word"); await s.drain()
    assert {"type": "notice", "text": "nothing to edit"} in sent


async def test_undo_empty_notice():
    s, sent = make_session()
    await s.undo(); await s.drain()
    assert {"type": "notice", "text": "nothing to undo"} in sent


async def test_fillers_only_ignored():
    s, sent = make_session()
    await s.on_final("um uh"); await s.drain()
    assert not [m for m in sent if m["type"] == "doc"]


async def test_homophone_noop_notice():
    s, sent = make_session()
    await s.on_final("their house"); await s.drain()
    await s.on_final("change their to their"); await s.drain()
    assert {"type": "notice", "text": "couldn't tell what to change"} in sent
    assert last_doc(sent) == "Their house."


async def test_command_mode_unknown_notice():
    res = ProcessResult(ops=[], used_llm=True, fallback=False, notice="didn't understand that command")
    s, sent = make_session(command_result=res)
    s.set_command_mode(True)
    await s.on_final("hello there"); await s.drain()
    assert {"type": "notice", "text": "didn't understand that command"} in sent
    assert not [m for m in sent if m["type"] == "doc" and m["text"]]


async def test_scratch_that_removes_last_utterance_and_undo_restores():
    s, sent = make_session()
    await s.on_final("one"); await s.on_final("two"); await s.on_final("scratch that"); await s.drain()
    assert last_doc(sent) == "One."
    await s.undo(); await s.drain()
    assert last_doc(sent) == "One. Two."


async def test_replace_sends_highlight():
    s, sent = make_session()
    await s.on_final("meet saturday"); await s.on_final("change saturday to sunday"); await s.drain()
    d = [m for m in sent if m["type"] == "doc"][-1]
    assert d["text"] == "Meet sunday." and d["highlight"] == {"start": 5, "end": 11}
    assert d["undo_label"].startswith("Changed")


# ---- activity reporting (per-run usage) -------------------------------------------------------
def run_for(tmp_path):
    from rambler.runs import Run
    from rambler.usage import UsageTracker
    return Run(UsageTracker(tmp_path / "u.jsonl"))


def activities(sent):
    return [m for m in sent if m["type"] == "activity"]


async def say(s, run, text):
    await s.on_final(text, run.new_utterance())
    await s.drain()


async def test_grammar_command_reports_activity(tmp_path):
    s, sent = make_session(); run = run_for(tmp_path)
    await say(s, run, "hello there")
    await say(s, run, "delete last word")
    a = activities(sent)[-1]
    assert (a["kind"], a["path"], a["commands"]) == ("command", "grammar", ["delete_last_word"])
    assert a["action"].startswith("Deleted") and a["said"] == "delete last word"
    assert [m for m in sent if m["type"] == "usage"][-1]["counts"]["commands"] == 1


async def test_undo_command_names_what_was_undone(tmp_path):
    s, sent = make_session(); run = run_for(tmp_path)
    await say(s, run, "hello"); await say(s, run, "undo")
    assert activities(sent)[-1]["action"] == "Undid: Inserted text"


async def test_filler_only_is_reported_ignored(tmp_path):
    s, sent = make_session(); run = run_for(tmp_path)
    await say(s, run, "um uh")
    run.request_stop()
    assert activities(sent)[-1]["path"] == "ignored" and run.state == "stopped"


async def test_empty_document_command_reports_the_notice(tmp_path):
    s, sent = make_session(); run = run_for(tmp_path)
    await say(s, run, "delete last word")
    assert activities(sent)[-1]["action"] == "nothing to edit"


async def test_ungrounded_change_is_reported_as_content(tmp_path):
    s, sent = make_session(); run = run_for(tmp_path)
    await say(s, run, "hello"); await say(s, run, "change the date to friday")
    a = activities(sent)[-1]
    assert a["kind"] == "content" and a["commands"] == [] and "written as text" in a["action"]


async def test_content_paths_are_labelled(tmp_path):
    from rambler.ops import DeleteLastWord
    results = {"fast one": ProcessResult([InsertContent(text="Fast one.")]),
               "llm one": ProcessResult([InsertContent(text="Llm one.")], used_llm=True),
               "bad one": ProcessResult([InsertContent(text="Bad one.")], used_llm=True, fallback=True),
               "mixed": ProcessResult([DeleteLastWord()], used_llm=True)}

    class P:
        async def process(self, buffer, utterance, mode, force_content=False):
            return results[utterance]

    sent = []

    async def send(m):
        sent.append(m)

    s = Session(P(), send); run = run_for(tmp_path)
    for u in results:
        await say(s, run, u)
    got = [(a["kind"], a["path"]) for a in activities(sent)]
    assert got == [("content", "fast"), ("content", "llm"), ("content", "fallback"), ("command", "llm")]
    assert activities(sent)[-1]["commands"] == ["delete_last_word"]


async def test_llm_cost_is_attributed_to_the_utterance(tmp_path):
    run = run_for(tmp_path)

    class P:
        async def process(self, buffer, utterance, mode, force_content=False):
            run.tracker.record("gemini-3.5-flash-lite", 400, 30)
            return ProcessResult([InsertContent(text="Hi.")], used_llm=True)

    sent = []

    async def send(m):
        sent.append(m)

    s = Session(P(), send)
    await say(s, run, "um hi")
    assert activities(sent)[-1]["tokens_in"] == 400 and run.snapshot()["total"]["tokens_out"] == 30


async def test_no_activity_without_a_run():
    s, sent = make_session()
    await s.on_final("hello"); await s.drain()
    assert not activities(sent)


# ---- issue #2: a slow LLM edit must only touch text spoken before it ----------------------------
class LateEdit:
    """"oh ..." is an edit only the LLM understands, and it is slow; everything else is content."""
    def __init__(self, ops): self.ops = ops

    async def process(self, buffer, utterance, mode, force_content=False):
        if utterance.startswith("oh"):
            await asyncio.sleep(0.2)
            return ProcessResult(self.ops, used_llm=True)
        return ProcessResult([InsertContent(text=sentence_case(utterance))])


async def run_late_edit(ops):
    sent = []

    async def send(m):
        sent.append(m)

    s = Session(LateEdit(ops), send)
    await s.on_final("keep this safe"); await s.drain()
    await s.on_final("oh and drop that final word")
    await s.on_final("next sentence here")                      # arrives while the edit is still thinking
    await s.drain()
    return s, sent


async def test_late_edit_leaves_later_sentences_alone():
    s, sent = await run_late_edit([DeleteLastWord()])
    assert last_doc(sent) == "Keep this Next sentence here."
    await s.close()


async def test_late_edit_with_new_text_keeps_spoken_order():
    s, sent = await run_late_edit([DeleteLastWord(), InsertContent(text="Instead.")])
    assert last_doc(sent) == "Keep this Instead. Next sentence here."
    await s.close()


async def test_late_remove_last_utterance_takes_the_earlier_one():
    s, sent = await run_late_edit([RemoveLastUtterance()])
    assert last_doc(sent) == "Next sentence here."
    await s.close()


async def test_undo_after_a_late_edit_removes_the_newest_sentence_first():
    s, sent = await run_late_edit([DeleteLastWord()])
    await s.undo(); await s.drain()
    assert last_doc(sent) == "Keep this"
    await s.undo(); await s.drain()
    assert last_doc(sent) == "Keep this safe."
    await s.close()


async def test_two_quick_undos_do_not_stop_the_worker():
    s, sent = make_session(delays={"three um": 0.2})
    await s.on_final("one"); await s.on_final("two"); await s.drain()
    await s.on_final("three um")                                 # keeps the worker busy
    await s.undo(); await s.undo()
    await asyncio.wait_for(s.drain(), 2)
    assert last_doc(sent) == "One."
    await s.close()
