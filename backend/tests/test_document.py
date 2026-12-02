from rambler.document import Document
from rambler.ops import (DeleteLastWord, InsertContent, InsertFormat, OpList,
                         RemoveLastUtterance, Replace)


def doc_with(*texts):
    d = Document()
    for t in texts:
        sid = d.add_pending(t)
        d.settle(sid, t, [], "clean")
    return d


def test_pending_shows_raw_then_clean():
    d = Document(); sid = d.add_pending("running late um")
    assert d.displayed_text() == "running late um"
    d.settle(sid, "Running late.", [], "clean")
    assert d.displayed_text() == "Running late."


def test_delete_last_word_and_undo():
    d = doc_with("Be there by 7.")
    r = d.apply(DeleteLastWord())
    assert r.applied and d.displayed_text() == "Be there by"
    assert d.undo().applied and d.displayed_text() == "Be there by 7."


def test_replace_with_span_preserves_case():
    d = doc_with("Meet on Saturday.")
    d.apply(Replace(anchor="saturday", replacement="sunday"), span=(8, 16))
    assert d.displayed_text() == "Meet on Sunday."


def test_replace_across_segments_merges():
    d = doc_with("Meet at the blue", "cafe today.")
    d.apply(Replace(anchor="blue cafe", replacement="green bistro"), span=(12, 21))
    assert d.displayed_text() == "Meet at the green bistro today."


def test_empty_document_edits_give_notice():
    d = Document()
    r = d.apply(DeleteLastWord())
    assert not r.applied and r.notice == "nothing to edit"


def test_undo_empty_stack():
    assert Document().undo().notice == "nothing to undo"


def test_insert_format():
    d = doc_with("Hi Rahul,"); d.apply(InsertFormat(text="\n"))
    assert d.displayed_text() == "Hi Rahul,\n"


def test_delete_word_keeps_line_break_segment():
    d = doc_with("Hi Rahul,"); d.apply(InsertFormat(text="\n"))
    d.apply(DeleteLastWord())
    assert d.displayed_text() == "Hi\n"


def test_remove_last_utterance():
    d = doc_with("One.", "Two.")
    assert d.apply(RemoveLastUtterance()).applied
    assert d.displayed_text() == "One."
    d.undo()
    assert d.displayed_text() == "One. Two."


def test_undo_keeps_settled_text_of_earlier_segments():
    d = Document()
    a = d.add_pending("a um"); b = d.add_pending("b um")
    d.settle(a, "A.", [], "clean"); d.settle(b, "B.", [], "clean")
    d.undo()                       # undoes insertion of b
    assert d.displayed_text() == "A."


def test_settle_after_removal_is_ignored():
    d = Document(); a = d.add_pending("x"); d.undo()
    d.settle(a, "X.", [], "clean")
    assert d.displayed_text() == ""


def test_insert_content_op():
    d = Document(); d.apply(InsertContent(text="Hi."))
    assert d.displayed_text() == "Hi."


def test_oplist_parses_json():
    ops = OpList.validate_python([{"op": "delete_last_word"},
                                  {"op": "replace", "anchor": "a", "replacement": "b"}])
    assert isinstance(ops[0], DeleteLastWord) and isinstance(ops[1], Replace)
