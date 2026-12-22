from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Literal

from .normalize import match_case
from .ops import (DeleteLastLine, DeleteLastSentence, DeleteLastWord, InsertContent,
                  InsertFormat, Op, RemoveLastUtterance, Replace, Undo)
from .text_ops import (delete_last_line, delete_last_sentence, delete_last_word,
                       join_segments, needs_space)

Status = Literal["pending", "clean", "raw_fallback"]


@dataclass
class Segment:
    id: int
    raw: str
    text: str | None
    status: Status
    locked: list[tuple[int, int]] = field(default_factory=list)

    @property
    def shown(self) -> str:
        return self.raw if self.text is None else self.text


@dataclass
class ApplyResult:
    applied: bool
    highlight: tuple[int, int] | None = None
    notice: str | None = None
    reason: str | None = None


@dataclass
class UndoEntry:
    before: list[Segment]
    label: str
    seg_id: int | None = None


class Document:
    def __init__(self) -> None:
        self.segments: list[Segment] = []
        self.undo_stack: list[UndoEntry] = []
        self._next_id = 1

    # ---- reading -------------------------------------------------------
    def displayed_text(self) -> str:
        return join_segments([s.shown for s in self.segments])

    @property
    def undo_label(self) -> str | None:
        return self.undo_stack[-1].label if self.undo_stack else None

    def all_settled_before(self, seg_id: int | None) -> bool:
        for s in self.segments:
            if seg_id is not None and s.id >= seg_id:
                break
            if s.status == "pending":
                return False
        return True

    def _layout(self) -> list[tuple[Segment, int, int]]:
        out, acc = [], ""
        for s in self.segments:
            t = s.shown
            if not t:
                continue
            acc += " " if needs_space(acc, t) else ""
            out.append((s, len(acc), len(acc) + len(t)))
            acc += t
        return out

    # ---- undo plumbing -------------------------------------------------
    def _push(self, label: str, seg_id: int | None = None) -> None:
        self.undo_stack.append(UndoEntry(copy.deepcopy(self.segments), label, seg_id))

    def undo(self) -> ApplyResult:
        if not self.undo_stack:
            return ApplyResult(False, notice="nothing to undo")
        self.segments = self.undo_stack.pop().before
        return ApplyResult(True)

    # ---- segment lifecycle --------------------------------------------
    def add_pending(self, raw: str) -> int:
        sid = self._next_id; self._next_id += 1
        self._push("Inserted text", sid)
        self.segments.append(Segment(sid, raw, None, "pending"))
        return sid

    def settle(self, seg_id: int, text: str, locked: list[tuple[int, int]], status: str) -> None:
        """Swap cleaned text in. Not an undo entry; earlier snapshots are patched so undo keeps it."""
        for seglist in [self.segments, *[e.before for e in self.undo_stack]]:
            for s in seglist:
                if s.id == seg_id:
                    s.text, s.locked, s.status = text, list(locked), status  # type: ignore[assignment]

    def remove(self, seg_id: int) -> None:
        self.segments = [s for s in self.segments if s.id != seg_id]
        self.undo_stack = [e for e in self.undo_stack if e.seg_id != seg_id]
        for e in self.undo_stack:
            e.before = [s for s in e.before if s.id != seg_id]

    def detach(self, ids: list[int]) -> list[Segment]:
        """Take pending segments out (with their undo entries) so that edits cannot see them."""
        held = [s for s in self.segments if s.id in ids]
        for s in held:
            self.remove(s.id)
        return held

    def reattach(self, held: list[Segment]) -> None:
        for s in held:
            self._push("Inserted text", s.id)
            self.segments.append(s)

    # ---- applying ops --------------------------------------------------
    def apply(self, op: Op, span: tuple[int, int] | None = None) -> ApplyResult:
        if isinstance(op, Undo):
            return self.undo()
        if isinstance(op, InsertContent):
            sid = self._new_clean(op.text, op.locked, "Inserted text")
            return ApplyResult(True)
        if isinstance(op, InsertFormat):
            self._new_clean(op.text, [], "Inserted line break")
            return ApplyResult(True)

        displayed = self.displayed_text()
        if not displayed.strip():
            return ApplyResult(False, notice="nothing to edit")

        if isinstance(op, RemoveLastUtterance):
            self._push("Removed last utterance")
            self.segments.pop()
            return ApplyResult(True)
        if isinstance(op, DeleteLastWord):
            return self._rewrite(delete_last_word(displayed), "word")
        if isinstance(op, DeleteLastSentence):
            return self._rewrite(delete_last_sentence(displayed), "sentence")
        if isinstance(op, DeleteLastLine):
            return self._rewrite(delete_last_line(displayed), "line")
        if isinstance(op, Replace):
            if span is None:
                return ApplyResult(False, reason="no span")
            old = displayed[span[0]:span[1]]
            new = match_case(old, op.replacement)
            res = self._replace_span(span[0], span[1], new, f"Changed '{old}' to '{new}'")
            if res.applied:
                res.highlight = (span[0], span[0] + len(new))
            return res
        return ApplyResult(False, reason="unsupported op")

    def _new_clean(self, text: str, locked: list[tuple[int, int]], label: str) -> int:
        sid = self._next_id; self._next_id += 1
        self._push(label, sid)
        self.segments.append(Segment(sid, text, text, "clean", list(locked)))
        return sid

    def _rewrite(self, new: str, what: str) -> ApplyResult:
        old = self.displayed_text()
        cp = 0
        while cp < min(len(old), len(new)) and old[cp] == new[cp]:
            cp += 1
        cs = 0
        while cs < min(len(old), len(new)) - cp and old[-1 - cs] == new[-1 - cs]:
            cs += 1
        removed = old[cp:len(old) - cs].strip(" ,.;:!?\n")
        label = f"Deleted '{removed}'" if what == "word" else f"Deleted {what}"
        return self._replace_span(cp, len(old) - cs, new[cp:len(new) - cs], label)

    def _replace_span(self, start: int, end: int, new: str, label: str) -> ApplyResult:
        layout = self._layout()
        hit = [(s, a, b) for s, a, b in layout if a < end and b > start]
        if not hit:
            return ApplyResult(False, reason="span outside text")
        first, fa, _ = hit[0]
        last, la, lb = hit[-1]
        prefix = first.shown[: max(0, start - fa)]
        suffix = last.shown[end - la:] if end < lb else ""
        merged = prefix + new + suffix
        keep_locked = [(a, b) for a, b in first.locked if b <= len(prefix)]
        shift = len(prefix) + len(new) - (end - la)
        keep_locked += [(a + shift, b + shift) for a, b in last.locked if a >= end - la]
        self._push(label)
        ids = {s.id for s, _, _ in hit}
        idx = self.segments.index(first)
        self.segments = [s for s in self.segments if s.id not in ids or s is first]
        if merged:
            first.raw = first.text = merged
            first.status, first.locked = "clean", keep_locked
        else:
            self.segments.pop(idx)
        return ApplyResult(True)
