from rambler.grounder import find_anchor, is_noop

T = "Meet at the blue cafe, then the blue plate."


def test_exact_last_occurrence():
    s, e = find_anchor(T, "blue"); assert T[s:e] == "blue" and s == T.rfind("blue")


def test_case_insensitive():
    assert find_anchor("Meet Saturday.", "saturday") == (5, 13)


def test_multiword():
    s, e = find_anchor(T, "blue cafe"); assert T[s:e] == "blue cafe"


def test_number_forms():
    t = "Meet at five pm."; s, e = find_anchor(t, "5"); assert t[s:e] == "five"


def test_fuzzy_name():
    t = "Thanks Shreya!"; s, e = find_anchor(t, "Shriya"); assert t[s:e] == "Shreya"


def test_phonetic():
    t = "the blue cafe"; s, e = find_anchor(t, "blew"); assert t[s:e] == "blue"


def test_no_substring_inside_word():
    assert find_anchor("A category list.", "cat") is None


def test_not_found():
    assert find_anchor("Meet at 5.", "the date") is None


def test_noop():
    assert is_noop("there", "There") and not is_noop("blue", "green")
