import re

from .normalize import FILLERS

REPAIR_MARKERS = ("no wait", "i mean", "actually", "sorry", "scratch", "rather")
CUE_WORDS = {"delete", "change", "replace", "remove", "undo"}
AMBIGUOUS = ("colon", "period", "full stop")


def is_fast_path(text: str) -> bool:
    low = text.lower()
    tokens = set(re.findall(r"[a-z']+", low))
    if not tokens:
        return False
    if tokens & FILLERS or tokens & CUE_WORDS:
        return False
    if any(m in low for m in REPAIR_MARKERS):
        return False
    padded = " " + " ".join(re.findall(r"[a-z']+", low)) + " "
    return not any(f" {a} " in padded for a in AMBIGUOUS)


def sentence_case(text: str) -> str:
    if not text:
        return text
    out = re.sub(r"(^|[.?!]\s+|\n)([a-z])", lambda m: m.group(1) + m.group(2).upper(), text)
    out = re.sub(r"\bi\b", "I", out)
    if out[-1] not in ".?!,:;\n":
        out += "."
    return out
