"""Print Gemini usage and cost from usage.jsonl.   python scripts/usage_report.py [--hours N]"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from rambler.config import get_settings  # noqa: E402
from rambler.usage import UsageTracker  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--hours", type=float, help="only the last N hours")
a = ap.parse_args()

s = get_settings()
t = UsageTracker(ROOT / s.usage_log, json.loads(s.prices_json) if s.prices_json else None)
tot = t.totals(since=time.time() - a.hours * 3600 if a.hours else None)

print(f"{'model':<30}{'calls':>6}{'input tok':>11}{'output tok':>11}{'audio s':>9}{'USD':>10}")
for model, m in sorted(tot["by_model"].items()):
    print(f"{model:<30}{m['calls']:>6}{m['in']:>11,}{m['out']:>11,}{m['audio_s']:>9.1f}{m['usd']:>10.4f}")
print(f"{'TOTAL':<30}{tot['calls']:>6}{tot['in']:>11,}{tot['out']:>11,}{tot['asr_audio_s']:>9.1f}{tot['usd']:>10.4f}")
if tot["unpriced_models"]:
    print("no price configured for:", ", ".join(tot["unpriced_models"]), "(counted as $0)")
print(tot["note"])
