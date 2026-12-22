from __future__ import annotations

import asyncio
import collections
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .document import Document
from .grammar import match_command
from .grounder import find_anchor, is_noop
from .normalize import strip_fillers
from .ops import InsertContent, InsertFormat, Op, Replace, Undo
from .problems import Problem
from .processor import ContentProcessor, ProcessResult
from .runs import Utterance
from .usage import current_utterance

log = logging.getLogger("rambler.session")
Send = Callable[[dict], Awaitable[None]]


@dataclass(eq=False)                             # two identical Undo presses are still two items
class _Item:
    raw: str
    mode: str
    ops: list[Op] | None = None                 # grammar-matched ops
    task: asyncio.Task | None = None            # content processing
    seg_id: int | None = None                   # pending segment, if already shown
    t_final: float = 0.0
    utt: Utterance | None = None                # set when the utterance belongs to a Dictate run


def _command_key(op: Op) -> str:
    if isinstance(op, InsertFormat):
        return "new_line" if op.text == "\n" else "new_paragraph"
    return op.op


class Session:
    """Owns the document. Items are applied strictly in utterance order by one worker."""

    def __init__(self, processor: ContentProcessor, send: Send):
        self.processor, self.send = processor, send
        self.doc = Document()
        self.command_mode = False
        self._queue: asyncio.Queue[_Item] = asyncio.Queue()
        self._waiting: collections.deque[_Item] = collections.deque()   # queued, i.e. spoken after the current one
        self._worker: asyncio.Task | None = None
        self._outstanding = 0
        self._unapplied_edits = 0               # queued non-content items (they act on displayed text)
        self._actions: list[str] = []           # what the item being applied did (worker is serial)
        self._notices: list[str] = []
        self._ungrounded: str | None = None
        self._problem: Problem | None = None

    # ---- inputs ---------------------------------------------------------
    def set_command_mode(self, on: bool) -> None:
        self.command_mode = on

    async def on_partial(self, text: str) -> None:
        await self.send({"type": "partial", "text": text})

    async def on_final(self, text: str, utt: Utterance | None = None) -> None:
        if not strip_fillers(text):
            if utt:
                await self.report_ignored(utt, text)
            return
        item = _Item(raw=text, mode="command" if self.command_mode else "auto", t_final=time.monotonic(), utt=utt)
        ops = match_command(text)
        if ops is not None:
            item.ops = ops
            self._unapplied_edits += 1
        else:
            buffer = self.doc.displayed_text()
            token = current_utterance.set(utt)       # the task inherits it: its LLM cost is this utterance's
            try:
                item.task = asyncio.create_task(self.processor.process(buffer, text, item.mode))  # type: ignore[arg-type]
            finally:
                current_utterance.reset(token)
            # Show raw text at once, unless an earlier queued command still has to act on the older text.
            if item.mode == "auto" and self._unapplied_edits == 0:
                item.seg_id = self.doc.add_pending(text)
                self._waiting.append(item)
                await self._send_doc()
        await self._enqueue(item)

    @contextlib.contextmanager
    def _earlier_only(self):
        """Hide the text of later utterances while the current one changes the document, so an edit can only
        reach what was said before it. Keep the block free of awaits."""
        held = self.doc.detach([i.seg_id for i in self._waiting if i.seg_id is not None])
        try:
            yield
        finally:
            self.doc.reattach(held)

    async def undo(self) -> None:
        self._unapplied_edits += 1
        await self._enqueue(_Item(raw="", mode="auto", ops=[Undo()]))

    async def drain(self) -> None:
        await self._queue.join()

    async def close(self) -> None:
        """Stop the worker (and any in-flight cleanups). Safe to call more than once."""
        if self._worker and not self._worker.done():
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass

    # ---- worker ---------------------------------------------------------
    async def _enqueue(self, item: _Item) -> None:
        if item not in self._waiting:
            self._waiting.append(item)
        if self._outstanding == 0:
            await self.send({"type": "status", "value": "processing", "detail": ""})
        self._outstanding += 1
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run())
        await self._queue.put(item)

    async def _run(self) -> None:
        while True:
            item = await self._queue.get()
            self._waiting.remove(item)
            self._actions, self._notices, self._ungrounded, self._problem = [], [], None, None
            token = current_utterance.set(item.utt)
            try:
                await self._apply_item(item)
            except Exception:                    # never kill the worker
                log.exception("failed to apply %r", item.raw)
                if item.utt and not item.utt.done:
                    await self._report(item.utt, "content", "fallback", "Could not apply", item.raw)
            finally:
                current_utterance.reset(token)
                self._outstanding -= 1
                self._queue.task_done()
                if self._outstanding == 0:
                    await self.send({"type": "status", "value": "listening", "detail": ""})

    async def _apply_item(self, item: _Item) -> None:
        if item.ops is not None:
            highlight = None
            for op in item.ops:
                highlight = await self._apply_op(op, item.raw, item.mode) or highlight
            self._unapplied_edits -= 1
            await self._send_doc(highlight)
            log.info("command applied in %.0f ms", (time.monotonic() - item.t_final) * 1000)
            if item.utt:
                if self._ungrounded:
                    used_llm = bool(item.utt.rows and any(r.get("kind") != "asr" for r in item.utt.rows))
                    action = self._summary() if self._problem else f"Couldn't find '{self._ungrounded}', written as text"
                    await self._report(item.utt, "content", "llm" if used_llm else "fast", action, item.raw)
                else:
                    await self._report(item.utt, "command", "grammar", self._summary(), item.raw,
                                       [_command_key(o) for o in item.ops])
            return

        assert item.task is not None
        try:
            result: ProcessResult = await item.task
        except Exception:
            log.exception("processor crashed")
            result = ProcessResult([InsertContent(text=item.raw)], fallback=True)
        if result.problem:
            await self._tell(result.problem)
        if result.notice:
            await self._notice(result.notice)

        ops = result.ops
        seg_id = item.seg_id
        if seg_id is None and item.mode == "auto" and ops and isinstance(ops[0], InsertContent):
            with self._earlier_only():
                seg_id = self.doc.add_pending(item.raw)
        elif seg_id is not None and not (ops and isinstance(ops[0], InsertContent)):
            self.doc.remove(seg_id)              # edits first: they act on text before this utterance
            seg_id = None

        highlight = None
        for op in ops:
            if isinstance(op, InsertContent) and seg_id is not None:
                self.doc.settle(seg_id, op.text, op.locked, "raw_fallback" if result.fallback else "clean")
                self._actions.append("Added text")
                seg_id = None
            else:
                highlight = await self._apply_op(op, item.raw, item.mode, from_content=True) or highlight
        if seg_id is not None:                   # nothing replaced the pending raw text
            self.doc.remove(seg_id)
        await self._send_doc(highlight)
        log.info("content settled in %.0f ms (llm=%s fallback=%s)",
                 (time.monotonic() - item.t_final) * 1000, result.used_llm, result.fallback)
        if item.utt:
            edits = [o for o in result.ops if not isinstance(o, InsertContent)]
            path = "fallback" if result.fallback else "llm" if result.used_llm else "fast"
            await self._report(item.utt, "command" if edits else "content", path, self._summary(), item.raw,
                               [_command_key(o) for o in edits])

    async def _apply_op(self, op: Op, raw: str, mode: str, from_content: bool = False):
        if isinstance(op, Replace):
            if is_noop(op.anchor, op.replacement):
                await self._notice("couldn't tell what to change"); return None
            with self._earlier_only():
                span = find_anchor(self.doc.displayed_text(), op.anchor)
                r = self.doc.apply(op, span) if span is not None else None
            if span is None:
                if mode == "command":
                    await self._notice(f"couldn't find '{op.anchor}'"); return None
                if from_content:                 # LLM-proposed edit that does not ground: ignore
                    return None
                self._ungrounded = op.anchor
                with self._earlier_only():
                    earlier = self.doc.displayed_text()
                res = await self.processor.process(earlier, raw, "auto", force_content=True)
                if res.problem:
                    await self._tell(res.problem)
                for o in res.ops:                # treated as content: only insertions are honoured
                    if isinstance(o, InsertContent):
                        with self._earlier_only():
                            self.doc.apply(o)
                return None
        else:
            with self._earlier_only():
                before = self.doc.undo_label
                r = self.doc.apply(op)
            if r.applied and isinstance(op, Undo):
                self._actions.append(f"Undid: {before}")
        if r.applied and not isinstance(op, Undo):
            with self._earlier_only():
                self._actions.append(self.doc.undo_label or "Changed text")
        if r.notice:
            await self._notice(r.notice)
        return r.highlight

    # ---- outputs --------------------------------------------------------
    async def _notice(self, text: str) -> None:
        self._notices.append(text)
        await self.send({"type": "notice", "text": text})

    async def _tell(self, problem: Problem) -> None:
        self._problem = problem
        await self.send(problem.message())

    def _summary(self) -> str:
        if self._problem:
            return f"Inserted without cleanup: {self._problem.title}"
        return ", ".join(self._actions) or ", ".join(self._notices) or "Nothing changed"

    async def report_ignored(self, utt: Utterance, said: str) -> None:
        await self._report(utt, "content", "ignored", "Ignored (noise or fillers)", said)

    async def _report(self, utt: Utterance, kind: str, path: str, action: str, said: str,
                      commands: list[str] | None = None) -> None:
        try:                                     # telemetry must never break dictation
            await self.send(utt.complete(kind=kind, path=path, action=action, said=said,
                                         notice=self._notices[0] if self._notices and path != "ignored" else None,
                                         commands=commands or []))
            await self.send(utt.run.snapshot())
        except Exception:                        # noqa: BLE001
            log.warning("could not report activity", exc_info=True)

    async def _send_doc(self, highlight: tuple[int, int] | None = None) -> None:
        await self.send({
            "type": "doc", "text": self.doc.displayed_text(),
            "highlight": {"start": highlight[0], "end": highlight[1]} if highlight else None,
            "undo_label": self.doc.undo_label,
        })
