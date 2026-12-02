"""LLM cost / usage tracking: one JSON line per call, plus running totals."""
import json
import threading
import time
from pathlib import Path


class UsageTracker:
    def __init__(self, path: str | Path, price_in_per_m: float = 0.0, price_out_per_m: float = 0.0):
        self.path = Path(path)
        self.price_in, self.price_out = price_in_per_m, price_out_per_m
        self._lock = threading.Lock()

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return (tokens_in * self.price_in + tokens_out * self.price_out) / 1_000_000

    def record(self, model: str, tokens_in: int, tokens_out: int, latency_s: float = 0.0, ok: bool = True,
               **extra) -> None:
        """`extra` is stored as-is (e.g. kind="asr", audio_s=4.1, estimated=True)."""
        row = {"ts": time.time(), "model": model, "in": tokens_in, "out": tokens_out,
               "usd": round(self.cost(tokens_in, tokens_out), 8), "latency_s": round(latency_s, 3), "ok": ok, **extra}
        with self._lock, self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def totals(self) -> dict:
        t = {"calls": 0, "in": 0, "out": 0, "usd": 0.0, "failures": 0, "asr_audio_s": 0.0}
        if not self.path.exists():
            return t
        for line in self.path.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            t["calls"] += 1; t["in"] += r["in"]; t["out"] += r["out"]; t["usd"] += r["usd"]
            t["failures"] += 0 if r["ok"] else 1
            t["asr_audio_s"] += r.get("audio_s", 0.0)
        t["usd"] = round(t["usd"], 6)
        t["asr_audio_s"] = round(t["asr_audio_s"], 1)
        return t
