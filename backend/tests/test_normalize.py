from rambler.normalize import match_case, normalize_command_text, normalize_numbers


def test_normalize_command_text():
    assert normalize_command_text("Um, Delete the LAST word.") == "delete the last word"


def test_normalize_numbers():
    assert normalize_numbers("meet at five pm") == "meet at 5 pm"
    assert normalize_numbers("twenty one") == "21"


def test_match_case():
    assert match_case("Saturday", "sunday") == "Sunday"
    assert match_case("NASA", "esa") == "ESA"
    assert match_case("blue", "Green") == "green"
