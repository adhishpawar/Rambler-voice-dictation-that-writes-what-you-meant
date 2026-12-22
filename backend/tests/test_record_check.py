import json

import pytest

from fakes import FakeClient
from rambler.llm import LLMRouter
from rambler.processor import ContentProcessor
from rambler.record_check import clean_for_record, same_words


@pytest.mark.parametrize("src,out,ok", [
    ("um we ship friday", "We ship Friday.", True),
    ("the the test failed", "The test failed.", True),
    ("there is no fracture", "There is a fracture.", False),
    ("do not ship", "Do ship.", False),
    ("left side", "Right side.", False),
    ("ship friday no monday", "Ship Monday.", False),
    ("send two files", "Send 2 files.", True),
    ("we ship friday", "We ship Friday, probably.", False),
    ("call one one two", "Call 1 2.", False),            # a repeated digit is a digit, not a stumble
    ("follow up later", "Follow-up later.", True),
    ("um", "", True),
])
def test_same_words(src, out, ok):
    assert same_words(src, out) is ok


def processor(text=None, **kw):
    ops = json.dumps({"ops": [{"op": "insert_content", "text": text}]}) if text is not None else "not json"
    return ContentProcessor(LLMRouter(FakeClient(ops, **kw)))


async def test_rejected_cleanup_returns_sentence_cased_raw():
    assert await clean_for_record(processor("There is a fracture."), "um there is no fracture") == (
        "There is no fracture.", False)


async def test_accepted_cleanup_is_used():
    assert await clean_for_record(processor("Well, we ship Friday."), "um well we ship friday") == (
        "Well, we ship Friday.", True)


async def test_command_like_speech_is_plain_text():
    client = FakeClient('{"ops":[{"op":"delete_last_word"}]}')
    text, _ = await clean_for_record(ContentProcessor(LLMRouter(client)), "delete last word")
    assert text == "Delete last word."


async def test_spoken_punctuation_names_stay_words():
    text, _ = await clean_for_record(processor("Add a, here."), "add a comma here")
    assert text == "Add a comma here."


async def test_cleanup_error_returns_raw():
    assert await clean_for_record(processor(), "um we ship friday") == ("We ship friday.", False)


async def test_unexpected_failure_returns_raw():
    class Broken:
        async def process(self, *a, **kw): raise RuntimeError("boom")
    assert await clean_for_record(Broken(), "um we ship friday") == ("We ship friday.", False)


async def test_fillers_only_is_empty():
    assert (await clean_for_record(processor("x"), "um uh"))[0] == ""
