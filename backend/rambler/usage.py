"""LLM / ASR cost and usage tracking: one JSON line per call; totals are priced at read time so a change
to the price table also re-prices history."""
from __future__ import annotations

import json
import logging
import threading
import time
from contextvars import ContextVar
from pathlib import Path

log = logging.getLogger("rambler.usage")
# The utterance (runs.Utterance) that calls recorded right now belong to; asyncio tasks inherit it.
current_utterance: ContextVar = ContextVar("rambler_utterance", default=None)

# USD per 1M tokens, Gemini API *paid tier* list prices (https://ai.google.dev/gemini-api/docs/pricing,
# read 2026-12-02). The free tier is free of charge but uses your data to improve Google's products.
# Override/extend with PRICES_JSON in .env, e.g. {"some-model": {"in": 0.1, "out": 0.4}}.
DEFAULT_PRICES: dict[str, dict[str, float]] = {
    "gemini-3.5-flash-lite": {"in": 0.30, "out": 2.50},
    # audio input $3.50/1M (~$0.005/min at 25 tokens/s), text output $21/1M (~$0.004/min)
    "gemini-3.5-transcribe-live": {"in": 3.50, "out": 21.00},
}


class UsageTracker:
    def __init__(self, path: str | Path, prices: dict[str, dict[str, float]] | None = None):
        self.path = Path(path)
        self.prices = {**DEFAULT_PRICES, **(prices or {})}
        self._lock = threading.Lock()

    def cost(self, model: str, tokens_in: int, tokens_out: int) -> float:
        p = self.prices.get(model)
        return 0.0 if p is None else (tokens_in * p["in"] + tokens_out * p["out"]) / 1_000_000

    def record(self, model: str, tokens_in: int, tokens_out: int, latency_s: float = 0.0, ok: bool = True,
               **extra) -> None:
        """`extra` is stored as-is (e.g. kind="asr", audio_s=4.1, estimated=True)."""
        row = {"ts": time.time(), "model": model, "in": tokens_in, "out": tokens_out,
               "usd": round(self.cost(model, tokens_in, tokens_out), 8),
               "latency_s": round(latency_s, 3), "ok": ok, **extra}
        utt = current_utterance.get()
        if utt is not None:
            row["run_id"] = utt.run.id
            utt.rows.append(row)
            utt.run.add(row)
        try:
            with self._lock, self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        except OSError:                          # accounting must never break dictation
            log.warning("could not write %s", self.path, exc_info=True)

    def totals(self, since: float | None = None) -> dict:
        """Aggregate over the log (optionally only rows newer than `since`, a unix timestamp)."""
        by_model: dict[str, dict] = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                r = json.loads(line)
                if since is not None and r["ts"] < since:
                    continue
                m = by_model.setdefault(r["model"], {"calls": 0, "in": 0, "out": 0, "usd": 0.0,
                                                     "failures": 0, "audio_s": 0.0})
                m["calls"] += 1; m["in"] += r["in"]; m["out"] += r["out"]
                m["failures"] += 0 if r["ok"] else 1
                m["audio_s"] += r.get("audio_s", 0.0)
        for model, m in by_model.items():
            m["usd"] = round(self.cost(model, m["in"], m["out"]), 6)
            m["audio_s"] = round(m["audio_s"], 1)
        total = {k: sum(m[k] for m in by_model.values()) for k in ("calls", "in", "out", "failures")}
        total["usd"] = round(sum(m["usd"] for m in by_model.values()), 6)
        total["asr_audio_s"] = round(sum(m["audio_s"] for m in by_model.values()), 1)
        total["by_model"] = by_model
        total["unpriced_models"] = sorted(m for m in by_model if m not in self.prices)
        total["note"] = "USD at paid-tier list prices; the Gemini free tier bills nothing"
        return total
