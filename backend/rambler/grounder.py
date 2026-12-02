import re

import jellyfish
from rapidfuzz import fuzz

from .config import get_settings
from .normalize import normalize_numbers

_TOKEN = re.compile(r"[A-Za-z0-9']+")
_TIE_WINDOW = 3


def _norm(words: list[str]) -> str:
    return normalize_numbers(" ".join(words).lower())


def _phonetic(words: list[str]) -> list[str]:
    return [jellyfish.metaphone(w) for w in words]


def _score(anchor_words: list[str], window_words: list[str]) -> float:
    a, w = _norm(anchor_words), _norm(window_words)
    if a == w:
        return 100
    best = fuzz.ratio(a, w)
    pa, pw = _phonetic(anchor_words), _phonetic(window_words)
    if pa == pw and all(pa):
        best = max(best, 90)
    return best


def find_anchor(text: str, anchor: str) -> tuple[int, int] | None:
    """Character span of the best (then last) word-aligned match of `anchor` in `text`."""
    threshold = get_settings().fuzzy_threshold
    aw = _TOKEN.findall(anchor)
    toks = [(m.group(), m.start(), m.end()) for m in _TOKEN.finditer(text)]
    n = len(aw)
    if n == 0 or len(toks) < n:
        return None
    scored = []
    for i in range(len(toks) - n + 1):
        win = toks[i:i + n]
        sc = _score(aw, [t[0] for t in win])
        if sc >= threshold:
            scored.append((sc, win[0][1], win[-1][2]))
    if not scored:
        return None
    best = max(s[0] for s in scored)
    near = [s for s in scored if s[0] >= best - _TIE_WINDOW]
    _, start, end = max(near, key=lambda s: s[1])
    return start, end


def is_noop(anchor: str, replacement: str) -> bool:
    def clean(s: str) -> str:
        return normalize_numbers(" ".join(_TOKEN.findall(s.lower())))
    return clean(anchor) == clean(replacement)
