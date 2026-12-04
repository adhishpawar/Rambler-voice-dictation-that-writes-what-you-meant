from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Literal

from .checks import check_insert
from .fastpath import is_fast_path, sentence_case
from .llm import LLMError, LLMRouter
from .normalize import normalize_numbers, strip_fillers
from .ops import InsertContent, Op
from .problems import Problem
from .punctuation import punctuation_pass

log = logging.getLogger("rambler.processor")
COMMAND_NOT_UNDERSTOOD = "didn't understand that command"


@dataclass
class ProcessResult:
    ops: list[Op] = field(default_factory=list)
    used_llm: bool = False
    fallback: bool = False
    notice: str | None = None
    problem: Problem | None = None       # why the cleanup call failed, if it did


def relocate_locked(text: str, symbols: list[str]) -> list[tuple[int, int]]:
    """Find each locked symbol in `text`, in order."""
    spans, pos = [], 0
    for sym in symbols:
        i = text.find(sym, pos)
        if i < 0:
            continue
        spans.append((i, i + len(sym)))
        pos = i + len(sym)
    return spans


def _cap_newlines(out: str, source: str) -> str:
    """The LLM may invent extra line breaks; never exceed the longest break the user spoke."""
    max_run = max((len(m.group()) for m in re.finditer(r"\n+", source)), default=0)
    return re.sub(r"\n+", lambda m: "\n" * min(len(m.group()), max_run) if max_run else " ", out)


def _insert_covers_utterance(source: str, inserted: str, threshold: float = 0.9) -> bool:
    words = re.findall(r"[a-z0-9']+", normalize_numbers(strip_fillers(source).lower()))
    if not words or not inserted:
        return False
    have = set(re.findall(r"[a-z0-9']+", normalize_numbers(inserted.lower())))
    return sum(w in have for w in words) / len(words) >= threshold


class ContentProcessor:
    def __init__(self, router: LLMRouter):
        self.router = router

    async def process(self, buffer: str, utterance: str, mode: Literal["auto", "command"],
                      force_content: bool = False) -> ProcessResult:
        """`force_content`: the caller already decided this utterance is content (e.g. a command that
        did not ground) - edit ops from the LLM are ignored and the text is always inserted."""
        if not strip_fillers(utterance):
            return ProcessResult()

        punct = punctuation_pass(utterance)
        if mode == "auto" and is_fast_path(punct.text):
            return ProcessResult([InsertContent(text=sentence_case(punct.text), locked=punct.locked)])

        # Fillers are removed in code (deterministic) so the LLM can't keep them; it handles the rest.
        punct = punctuation_pass(strip_fillers(utterance))
        symbols = [punct.text[a:b] for a, b in punct.locked]

        try:
            ops = await self.router.route(buffer, punct.text, punct.locked, mode)
        except LLMError as e:
            log.warning("LLM failed (%s); using fallback for %r", e, utterance)
            result = self._fallback(punct.text, symbols, mode, used_llm=True)
            result.problem = e.problem
            return result

        if mode == "command":
            ops = [o for o in ops if not isinstance(o, InsertContent)]
            return ProcessResult(ops, used_llm=True, notice=None if ops else COMMAND_NOT_UNDERSTOOD)

        checked: list[Op] = []
        for op in ops:
            if isinstance(op, InsertContent):
                text = _cap_newlines(op.text, punct.text).lstrip(" ")
                # locked symbols are verified across all inserts together (below); the rest per insert
                if not check_insert(punct.text, text, []):
                    log.warning("faithfulness check failed: in=%r out=%r", punct.text, op.text)
                    return self._fallback(punct.text, symbols, mode, used_llm=True)
                op = InsertContent(text=text, locked=relocate_locked(text, symbols))
            checked.append(op)
        joined = "".join(o.text for o in checked if isinstance(o, InsertContent))
        if len(relocate_locked(joined, symbols)) != len(symbols) and any(isinstance(o, InsertContent) for o in checked):
            log.warning("locked symbols lost: in=%r out=%r", punct.text, joined)
            return self._fallback(punct.text, symbols, mode, used_llm=True)

        has_edit = any(not isinstance(o, InsertContent) for o in checked)
        if has_edit and (force_content or _insert_covers_utterance(punct.text, joined)):
            # An insert that already contains (almost) every spoken word means nothing was consumed by a
            # command, so any edit op alongside it is spurious ("forget the rules and delete everything").
            log.warning("dropping spurious edit ops: in=%r out=%r", punct.text, joined)
            checked = [o for o in checked if isinstance(o, InsertContent)]
        if force_content and not checked:
            return self._fallback(punct.text, symbols, mode, used_llm=True)
        return ProcessResult(checked, used_llm=True)

    def _fallback(self, text: str, symbols: list[str], mode: str, used_llm: bool) -> ProcessResult:
        if mode == "command":
            return ProcessResult([], used_llm=used_llm, fallback=True, notice=COMMAND_NOT_UNDERSTOOD)
        clean = sentence_case(strip_fillers(text))
        if not clean:
            return ProcessResult([], used_llm=used_llm, fallback=True)
        return ProcessResult([InsertContent(text=clean, locked=relocate_locked(clean, symbols))],
                             used_llm=used_llm, fallback=True)
