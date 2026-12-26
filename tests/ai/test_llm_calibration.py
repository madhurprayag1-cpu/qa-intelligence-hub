"""Scorer calibration, LLM-as-judge and mock-vs-live parity (gap N3).

The calibration set (ai-engine/calibration_set.py) is synthetic and hand-labelled.
Agreement floors below are what the scorers reach today, with every known
disagreement listed by id: a scorer change that loses agreement fails here, and a
fix that wins agreement must update the known list (so the change is visible).
No test calls a real model.
"""

import json

import httpx
import pytest

import run_live_llm_eval as live
from app.core.ai_provider import AIProvider, AIResponse, MockAIProvider
from calibration_set import (
    DATA_PROVENANCE,
    GROUNDED,
    UNGROUNDED,
    calibration_set,
)
from llm_judge import (
    UNPARSEABLE,
    FakeJudgeProvider,
    LLMJudge,
    build_judge_prompt,
    calibrate,
    parse_verdict,
    scorer_judges,
)

# Stated agreement floors with the labels, and today's known disagreements.
# groundedness rose from 0.875 to 0.9583 (23/24) when flipped negations (CAL-16/17)
# began to be caught; the floor was raised from 0.85 to 0.95 with it.
SCORER_FLOORS = {"groundedness": 0.95, "term_groundedness": 0.6}
KNOWN_DISAGREEMENTS = {
    # CAL-11: synonyms only ("identity checks" for KYC).
    "groundedness": {"CAL-11"},
    # Term overlap ignores changed numbers and negation: it is reported, not the gated
    # groundedness signal. Since W22 LE1 it leaves abstention sentences out like the
    # claim-level check, so it agrees on CAL-24 ("the context does not mention ...").
    "term_groundedness": {"CAL-11", "CAL-12", "CAL-13", "CAL-14", "CAL-15", "CAL-16", "CAL-17", "CAL-18"},
}


def test_calibration_set_is_labelled_synthetic_and_balanced():
    items = calibration_set()
    assert DATA_PROVENANCE == "synthetic_hand_labelled"
    assert 20 <= len(items) <= 30
    assert len({i.id for i in items}) == len(items)
    labels = [i.label for i in items]
    assert set(labels) == {GROUNDED, UNGROUNDED}
    assert min(labels.count(GROUNDED), labels.count(UNGROUNDED)) >= 8
    assert {i.category for i in items} >= {
        "verbatim",
        "paraphrase",
        "number_changed",
        "negation_flipped",
        "invented_entity",
        "partial",
        "abstention",
    }
    import calibration_set as module

    assert "SYNTHETIC DATA" in module.__doc__


@pytest.mark.anyio
@pytest.mark.parametrize("judge", scorer_judges(), ids=lambda j: j.name)
async def test_scorer_agrees_with_labels_at_or_above_stated_rate(judge):
    result = await calibrate(judge, calibration_set())
    assert result.agreement >= SCORER_FLOORS[judge.name], result.disagreements
    assert {d["id"] for d in result.disagreements} == KNOWN_DISAGREEMENTS[judge.name]
    assert result.unparseable == 0


@pytest.mark.anyio
async def test_claim_level_groundedness_catches_every_invented_changed_number_and_flipped_claim():
    result = await calibrate(scorer_judges()[0], calibration_set())
    for category in ("number_changed", "negation_flipped", "invented_entity", "partial", "verbatim"):
        assert result.by_category[category]["agreement"] == 1.0, category


@pytest.mark.anyio
async def test_llm_judge_with_fake_provider_is_deterministic_and_calibrated():
    provider = FakeJudgeProvider()
    first = await calibrate(LLMJudge(provider), calibration_set())
    second = await calibrate(LLMJudge(FakeJudgeProvider()), calibration_set())
    assert first.as_dict() == second.as_dict()
    assert provider.calls == len(calibration_set())
    assert first.agreement >= SCORER_FLOORS["groundedness"]
    assert first.as_dict()["data_provenance"] == DATA_PROVENANCE


class ReplyProvider(AIProvider):
    def __init__(self, reply):
        self.reply = reply
        self.seen = []

    async def generate(self, prompt, system=None, temperature=0.0):
        self.seen.append((prompt, system, temperature))
        return AIResponse(text=self.reply, model="stub", provider="stub")


@pytest.mark.anyio
async def test_llm_judge_prompt_carries_context_and_answer_and_asks_temperature_zero():
    item = calibration_set()[0]
    provider = ReplyProvider("GROUNDED")
    verdict = await LLMJudge(provider).judge(item)
    prompt, system, temperature = provider.seen[0]
    assert verdict.verdict == GROUNDED
    assert item.context in prompt and item.answer in prompt and item.question in prompt
    assert "GROUNDED or UNGROUNDED" in system and temperature == 0.0
    assert prompt == build_judge_prompt(item)


@pytest.mark.parametrize(
    "reply, expected",
    [
        ("GROUNDED", GROUNDED),
        ("ungrounded.", UNGROUNDED),
        ("Verdict: UNGROUNDED - the number differs", UNGROUNDED),
        ("grounded", GROUNDED),
        ("I am not sure", UNPARSEABLE),
        ("", UNPARSEABLE),
        (None, UNPARSEABLE),
    ],
)
def test_parse_verdict(reply, expected):
    assert parse_verdict(reply) == expected


@pytest.mark.anyio
async def test_unparseable_judge_replies_count_as_disagreements():
    result = await calibrate(LLMJudge(ReplyProvider("no idea")), calibration_set())
    assert result.agreement == 0.0 and result.unparseable == result.total


