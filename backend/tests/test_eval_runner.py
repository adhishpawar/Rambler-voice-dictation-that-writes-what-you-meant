import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_eval", Path(__file__).parents[2] / "eval" / "run_eval.py")
run_eval_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_eval_mod)


def write(tmp_path, rows):
    p = tmp_path / "g.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    return p


def test_fake_run_numbers(tmp_path):
    p = write(tmp_path, [
        {"id": "a", "category": "commands", "steps": ["one two", "delete last word"], "expected": "One"},
        {"id": "b", "category": "cleanup", "steps": ["um hello there"], "expected": "Hello there."},
        {"id": "c", "category": "commands", "steps": ["one"], "expected": "WRONG"},
        {"id": "d", "category": "cleanup", "steps": ["x"], "expected": "X.", "llm": True},
        {"id": "e", "category": "cleanup", "steps": ["x"], "expected": "nope", "known_failure": True, "note": "n"},
    ])
    s = run_eval_mod.run_eval(path=p, fake=True)
    assert s["by_category"] == {"commands": 0.5, "cleanup": 1.0}
    assert s["overall"] == 2 / 3 and s["command_precision"] == 0.5
    assert s["skipped"] == ["d"] and [r["id"] for r in s["known_failures"]] == ["e"]
    assert [r["id"] for r in s["failures"]] == ["c"]
    assert s["faithfulness_failure_rate"] == 0.0


def test_loose_matching():
    m = run_eval_mod.matches
    assert m("Sunday works!", "sunday works.", "loose") and not m("Sunday works!", "sunday works.", "exact")
    assert m("Hi\n", "Hi", "exact")


def test_golden_file_is_well_formed():
    rows = [json.loads(l) for l in (Path(__file__).parents[2] / "eval" / "golden.jsonl").read_text(encoding="utf-8").splitlines()]
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids))
    cats = {r["category"] for r in rows}
    assert cats == {"cleanup", "self_repair", "commands", "replace_grounding", "punctuation", "literal_words",
                    "reported_instruction", "injection", "questions", "chained"}
    for c in cats:
        assert sum(r["category"] == c for r in rows) >= 10
    assert {f"hc{i}" for i in (1, 2, 3, 4, 5, 7, 8, 9, 14, 15)} <= set(ids)
