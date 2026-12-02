from dataclasses import dataclass

_SYMBOLS = [("new paragraph", "\n\n"), ("new line", "\n"), ("comma", ",")]


@dataclass
class PunctResult:
    text: str
    locked: list[tuple[int, int]]


def _norm(word: str) -> str:
    return word.lower().strip(".,!?;:")


def punctuation_pass(text: str) -> PunctResult:
    words = text.split()
    items: list[tuple[str, bool]] = []          # (text, is_symbol)
    i = 0
    while i < len(words):
        for phrase, sym in _SYMBOLS:
            n = len(phrase.split())
            if " ".join(_norm(w) for w in words[i:i + n]) == phrase:
                items.append((sym, True)); i += n
                break
        else:
            items.append((words[i], False)); i += 1

    out, locked, prev_sym_newline = "", [], False
    for t, is_sym in items:
        if is_sym:
            start = len(out)
            out += t
            locked.append((start, len(out)))
            prev_sym_newline = t.startswith("\n")
        else:
            if out and not prev_sym_newline:
                out += " "
            out += t
            prev_sym_newline = False
    return PunctResult(out, locked)
