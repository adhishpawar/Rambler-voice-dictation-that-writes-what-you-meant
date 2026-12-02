import pytest

from rambler.fastpath import is_fast_path, sentence_case


@pytest.mark.parametrize("text,fast", [
    ("Running late, be there by 7.", True),
    ("running late um be there", False),
    ("saturday no wait sunday", False),
    ("my notice period ends friday", False),
    ("please delete the file", False),
])
def test_fast_path(text, fast):
    assert is_fast_path(text) is fast


def test_sentence_case():
    assert sentence_case("running late. be there") == "Running late. Be there."
    assert sentence_case("hi rahul,\n") == "Hi rahul,\n"
