"""Cleanup for text that serves as a record: punctuation and fillers may change, words may not."""
from __future__ import annotations

import logging
import re

from .fastpath import sentence_case
from .normalize import normalize_numbers, strip_fillers
from .ops import InsertContent
from .processor import ContentProcessor

log = logging.getLogger("rambler.record")
# "-3" and "3", "5%" and "5", "1.5" and "1 5" differ, so signs, units and decimals count as words.
_WORD = re.compile(r"\d+(?:\.\d+)+|[^\W_]+(?:'[^\W_]+)*|(?<!\w)-(?=\d)|[%\u00b0$\u20ac\u00a3\u20b9+<>=]")
_SPOKEN = {"%": "percent", "\u00b0": "degrees", "-": "minus"}


def _words(text: str) -> list[str]:
    text = strip_fillers(text).lower().replace("\u2019", "'").replace("\u2212", "-")
    return [_SPOKEN.get(w, w) for w in _WORD.findall(normalize_numbers(text))]


def same_words(source: str, output: str) -> bool:
    """True if `output` has the words of `source` in order. It may only leave out a stumble, i.e. a word
    said twice in a row; a repeated number is never a stumble."""
    src, out = _words(source), _words(output)
    j = 0
    for i, word in enumerate(src):
        if j < len(out) and out[j] == word:
            j += 1
        elif not (i and word == src[i - 1] and not word.isdigit()):
            return False
    return j == len(out)


async def clean_for_record(processor: ContentProcessor, raw: str) -> tuple[str, bool]:
    """Returns (text, whether the cleaned version was accepted). Never raises, never edits."""
    plain = sentence_case(strip_fillers(raw))
    try:
        result = await processor.process("", raw, "auto", force_content=True)
    except Exception:                                # noqa: BLE001 - the spoken words are always good enough
        log.warning("cleanup failed", exc_info=True)
        return plain, False
    text = "".join(op.text for op in result.ops if isinstance(op, InsertContent)).strip()
    if text and not result.fallback and same_words(raw, text):
        return text, True
    return plain, False
