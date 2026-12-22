import re

FILLERS: frozenset[str] = frozenset({"um", "uh", "er", "erm", "hmm", "ah"})

_FILLER_RE = re.compile(r"\b(?:" + "|".join(sorted(FILLERS)) + r")\b[,.]?", re.I)

_ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate(
    "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}
_COMPOUND = re.compile(r"\b(" + "|".join(_TENS) + r")[ -](one|two|three|four|five|six|seven|eight|nine)\b", re.I)
_SINGLE = re.compile(r"\b(" + "|".join([*_ONES, *_TENS, "hundred"]) + r")\b", re.I)


def normalize_command_text(s: str) -> str:
    s = _FILLER_RE.sub(" ", s.lower())
    s = re.sub(r"\s+", " ", s).strip()
    return s.strip(" .,!?")


def strip_fillers(s: str) -> str:
    """Remove filler words, keeping case and other punctuation. "ER" in capitals is a place, not a filler."""
    s = _FILLER_RE.sub(lambda m: m.group(0) if m.group(0).isupper() else " ", s)
    s = re.sub(r"\s+([,.!?])", r"\1", s)
    return re.sub(r"[ \t]+", " ", s).strip()


def normalize_numbers(s: str) -> str:
    s = _COMPOUND.sub(lambda m: str(_TENS[m.group(1).lower()] + _ONES[m.group(2).lower()]), s)

    def single(m: re.Match) -> str:
        w = m.group(1).lower()
        return "100" if w == "hundred" else str(_ONES.get(w, _TENS.get(w)))

    return _SINGLE.sub(single, s)


def match_case(template: str, word: str) -> str:
    if len(template) > 1 and template.isupper():
        return word.upper()
    if template[:1].isupper():
        return word[:1].upper() + word[1:]
    return word.lower()
