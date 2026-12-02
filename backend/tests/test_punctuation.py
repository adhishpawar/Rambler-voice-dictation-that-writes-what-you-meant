from rambler.punctuation import punctuation_pass


def test_inline_conversion():
    r = punctuation_pass("hi rahul comma new line can we meet")
    assert r.text == "hi rahul,\ncan we meet"
    assert [r.text[s:e] for s, e in r.locked] == [",", "\n"]


def test_paragraph_and_spacing():
    assert punctuation_pass("done new paragraph next").text == "done\n\nnext"


def test_ambiguous_left_for_llm():
    assert punctuation_pass("colon cancer screening").text == "colon cancer screening"
    assert punctuation_pass("my notice period ends").text == "my notice period ends"


def test_comma_alone():
    assert punctuation_pass("comma").text == ","
