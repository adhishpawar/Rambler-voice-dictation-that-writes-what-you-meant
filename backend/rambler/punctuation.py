import re
from dataclasses import dataclass

_SYMBOLS = [("new paragraph", "\n\n"), ("new line", "\n"), ("comma", ",")]
_TOKEN = re.compile(r"\n+|[^\s]+")      # line breaks are tokens of their own; other whitespace separates words


@dataclass
class PunctResult:
    text: str
    locked: list[tuple[int, int]]


def _norm(word: str) -> str:
    return word.lower().strip(".,!?;:")


def punctuation_pass(text: str) -> PunctResult:
    """Spoken 'comma' / 'new line' / 'new paragraph' become symbols. Line breaks the ASR already produced
    are kept (and locked) too. 'colon', 'full stop', 'period' are ambiguous and left to the LLM."""
    words = _TOKEN.findall(text)
    items: list[tuple[str, bool]] = []          # (text, is_symbol)
    i = 0
    while i < len(words):
        if words[i].startswith("\n"):
            items.append((words[i], True)); i += 1
            continue
        for phrase, sym in _SYMBOLS:
            n = len(phrase.split())
            chunk = words[i:i + n]
            if len(chunk) == n and not any(w.startswith("\n") for w in chunk) \
                    and " ".join(_norm(w) for w in chunk) == phrase:
                items.append((sym, True)); i += n
                break
        else:
            items.append((words[i], False)); i += 1

    out, locked, prev_newline = "", [], False
    for t, is_sym in items:
        if is_sym:
            start = len(out)
            out += t
            locked.append((start, len(out)))
            prev_newline = t.startswith("\n")
        else:
            if out and not prev_newline:
                out += " "
            out += t
            prev_newline = False
    return PunctResult(out, locked)
