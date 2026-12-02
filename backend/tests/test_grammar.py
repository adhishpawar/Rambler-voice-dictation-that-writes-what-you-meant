import pytest

from rambler.grammar import match_command
from rambler.ops import (DeleteLastLine, DeleteLastSentence, DeleteLastWord, InsertFormat,
                         RemoveLastUtterance, Replace, Undo)


@pytest.mark.parametrize("text,expected", [
    ("Um, delete the last word.", [DeleteLastWord()]),
    ("please remove last word", [DeleteLastWord()]),
    ("delete lost word", [DeleteLastWord()]),
    ("delete the previous line", [DeleteLastLine()]),
    ("erase last sentence", [DeleteLastSentence()]),
    ("scratch that", [RemoveLastUtterance()]),
    ("undo", [Undo()]), ("undo that.", [Undo()]),
    ("new line", [InsertFormat(text="\n")]),
    ("New paragraph.", [InsertFormat(text="\n\n")]),
])
def test_commands(text, expected):
    assert match_command(text) == expected


def test_replace():
    assert match_command("change Saturday to Sunday") == [Replace(anchor="saturday", replacement="sunday")]
    assert match_command("replace blue with green") == [Replace(anchor="blue", replacement="green")]


@pytest.mark.parametrize("text", [
    "delete last word and change monday to tuesday",
    "change alpha to gamma and delete last word",
    "change red to pink and change blue to black",
    "replace cold with warm then undo",
    "tell priya to change the date to friday",
    "the last word was great",
    "i need to undo my mistake",
    "delete",
])
def test_non_commands(text):
    assert match_command(text) is None
