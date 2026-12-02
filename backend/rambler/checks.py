import re

from .config import get_settings
from .normalize import normalize_numbers

_WORD = re.compile(r"[A-Za-z0-9']+")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_CONTRACTIONS = {"gonna": ["going", "to"], "wanna": ["want", "to"], "gotta": ["got", "to"],
                 "kinda": ["kind", "of"], "sorta": ["sort", "of"]}


def _tokens(s: str) -> list[str]:
    return _WORD.findall(normalize_numbers(s.lower()))


def _source_vocab(source: str) -> set[str]:
    vocab = set(_tokens(source))
    for k, extra in _CONTRACTIONS.items():
        if k in vocab:
            vocab.update(extra)
    return vocab


def _midsentence_capitals(text: str) -> list[str]:
    caps = []
    for m in re.finditer(r"[A-Za-z0-9']+", text):
        w = m.group()
        if not w[0].isupper():
            continue
        before = text[:m.start()].rstrip(" ")
        if before == "" or before[-1] in ".?!\n":
            continue                       # sentence-initial capital
        if w == "I" or w.startswith("I'"):
            continue
        caps.append(w)
    return caps


def check_insert(source: str, output: str, locked_symbols: list[str]) -> bool:
    if not output.strip():
        return False
    vocab = _source_vocab(source)
    src_norm = normalize_numbers(source.lower())

    for num in re.findall(r"\d+", normalize_numbers(output)):
        if num not in re.findall(r"\d+", src_norm):
            return False
    for url in _URL.findall(output):
        if url.lower() not in source.lower():
            return False
    for cap in _midsentence_capitals(output):
        if cap.lower() not in vocab:
            return False

    pos = 0
    for sym in locked_symbols:
        i = output.find(sym, pos)
        if i < 0:
            return False
        pos = i + len(sym)

    out_tokens = _tokens(output)
    if not out_tokens:
        return True
    recall = sum(t in vocab for t in out_tokens) / len(out_tokens)
    return recall >= get_settings().similarity_threshold
