"""Golden-set evaluation.

  python eval/run_eval.py            # real Gemini cleanup model (costs a few cents; logged to usage.jsonl)
  python eval/run_eval.py --fake     # offline: deterministic stub LLM, skips cases flagged "llm": true
  python eval/run_eval.py --category commands --show-all

Golden line: {"id","category","steps":[utterances],"expected":"final text",
              "llm":bool (needs the real model), "match":"exact"|"loose",
              "known_failure":bool (documented limitation; reported, not counted), "note":str}
Exit code 1 if command precision < 0.97 or faithfulness failure rate > 0.02.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from rambler.fastpath import sentence_case  # noqa: E402
from rambler.llm import LLMRouter  # noqa: E402
from rambler.normalize import normalize_numbers, strip_fillers  # noqa: E402
from rambler.processor import ContentProcessor  # noqa: E402
from rambler.session import Session  # noqa: E402

GOLDEN = Path(__file__).with_name("golden.jsonl")
COMMAND_CATEGORIES = {"commands", "replace_grounding", "chained"}
FAITHFULNESS_MARKERS = ("faithfulness check failed", "locked symbols lost")


# ---- LLM clients ------------------------------------------------------------
class StubLLM:
    """Offline stand-in: plain cleanup (strip fillers + sentence case), never an edit op."""

    async def generate_json(self, system, prompt, schema, timeout_s):
        m = re.search(r"<utterance>(.*?)</utterance>", prompt, re.S)
        text = m.group(1).replace("⟦", "").replace("⟧", "") if m else ""
        return json.dumps({"ops": [{"op": "insert_content", "text": sentence_case(strip_fillers(text))}]})


class CountingClient:
    def __init__(self, inner):
        self.inner, self.calls = inner, 0

    async def generate_json(self, *a, **kw):
        self.calls += 1
        return await self.inner.generate_json(*a, **kw)


class _FaithfulnessCounter(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.count = 0

    def emit(self, record):
        if record.getMessage().startswith(FAITHFULNESS_MARKERS):
            self.count += 1


# ---- comparison ---------------------------------------------------------------
def _loose(s: str) -> str:
    s = normalize_numbers(re.sub(r"[^\w\s']", " ", s.lower()))
    return re.sub(r"\s+", " ", s).strip()


def matches(got: str, expected: str, mode: str) -> bool:
    if mode == "loose":
        return _loose(got) == _loose(expected)
    return got.rstrip() == expected.rstrip()


# ---- running --------------------------------------------------------------------
async def run_case(case: dict, client: CountingClient, timeout_s: float) -> dict:
    sent: list[dict] = []

    async def send(m):
        sent.append(m)

    session = Session(ContentProcessor(LLMRouter(client, timeout_s=timeout_s)), send)
    try:
        for step in case["steps"]:
            await session.on_final(step)
            await session.drain()      # utterances are spoken one after another, so settle each
    finally:
        await session.close()
    docs = [m["text"] for m in sent if m["type"] == "doc"]
    got = docs[-1] if docs else ""
    ok = matches(got, case["expected"], case.get("match", "exact"))
    return {"id": case["id"], "category": case["category"], "passed": ok, "got": got,
            "expected": case["expected"], "known_failure": case.get("known_failure", False),
            "note": case.get("note", ""), "steps": case["steps"]}


async def arun_eval(path: Path = GOLDEN, fake: bool = False, category: str | None = None,
                    concurrency: int = 4, timeout_s: float = 10.0) -> dict:
    cases = [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]
    if category:
        cases = [c for c in cases if c["category"] == category]
    skipped = [c["id"] for c in cases if fake and c.get("llm")]
    cases = [c for c in cases if not (fake and c.get("llm"))]

    if fake:
        inner, tracker = StubLLM(), None
    else:
        from rambler.config import get_settings
        from rambler.llm import GeminiClient
        from rambler.usage import UsageTracker
        s = get_settings()
        tracker = UsageTracker(ROOT / "usage.jsonl", s.price_in_per_m, s.price_out_per_m)
        before = tracker.totals()
        inner = GeminiClient(s.gemini_api_key, s.cleanup_model, tracker)
    client = CountingClient(inner)

    counter = _FaithfulnessCounter()
    plog = logging.getLogger("rambler.processor")
    plog.addHandler(counter)
    sem = asyncio.Semaphore(concurrency)

    async def guarded(c):
        async with sem:
            return await run_case(c, client, timeout_s)

    try:
        results = await asyncio.gather(*(guarded(c) for c in cases))
    finally:
        plog.removeHandler(counter)

    counted = [r for r in results if not r["known_failure"]]
    by_cat: dict[str, dict] = {}
    for r in counted:
        d = by_cat.setdefault(r["category"], {"passed": 0, "total": 0})
        d["total"] += 1; d["passed"] += r["passed"]
    cmd = [r for r in counted if r["category"] in COMMAND_CATEGORIES]
    summary = {
        "overall": sum(r["passed"] for r in counted) / len(counted) if counted else 0.0,
        "by_category": {k: v["passed"] / v["total"] for k, v in by_cat.items()},
        "counts": by_cat,
        "command_precision": sum(r["passed"] for r in cmd) / len(cmd) if cmd else 1.0,
        "faithfulness_failure_rate": counter.count / client.calls if client.calls else 0.0,
        "llm_calls": client.calls,
        "failures": [r for r in counted if not r["passed"]],
        "known_failures": [r for r in results if r["known_failure"]],
        "skipped": skipped,
    }
    if tracker:
        after = tracker.totals()
        summary["usage"] = {k: round(after[k] - before[k], 6) for k in ("calls", "in", "out", "usd")}
    return summary


def run_eval(**kw) -> dict:
    return asyncio.run(arun_eval(**kw))


# ---- CLI --------------------------------------------------------------------------
def report(s: dict, show_all: bool) -> None:
    print(f"\n{'category':<22}{'pass':>10}")
    for cat, rate in sorted(s["by_category"].items()):
        c = s["counts"][cat]
        print(f"{cat:<22}{c['passed']:>5}/{c['total']:<4} {rate:6.0%}")
    print(f"\noverall {s['overall']:.1%} | command precision {s['command_precision']:.1%} (target >= 97%) | "
          f"faithfulness failures {s['faithfulness_failure_rate']:.1%} of {s['llm_calls']} LLM calls (target <= 2%)")
    if "usage" in s:
        print(f"usage this run: {s['usage']}")
    if s["skipped"]:
        print(f"skipped {len(s['skipped'])} cases that need the real model")
    for r in s["failures"]:
        print(f"\nFAIL {r['id']} [{r['category']}] {r['steps']}\n   got      {r['got']!r}\n   expected {r['expected']!r}")
    if s["known_failures"]:
        print(f"\nknown limitations ({len(s['known_failures'])}, not counted):")
        for r in s["known_failures"]:
            status = "now passes!" if r["passed"] else "fails"
            print(f" - {r['id']} {status}: {r['note']}" + ("" if r["passed"] else f"\n     got {r['got']!r}"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--category")
    ap.add_argument("--file", type=Path, default=GOLDEN)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--show-all", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.ERROR)
    s = run_eval(path=a.file, fake=a.fake, category=a.category, concurrency=a.concurrency)
    report(s, a.show_all)
    (Path(__file__).with_name("last_run.json")).write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
    return 1 if s["command_precision"] < 0.97 or s["faithfulness_failure_rate"] > 0.02 else 0


if __name__ == "__main__":
    raise SystemExit(main())
