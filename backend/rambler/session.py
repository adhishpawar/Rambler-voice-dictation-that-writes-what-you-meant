from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .document import Document
from .grammar import match_command
from .grounder import find_anchor, is_noop
from .normalize import strip_fillers
from .ops import InsertContent, Op, Replace, Undo
from .processor import ContentProcessor, ProcessResult

log = logging.getLogger("rambler.session")
Send = Callable[[dict], Awaitable[None]]


@dataclass
class _Item:
    raw: str
    mode: str
    ops: list[Op] | None = None                 # grammar-matched ops
    task: asyncio.Task | None = None            # content processing
    seg_id: int | None = None                   # pending segment, if already shown
    t_final: float = 0.0


class Session:
    """Owns the document. Items are applied strictly in utterance order by one worker."""

    def __init__(self, processor: ContentProcessor, send: Send):
        self.processor, self.send = processor, send
        self.doc = Document()
        self.command_mode = False
        self._queue: asyncio.Queue[_Item] = asyncio.Queue()
        self._worker: asyncio.Task | None = None
        self._outstanding = 0
        self._unapplied_edits = 0               # queued non-content items (they act on displayed text)

    # ---- inputs ---------------------------------------------------------
    def set_command_mode(self, on: bool) -> None:
        self.command_mode = on

    async def on_partial(self, text: str) -> None:
        await self.send({"type": "partial", "text": text})

    async def on_final(self, text: str) -> None:
        if not strip_fillers(text):
            return
        item = _Item(raw=text, mode="command" if self.command_mode else "auto", t_final=time.monotonic())
        ops = match_command(text)
        if ops is not None:
            item.ops = ops
            self._unapplied_edits += 1
        else:
            buffer = self.doc.displayed_text()
            item.task = asyncio.create_task(self.processor.process(buffer, text, item.mode))  # type: ignore[arg-type]
            # Show raw text at once, unless an earlier queued command still has to act on the older text.
            if item.mode == "auto" and self._unapplied_edits == 0:
                item.seg_id = self.doc.add_pending(text)
                await self._send_doc()
        await self._enqueue(item)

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
        if self._outstanding == 0:
            await self.send({"type": "status", "value": "processing", "detail": ""})
        self._outstanding += 1
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run())
        await self._queue.put(item)

    async def _run(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                await self._apply_item(item)
            except Exception:                    # never kill the worker
                log.exception("failed to apply %r", item.raw)
            finally:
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
            return

        assert item.task is not None
        try:
            result: ProcessResult = await item.task
        except Exception:
            log.exception("processor crashed")
            result = ProcessResult([InsertContent(text=item.raw)], fallback=True)
        if result.notice:
            await self.send({"type": "notice", "text": result.notice})

        ops = result.ops
        seg_id = item.seg_id
        if seg_id is None and item.mode == "auto" and ops and isinstance(ops[0], InsertContent):
            seg_id = self.doc.add_pending(item.raw)
        elif seg_id is not None and not (ops and isinstance(ops[0], InsertContent)):
            self.doc.remove(seg_id)              # edits first: they act on text before this utterance
            seg_id = None

        highlight = None
        for op in ops:
            if isinstance(op, InsertContent) and seg_id is not None:
                self.doc.settle(seg_id, op.text, op.locked, "raw_fallback" if result.fallback else "clean")
                seg_id = None
            else:
                highlight = await self._apply_op(op, item.raw, item.mode, from_content=True) or highlight
        if seg_id is not None:                   # nothing replaced the pending raw text
            self.doc.remove(seg_id)
        await self._send_doc(highlight)
        log.info("content settled in %.0f ms (llm=%s fallback=%s)",
                 (time.monotonic() - item.t_final) * 1000, result.used_llm, result.fallback)

    async def _apply_op(self, op: Op, raw: str, mode: str, from_content: bool = False):
        if isinstance(op, Replace):
            if is_noop(op.anchor, op.replacement):
                await self._notice("couldn't tell what to change"); return None
            span = find_anchor(self.doc.displayed_text(), op.anchor)
            if span is None:
                if mode == "command":
                    await self._notice(f"couldn't find '{op.anchor}'"); return None
                if from_content:                 # LLM-proposed edit that does not ground: ignore
                    return None
                res = await self.processor.process(self.doc.displayed_text(), raw, "auto", force_content=True)
                for o in res.ops:                # treated as content: only insertions are honoured
                    if isinstance(o, InsertContent):
                        self.doc.apply(o)
                return None
            r = self.doc.apply(op, span)
        else:
            r = self.doc.apply(op)
        if r.notice:
            await self._notice(r.notice)
        return r.highlight

    # ---- outputs --------------------------------------------------------
    async def _notice(self, text: str) -> None:
        await self.send({"type": "notice", "text": text})

    async def _send_doc(self, highlight: tuple[int, int] | None = None) -> None:
        await self.send({
            "type": "doc", "text": self.doc.displayed_text(),
            "highlight": {"start": highlight[0], "end": highlight[1]} if highlight else None,
            "undo_label": self.doc.undo_label,
        })