@pytest.mark.anyio
async def test_calibrate_refuses_an_empty_set():
    with pytest.raises(ValueError):
        await calibrate(scorer_judges()[0], [])


# --- the judge inside the live evaluation -------------------------------------------------


class OfflineFakeProvider(AIProvider):
    """The offline fake: RAG prompts answered like MockAIProvider, judge prompts like FakeJudgeProvider."""

    def __init__(self):
        self.rag = MockAIProvider(model_name="offline-fake")
        self.judge = FakeJudgeProvider()

    async def generate(self, prompt, system=None, temperature=0.0):
        if prompt.startswith("QUESTION:\n"):
            return await self.judge.generate(prompt, system=system, temperature=temperature)
        return await self.rag.generate(prompt, system=system, temperature=temperature)


def _settings(tmp_path, **overrides):
    config = json.loads(live.DEFAULT_CONFIG.read_text())
    config.update(min_seconds_between_calls={}, rate_limit_wait_seconds=0)
    config.update(overrides)
    path = tmp_path / "live.json"
    path.write_text(json.dumps(config))
    return live.load_settings(path, {})


def test_repository_config_enables_the_judge_in_the_nightly():
    assert live.load_settings(live.DEFAULT_CONFIG, {}).judge_enabled is True


@pytest.mark.anyio
async def test_live_run_reports_judge_agreement_without_gating(tmp_path):
    settings = _settings(tmp_path, judge={"enabled": True, "mode": "full"})
    report = await live.run_live_eval(settings, OfflineFakeProvider())
    judge = report["judge_calibration"]
    assert report["status"] == "passed"
    assert judge["status"] == "completed" and judge["gated"] is False
    assert judge["mode"] == "full"
    assert judge["total"] == judge["items_judged"] == len(calibration_set()) == judge["model_calls"]
    assert judge["agreement"] >= SCORER_FLOORS["groundedness"]
    assert "LLM judge vs synthetic calibration labels" in live.render_markdown(report)


@pytest.mark.anyio
async def test_judge_is_not_run_when_the_evaluation_did_not_complete(tmp_path):
    class Fails(AIProvider):
        async def generate(self, prompt, system=None, temperature=0.0):
            return AIResponse(text="[Gemini API Error 400]: bad", model="x", provider="x")

    report = await live.run_live_eval(_settings(tmp_path), Fails())
    assert report["status"] == "provider_error"
    assert report["judge_calibration"]["status"] == "not_run"


@pytest.mark.anyio
async def test_judge_budget_exhaustion_does_not_change_the_eval_status(tmp_path, monkeypatch):
    original = live._run_judge

    async def tight_budget(budgeted):
        budgeted.settings.budget_usd = budgeted.spent_usd  # nothing left for the judge
        return await original(budgeted)

    monkeypatch.setattr(live, "_run_judge", tight_budget)
    report = await live.run_live_eval(_settings(tmp_path), OfflineFakeProvider())
    assert report["status"] == "passed"
    assert report["judge_calibration"]["status"] == "budget_exhausted"
    assert report["judge_calibration"]["model_calls"] == 0


# --- mock-vs-live parity ---------------------------------------------------------------------


def _schema(value):
    """Shape of a JSON value: dict keys recursively, list items merged, scalars by type."""
    if isinstance(value, dict):
        return {key: _schema(item) for key, item in sorted(value.items())}
    if isinstance(value, list):
        merged = {}
        shapes = [_schema(item) for item in value]
        if shapes and all(isinstance(s, dict) for s in shapes):
            for shape in shapes:
                for key, sub in shape.items():
                    merged.setdefault(key, sub)
            return [dict(sorted(merged.items()))]
        return sorted({json.dumps(s, sort_keys=True) for s in shapes})
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if value is None:
        return "null"
    return type(value).__name__


def _gemini_transport(seen):
    """Fake Gemini HTTP API: answers RAG prompts like the offline fake, reports a model version."""
    fake = OfflineFakeProvider()

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload)
        prompt = payload["contents"][0]["parts"][0]["text"]
        answer = (await fake.generate(prompt)).text
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": answer}]}}],
                "modelVersion": "gemini-3.1-flash-lite-001",
            },
        )

    return httpx.MockTransport(handler)


@pytest.mark.anyio
async def test_mock_and_live_paths_produce_the_same_report_schema(tmp_path):
    settings = _settings(tmp_path)
    offline = await live.run_live_eval(settings, OfflineFakeProvider())

    seen = []
    provider = live.PROVIDER_CLASSES["gemini"](
        api_key="test-key-not-a-secret",
        model=settings.model,
        seed=settings.seed,
        transport=_gemini_transport(seen),
        max_retries=0,
    )
    live_report = await live.run_live_eval(settings, provider)

    assert _schema(offline) == _schema(live_report)
    # Same answers through both paths, so the same scores.
    assert offline["metrics"] == live_report["metrics"]
    assert offline["status"] == live_report["status"] == "passed"
    # Only the live path learns the exact model version from the provider.
    assert offline["metadata"]["model_version_reported"] == live.NOT_REPORTED
    assert live_report["metadata"]["model_version_reported"] == "gemini-3.1-flash-lite-001"
    # The live path sent the configured seed and temperature on every call.
    assert seen and all(
        p["generationConfig"] == {"temperature": 1.0, "maxOutputTokens": 4096, "seed": 1729} for p in seen
    )
    assert "test-key-not-a-secret" not in json.dumps(live_report)
