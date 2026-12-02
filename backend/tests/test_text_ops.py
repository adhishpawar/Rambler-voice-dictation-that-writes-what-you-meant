from rambler.text_ops import (delete_last_line, delete_last_sentence,
                              delete_last_word, join_segments)


def test_join_spacing():
    assert join_segments(["Hi Rahul,", "\n", "see you."]) == "Hi Rahul,\nsee you."
    assert join_segments(["Hi", ", there"]) == "Hi, there"
    assert join_segments(["One.", "Two."]) == "One. Two."
    assert join_segments(["Para.", "\n\n", "Next."]) == "Para.\n\nNext."


def test_delete_last_word():
    assert delete_last_word("Be there by 7.") == "Be there by"
    assert delete_last_word("Hi Rahul,\n") == "Hi\n"
    assert delete_last_word("Hello") == ""
    assert delete_last_word("") == ""


def test_delete_last_sentence():
    assert delete_last_sentence("Hi. See you soon.") == "Hi."
    assert delete_last_sentence("Hi! Are you there?") == "Hi!"
    assert delete_last_sentence("Only one") == ""


def test_delete_last_line():
    assert delete_last_line("Hi Rahul,\nSee you.") == "Hi Rahul,\n"
    assert delete_last_line("Hi Rahul,\n") == ""
    assert delete_last_line("Hi. See you.") == "Hi."
