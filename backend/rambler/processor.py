from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Literal

from .checks import check_insert
from .fastpath import is_fast_path, sentence_case
from .llm import LLMError, LLMRouter
from .normalize import strip_fillers
from .ops import InsertContent, Op
from .punctuation import punctuation_pass

log = logging.getLogger("rambler.processor")
COMMAND_NOT_UNDERSTOOD = "didn't understand that command"


@dataclass
class ProcessResult:
    ops: list[Op] = field(default_factory=list)
    used_llm: bool = False
    fallback: bool = False
    notice: str | None = None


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


class ContentProcessor:
    def __init__(self, router: LLMRouter):
        self.router = router

    async def process(self, buffer: str, utterance: str, mode: Literal["auto", "command"]) -> ProcessResult:
        if not strip_fillers(utterance):
            return ProcessResult()

        punct = punctuation_pass(utterance)
        symbols = [punct.text[a:b] for a, b in punct.locked]

        if mode == "auto" and is_fast_path(punct.text):
            return ProcessResult([InsertContent(text=sentence_case(punct.text), locked=punct.locked)])

        try:
            ops = await self.router.route(buffer, punct.text, punct.locked, mode)
        except LLMError as e:
            log.warning("LLM failed (%s); using fallback for %r", e, utterance)
            return self._fallback(punct.text, symbols, mode, used_llm=True)

        if mode == "command":
            ops = [o for o in ops if not isinstance(o, InsertContent)]
            return ProcessResult(ops, used_llm=True, notice=None if ops else COMMAND_NOT_UNDERSTOOD)

        checked: list[Op] = []
        for op in ops:
            if isinstance(op, InsertContent):
                if not check_insert(punct.text, op.text, symbols):
                    log.warning("faithfulness check failed: in=%r out=%r", punct.text, op.text)
                    return self._fallback(punct.text, symbols, mode, used_llm=True)
                op = InsertContent(text=op.text, locked=relocate_locked(op.text, symbols))
            checked.append(op)
        return ProcessResult(checked, used_llm=True)

    def _fallback(self, text: str, symbols: list[str], mode: str, used_llm: bool) -> ProcessResult:
        if mode == "command":
            return ProcessResult([], used_llm=used_llm, fallback=True, notice=COMMAND_NOT_UNDERSTOOD)
        clean = sentence_case(strip_fillers(text))
        if not clean:
            return ProcessResult([], used_llm=used_llm, fallback=True)
        return ProcessResult([InsertContent(text=clean, locked=relocate_locked(clean, symbols))],
                             used_llm=used_llm, fallback=True)
