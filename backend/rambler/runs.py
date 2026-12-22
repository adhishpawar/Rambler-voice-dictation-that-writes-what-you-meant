"""Accounting for one "run" (one Dictate press): per-model usage, per-utterance activity, a plain summary.

Gemini calls are attributed through `usage.current_utterance`: whatever UsageTracker records while that
context variable holds an Utterance belongs to that utterance and therefore to its run."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from .usage import UsageTracker


@dataclass(eq=False)
class Utterance:
    run: "Run"
    seq: int
    speech_end: float | None = None
    dropped: bool = False                      # noise burst: its transcript is discarded
    command_mode: bool = False
    start_ms: int = 0                          # when it was spoken, on the clock the caller feeds in
    end_ms: int = 0
    first_seq: int = 0                         # oldest audio packet it needs, pre-roll included
    rows: list[dict] = field(default_factory=list)
    done: bool = False

    def complete(self, kind: str, path: str, action: str, said: str, notice: str | None = None,
                 commands: tuple[str, ...] | list[str] = ()) -> dict:
        """Close the utterance and return its `activity` message. Safe to call twice."""
        start = self.speech_end
        tin = sum(r["in"] for r in self.rows)
        tout = sum(r["out"] for r in self.rows)
        usd = sum(self.run.tracker.cost(r["model"], r["in"], r["out"]) for r in self.rows)
        msg = {"type": "activity", "run_id": self.run.id, "seq": self.seq, "said": said, "kind": kind, "path": path,
               "action": action, "notice": notice, "commands": list(commands),
               "latency_ms": None if start is None else round((time.monotonic() - start) * 1000),
               "tokens_in": tin, "tokens_out": tout, "usd": round(usd, 6),
               "inr": self.run.to_inr(usd)}
        if not self.done:
            self.done = True
            self.run.finished(path, kind)
        return msg


class Run:
    def __init__(self, tracker: UsageTracker, usd_inr: float | None = None):
        self.id = uuid.uuid4().hex[:8]
        self.tracker, self.usd_inr = tracker, usd_inr
        self.started = time.monotonic()
        self.ended: float | None = None
        self.stop_requested = False
        self.models: dict[str, dict] = {}
        self.counts = {"utterances": 0, "commands": 0, "llm": 0, "fast": 0, "fallback": 0, "ignored": 0}
        self._seq = 0
        self._open = 0

    # ---- lifecycle ------------------------------------------------------
    def new_utterance(self) -> Utterance:
        self._seq += 1
        self._open += 1
        return Utterance(self, self._seq)

    def request_stop(self) -> None:
        self.stop_requested = True
        self._maybe_end()

    def finished(self, path: str, kind: str) -> None:
        self._open -= 1
        if path == "ignored":
            self.counts["ignored"] += 1
        else:
            self.counts["utterances"] += 1
            key = {"grammar": "commands", "llm": "llm", "fast": "fast", "fallback": "fallback"}.get(path)
            if key:
                self.counts[key] += 1
        self._maybe_end()

    def _maybe_end(self) -> None:
        if self.stop_requested and self._open <= 0 and self.ended is None:
            self.ended = time.monotonic()

    @property
    def state(self) -> str:
        if self.ended is not None:
            return "stopped"
        return "stopping" if self.stop_requested else "running"

    # ---- usage ----------------------------------------------------------
    def add(self, row: dict) -> None:
        m = self.models.setdefault(row["model"], {
            "purpose": "speech" if row.get("kind") == "asr" else "cleanup",
            "calls": 0, "tokens_in": 0, "tokens_out": 0, "audio_s": 0.0, "estimated": False})
        m["calls"] += 1
        m["tokens_in"] += row["in"]
        m["tokens_out"] += row["out"]
        m["audio_s"] += row.get("audio_s", 0.0)
        m["estimated"] = m["estimated"] or bool(row.get("estimated"))

    def to_inr(self, usd: float) -> float | None:
        return None if self.usd_inr is None else round(usd * self.usd_inr, 4)

    def snapshot(self) -> dict:
        rows = []
        for model, m in sorted(self.models.items(), key=lambda kv: kv[1]["purpose"], reverse=True):
            usd = self.tracker.cost(model, m["tokens_in"], m["tokens_out"])
            rows.append({"model": model, **m, "audio_s": round(m["audio_s"], 1), "usd": round(usd, 6),
                         "inr": self.to_inr(usd), "priced": model in self.tracker.prices})
        usd = sum(r["usd"] for r in rows)
        total = {"calls": sum(r["calls"] for r in rows), "tokens_in": sum(r["tokens_in"] for r in rows),
                 "tokens_out": sum(r["tokens_out"] for r in rows),
                 "audio_s": round(sum(r["audio_s"] for r in rows), 1), "usd": round(usd, 6), "inr": self.to_inr(usd)}
        snap = {"type": "usage", "run_id": self.id, "state": self.state,
                "duration_s": round((self.ended or time.monotonic()) - self.started, 1),
                "rows": rows, "total": total, "counts": dict(self.counts), "usd_inr": self.usd_inr}
        snap["summary"] = build_summary(snap)
        return snap


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def build_summary(snap: dict) -> str:
    c, total = snap["counts"], snap["total"]
    if c["utterances"] == 0 and total["calls"] == 0:
        return "No speech yet in this run. Press Dictate and start talking."
    minutes, seconds = divmod(int(snap["duration_s"]), 60)
    text = (f"This run lasted {minutes:02d}:{seconds:02d} with {_plural(c['utterances'], 'utterance')} "
            f"({total['audio_s']:.0f} s of speech).")
    parts = []
    if c["commands"]:
        parts.append(f"{_plural(c['commands'], 'command')} handled without the cleanup model")
    if c["llm"]:
        parts.append(f"{c['llm']} sent to the cleanup model")
    if c["fast"]:
        parts.append(f"{c['fast']} took the instant path")
    if c["fallback"]:
        parts.append(f"{c['fallback']} fell back to the raw text")
    if c["ignored"]:
        parts.append(f"{c['ignored']} ignored as noise or fillers")
    if parts:
        text += " " + ", ".join(parts) + "."
    text += f" Estimated cost ${total['usd']:.4f}"
    if total["inr"] is not None:
        text += f" (₹{total['inr']:.2f})"
    speech = sum(r["usd"] for r in snap["rows"] if r["purpose"] == "speech")
    if total["usd"] > 0:
        text += f"; speech is {round(100 * speech / total['usd'])}% of it"
    return text + "."
