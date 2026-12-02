import re

from .normalize import normalize_command_text
from .ops import (DeleteLastLine, DeleteLastSentence, DeleteLastWord, InsertFormat, Op,
                  RemoveLastUtterance, Replace, Undo)

KNOWN_MISHEARINGS: dict[str, str] = {
    "delete lost word": "delete last word",
    "the leet last word": "delete last word",
}

_P = r"(?:please )?"
_DEL = r"(?:delete|remove|erase)"

_TABLE: list[tuple[re.Pattern, object]] = [
    (re.compile(rf"{_P}{_DEL} (?:the )?last word"), lambda m: [DeleteLastWord()]),
    (re.compile(rf"{_P}{_DEL} (?:the )?(?:last|previous) line"), lambda m: [DeleteLastLine()]),
    (re.compile(rf"{_P}{_DEL} (?:the )?(?:last|previous) sentence"), lambda m: [DeleteLastSentence()]),
    (re.compile(r"scratch that"), lambda m: [RemoveLastUtterance()]),
    (re.compile(r"undo(?: that)?"), lambda m: [Undo()]),
    (re.compile(rf"{_P}(?:change|replace) (.+?) (?:to|with) (.+)"),
     lambda m: [Replace(anchor=m.group(1), replacement=m.group(2))]),
    (re.compile(r"new line"), lambda m: [InsertFormat(text="\n")]),
    (re.compile(r"new paragraph"), lambda m: [InsertFormat(text="\n\n")]),
]


# "change X to Y and delete last word": a second command inside the match means a chain -> LLM tier
_CHAIN = re.compile(r"\b(?:and|then)\b (?:please )?(?:delete|remove|erase|change|replace|undo|scratch|new (?:line|paragraph))\b")


def match_command(text: str) -> list[Op] | None:
    """Whole-utterance, anchored match. None means: not a canonical command."""
    s = normalize_command_text(text)
    s = KNOWN_MISHEARINGS.get(s, s)
    for pattern, build in _TABLE:
        m = pattern.fullmatch(s)
        if m:
            ops = build(m)  # type: ignore[operator]
            if isinstance(ops[0], Replace) and _CHAIN.search(s):
                return None
            return ops
    return None
