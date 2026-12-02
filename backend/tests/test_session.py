import asyncio

from rambler.fastpath import sentence_case
from rambler.normalize import strip_fillers
from rambler.ops import InsertContent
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
