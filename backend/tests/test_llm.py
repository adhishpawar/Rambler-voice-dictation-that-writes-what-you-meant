import pytest

from fakes import FakeClient
from rambler.llm import LLMError, LLMRouter, build_prompt
from rambler.ops import DeleteLastWord, InsertContent
from rambler.usage import UsageTracker


def test_prompt_contains_blocks():
    p = build_prompt("Hi.", "hi, there", [(2, 3)], "auto")
    assert "<buffer>Hi.</buffer>" in p and "<mode>auto</mode>" in p
    assert "hi⟦,⟧ there" in p


async def test_router_parses_ops():
    r = LLMRouter(FakeClient('{"ops":[{"op":"insert_content","text":"Hi."}]}'))
    assert await r.route("", "hi", [], "auto") == [InsertContent(text="Hi.")]


async def test_router_ignores_null_fields():
    r = LLMRouter(FakeClient('{"ops":[{"op":"delete_last_word","text":null,"anchor":null}]}'))
    assert await r.route("x", "delete last word", [], "auto") == [DeleteLastWord()]


@pytest.mark.parametrize("bad", ["not json", '{"nope":1}', '{"ops":[{"op":"replace"}]}', '{"ops":[{"op":"explode"}]}'])
async def test_router_invalid_raises(bad):
    with pytest.raises(LLMError):
        await LLMRouter(FakeClient(bad)).route("", "hi", [], "auto")


async def test_router_timeout_raises():
    with pytest.raises(LLMError):
        await LLMRouter(FakeClient("{}", delay=1), timeout_s=0.05).route("", "hi", [], "auto")


def test_usage_tracker(tmp_path):
    t = UsageTracker(tmp_path / "u.jsonl", {"m": {"in": 1.0, "out": 2.0}})
    t.record("m", 1000, 500); t.record("m", 0, 0, ok=False)
    tot = t.totals()
    assert tot["calls"] == 2 and tot["in"] == 1000 and tot["failures"] == 1
    assert tot["usd"] == pytest.approx(0.002)


def test_usage_prices_per_model_and_reprices_history(tmp_path):
    p = tmp_path / "u.jsonl"
    UsageTracker(p, {"x": {"in": 0.0, "out": 0.0}}).record("x", 1_000_000, 1_000_000)   # logged when free
    t = UsageTracker(p, {"x": {"in": 1.0, "out": 2.0}})                                  # now priced
    t.record("gemini-3.5-flash-lite", 1_000_000, 1_000_000)                              # built-in default price
    t.record("mystery-model", 5, 5)
    tot = t.totals()
    assert tot["by_model"]["x"]["usd"] == pytest.approx(3.0)
    assert tot["by_model"]["gemini-3.5-flash-lite"]["usd"] == pytest.approx(2.80)
    assert tot["unpriced_models"] == ["mystery-model"] and tot["usd"] == pytest.approx(5.8)
