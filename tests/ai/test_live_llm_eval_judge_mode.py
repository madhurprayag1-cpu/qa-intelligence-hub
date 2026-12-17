"""LLM-judge call budget for the nightly live evaluation (ai-engine/run_live_llm_eval.py).

The nightly grades only the calibration items the deterministic scorers cannot
settle (judge mode "borderline", capped by judge.max_calls_nightly); the weekly run
grades the whole set ("full"). A judge call still rate-limited after the retries is
skipped and never fails the run. Hermetic: fake providers only, no real model.
"""

import json

import httpx
import pytest

import run_live_llm_eval as live
from app.core.ai_provider import AIProvider, AIResponse, MockAIProvider
from calibration_set import calibration_set
from llm_judge import FakeJudgeProvider, borderline_items, scorer_judges


def _no_network(request: httpx.Request) -> httpx.Response:
    return httpx.Response(403, json={"error": {"status": "PERMISSION_DENIED", "message": "network disabled in tests"}})


@pytest.fixture(autouse=True)
def _no_real_embedding_calls(monkeypatch):
    """main() builds real Gemini embeddings when GEMINI_API_KEY is set; keep every test offline.

    Each embedding call is refused (HTTP 403, not retried) and the run falls back to the
    mock embedder. The real path is tested in test_live_llm_eval_embeddings.py.
    """
    monkeypatch.setattr(live, "EMBEDDING_HTTP_TRANSPORT", httpx.MockTransport(_no_network))


FAKE_KEY = "test-key-not-a-secret"
# Today's borderline items in selection order: CAL-11 is the one the gated
# groundedness scorer gets wrong; the rest are where term_groundedness disagrees.
# CAL-24 (abstention) is settled since W22 LE1: term_groundedness now agrees with its label.
EXPECTED_BORDERLINE = ["CAL-11", "CAL-12", "CAL-16", "CAL-13", "CAL-17", "CAL-14", "CAL-18", "CAL-15"]


def _is_judge_prompt(prompt):
    return prompt.startswith("QUESTION:\n")


class OfflineProvider(AIProvider):
    """RAG prompts answered like MockAIProvider, judge prompts like FakeJudgeProvider."""

    def __init__(self, **_ignored):
        self.rag = MockAIProvider(model_name="offline-fake")
        self.judge = FakeJudgeProvider()

    async def generate(self, prompt, system=None, temperature=0.0):
        if _is_judge_prompt(prompt):
            return await self.judge.generate(prompt, system=system, temperature=temperature)
        return await self.rag.generate(prompt, system=system, temperature=temperature)


class JudgeRateLimited(OfflineProvider):
    """Answers the RAG cases; every judge call after the first `ok_judge_calls` gets HTTP 429."""

    def __init__(self, ok_judge_calls=0, as_text=False, **_ignored):
        super().__init__()
        self.ok_judge_calls = ok_judge_calls
        self.as_text = as_text
        self.judge_attempts = 0

    async def generate(self, prompt, system=None, temperature=0.0):
        if _is_judge_prompt(prompt):
            self.judge_attempts += 1
            if self.judge.calls >= self.ok_judge_calls:
                if self.as_text:  # Gemini turns HTTP errors into answer text
                    return AIResponse(text="[Gemini API Error 429]: RESOURCE_EXHAUSTED", model="x", provider="x")
                request = httpx.Request("POST", "https://provider.invalid/v1")
                raise httpx.HTTPStatusError(
                    "rate limited", request=request, response=httpx.Response(429, request=request)
                )
        return await super().generate(prompt, system=system, temperature=temperature)


def _config(tmp_path, **overrides):
    config = json.loads(live.DEFAULT_CONFIG.read_text())
    config.update(min_seconds_between_calls={}, rate_limit_wait_seconds=0)
    config.update(overrides)
    path = tmp_path / "live.json"
    path.write_text(json.dumps(config))
    return path


def _settings(tmp_path, judge_mode=None, **overrides):
    return live.load_settings(_config(tmp_path, **overrides), {}, judge_mode=judge_mode)


async def _eval_calls_without_judge(tmp_path):
    """Model calls the main evaluation makes on its own (some cases need no model call)."""
    report = await live.run_live_eval(_settings(tmp_path, judge_mode="off"), OfflineProvider())
    return report["usage"]["model_calls"]


# --- selection ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_borderline_selection_is_capped_deterministic_and_only_unsettled_items():
    items = calibration_set()
    first = [i.id for i in await borderline_items(items, max_items=5)]
    second = [i.id for i in await borderline_items(items, max_items=5)]
    assert first == second == EXPECTED_BORDERLINE[:5]
    assert [i.id for i in await borderline_items(items)] == EXPECTED_BORDERLINE
    assert await borderline_items(items, max_items=0) == []
    by_id = {i.id: i for i in items}
    for item_id in EXPECTED_BORDERLINE:
        verdicts = [(await j.judge(by_id[item_id])).verdict for j in scorer_judges()]
        assert any(v != by_id[item_id].label for v in verdicts), item_id
    # Settled items (every scorer agrees with the label) are never selected.
    settled = [i for i in items if i.id not in EXPECTED_BORDERLINE]
    assert await borderline_items(settled) == []


# --- modes in a run ----------------------------------------------------------------------


@pytest.mark.anyio
async def test_borderline_mode_judges_at_most_five_items(tmp_path):
    report = await live.run_live_eval(_settings(tmp_path), OfflineProvider())
    judge = report["judge_calibration"]
    assert report["status"] == "passed"
    assert judge["mode"] == "borderline" and judge["status"] == "completed"
    assert judge["items_judged"] == judge["model_calls"] == judge["total"] == 5
    assert judge["items_total"] == len(calibration_set()) and judge["items_skipped"] == 0
    assert judge["selected_ids"] == EXPECTED_BORDERLINE[:5] and judge["max_calls"] == 5
    # The fake judge reasons like the groundedness scorer, so it misses CAL-11 only.
    assert judge["agreed"] == 4 and judge["agreement"] == 0.8
    assert [d["id"] for d in judge["disagreements"]] == ["CAL-11"]
    assert report["usage"]["model_calls"] == await _eval_calls_without_judge(tmp_path) + 5


@pytest.mark.anyio
async def test_full_mode_judges_every_item(tmp_path):
    report = await live.run_live_eval(_settings(tmp_path, judge_mode="full"), OfflineProvider())
    judge = report["judge_calibration"]
    assert judge["mode"] == "full" and judge["max_calls"] is None
    assert judge["items_judged"] == judge["model_calls"] == len(calibration_set())
    assert report["usage"]["model_calls"] == await _eval_calls_without_judge(tmp_path) + len(calibration_set())


@pytest.mark.anyio
async def test_off_mode_makes_no_judge_call(tmp_path):
    settings = _settings(tmp_path, judge_mode="off")
    assert settings.judge_enabled is False and settings.judge_mode == "off"
    provider = OfflineProvider()
    report = await live.run_live_eval(settings, provider)
    assert provider.judge.calls == 0
    assert "judge_calibration" not in report
    assert report["status"] == "passed" and report["usage"]["model_calls"] > 0


@pytest.mark.anyio
async def test_no_borderline_items_means_zero_calls_and_is_not_a_failure(tmp_path, monkeypatch):
    settled = [i for i in calibration_set() if i.category == "verbatim"]
    monkeypatch.setattr(live, "calibration_set", lambda: list(settled))
    report = await live.run_live_eval(_settings(tmp_path), OfflineProvider())
    judge = report["judge_calibration"]
    assert report["status"] == "passed"
    assert judge["status"] == "no_borderline_items" and judge["model_calls"] == 0
    assert judge["items_judged"] == 0 and judge["agreement"] is None
    assert "0 of 5 items judged, no judge call made" in live.render_markdown(report)


# --- rate limits ------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("as_text", [False, True], ids=["http_429", "gemini_error_text_429"])
async def test_judge_429_after_retries_skips_items_and_keeps_the_run_status(tmp_path, as_text):
    settings = _settings(tmp_path, rate_limit_retries=2)
    provider = JudgeRateLimited(ok_judge_calls=2, as_text=as_text)
    report = await live.run_live_eval(settings, provider)
    judge = report["judge_calibration"]
    assert report["status"] == "passed", "a rate-limited judge must never fail the run"
    assert judge["status"] == "rate_limited"
    assert judge["items_judged"] == 2 and judge["model_calls"] == 2 and judge["items_skipped"] == 3
    assert judge["skipped"][0] == {"id": EXPECTED_BORDERLINE[2], "reason": "rate_limited"}
    assert {s["reason"] for s in judge["skipped"][1:]} == {"not_run_after_rate_limited"}
    # The pass stopped after the first exhausted call: 1 try + 2 retries, nothing more.
    assert provider.judge_attempts == 2 + 3
    # Skipped items are not disagreements; agreement covers the 2 judged items.
    assert judge["total"] == 2 and all(d["id"] in judge["selected_ids"][:2] for d in judge["disagreements"])
    markdown = live.render_markdown(report)
    assert "2 of 24 items judged" in markdown and "3 items skipped, not counted as disagreements" in markdown


@pytest.mark.anyio
async def test_first_judge_call_rate_limited_reports_zero_judged(tmp_path):
    report = await live.run_live_eval(_settings(tmp_path), JudgeRateLimited())
    judge = report["judge_calibration"]
    assert report["status"] == "passed"
    assert judge["status"] == "rate_limited" and judge["items_judged"] == 0 and judge["agreement"] is None
    assert "LLM judge (mode borderline): rate_limited" in live.render_markdown(report)


def test_main_exits_zero_when_only_the_judge_is_rate_limited(tmp_path, monkeypatch):
    monkeypatch.setitem(live.PROVIDER_CLASSES, "gemini", JudgeRateLimited)
    out = tmp_path / "report.json"
    code = live.main(["--config", str(_config(tmp_path)), "--output-json", str(out)], env={"GEMINI_API_KEY": FAKE_KEY})
    report = json.loads(out.read_text())
    assert code == 0 and report["status"] == "passed"
    assert report["judge_calibration"]["status"] == "rate_limited"
    assert FAKE_KEY not in out.read_text()


@pytest.mark.anyio
async def test_budgeted_provider_marks_exhausted_429_as_rate_limited(tmp_path):
    settings = _settings(tmp_path, rate_limit_retries=1)
    budgeted = live.BudgetedProvider(inner=JudgeRateLimited(), settings=settings)
    with pytest.raises(live.RateLimitedError) as caught:
        await budgeted.generate("QUESTION:\nq\n\nCONTEXT:\nc\n\nANSWER:\na\n\nVERDICT:")
    assert isinstance(caught.value, live.ProviderCallError) and "HTTP 429" in str(caught.value)

    class BadRequest(AIProvider):
        async def generate(self, prompt, system=None, temperature=0.0):
            return AIResponse(text="[Gemini API Error 400]: bad", model="x", provider="x")

    with pytest.raises(live.ProviderCallError) as caught:
        await live.BudgetedProvider(inner=BadRequest(), settings=settings).generate("q")
    assert not isinstance(caught.value, live.RateLimitedError)


# --- configuration and CLI ----------------------------------------------------------------


def test_repository_config_runs_borderline_with_five_calls_at_most():
    settings = live.load_settings(live.DEFAULT_CONFIG, {})
    assert settings.judge_enabled is True
    assert settings.judge_mode == "borderline" and settings.judge_max_calls == 5


@pytest.mark.parametrize(
    "judge, expected",
    [
        ({"enabled": True}, (True, "borderline", 5)),
        ({"enabled": False}, (False, "off", 5)),
        ({}, (False, "off", 5)),
        ({"enabled": True, "mode": "full"}, (True, "full", 5)),
        ({"enabled": True, "max_calls_nightly": 0}, (True, "borderline", 0)),
    ],
)
def test_judge_config_backward_compatible(tmp_path, judge, expected):
    settings = _settings(tmp_path, judge=judge)
    assert (settings.judge_enabled, settings.judge_mode, settings.judge_max_calls) == expected


@pytest.mark.parametrize(
    "judge",
    [
        {"enabled": "yes"},
        {"enabled": True, "mode": "sometimes"},
        {"enabled": True, "mode": "off"},
        {"enabled": True, "max_calls_nightly": -1},
        {"enabled": True, "max_calls_nightly": 2.5},
        {"enabled": True, "max_calls_nightly": True},
        [],
    ],
)
def test_invalid_judge_config_is_refused(tmp_path, judge):
    with pytest.raises(live.ConfigError):
        _settings(tmp_path, judge=judge)


@pytest.mark.parametrize(
    "config_judge, flag, expected",
    [
        ({"enabled": False}, "full", (True, "full")),
        ({"enabled": False}, "borderline", (True, "borderline")),
        ({"enabled": True, "mode": "full"}, "borderline", (True, "borderline")),
        ({"enabled": True}, "off", (False, "off")),
    ],
)
def test_cli_judge_mode_overrides_config(tmp_path, config_judge, flag, expected):
    settings = _settings(tmp_path, judge_mode=flag, judge=config_judge)
    assert (settings.judge_enabled, settings.judge_mode) == expected


def test_main_passes_judge_mode_flag(tmp_path, monkeypatch):
    monkeypatch.setitem(live.PROVIDER_CLASSES, "gemini", OfflineProvider)
    out = tmp_path / "report.json"
    code = live.main(
        ["--config", str(_config(tmp_path)), "--output-json", str(out), "--judge-mode", "full"],
        env={"GEMINI_API_KEY": FAKE_KEY},
    )
    assert code == 0
    assert json.loads(out.read_text())["judge_calibration"]["items_judged"] == len(calibration_set())
    with pytest.raises(SystemExit):
        live.main(["--config", str(_config(tmp_path)), "--judge-mode", "sometimes"], env={})


# --- report, history and workflow ---------------------------------------------------------


@pytest.mark.anyio
async def test_markdown_and_history_record_the_judge_mode(tmp_path):
    report = await live.run_live_eval(_settings(tmp_path), OfflineProvider())
    markdown = live.render_markdown(report)
    assert "mode borderline, 5 of 24 items judged" in markdown
    assert "not comparable with a full-pass agreement" in markdown
    entry = live.history_entry(report)
    assert entry["judge_mode"] == "borderline"
    assert (entry["judge_items_judged"], entry["judge_items_total"], entry["judge_model_calls"]) == (5, 24, 5)
    assert entry["judge_agreement"] == 0.8

    full = await live.run_live_eval(_settings(tmp_path, judge_mode="full"), OfflineProvider())
    full_entry = live.history_entry(full)
    assert full_entry["judge_mode"] == "full" and full_entry["judge_items_judged"] == 24
    assert "mode full, 24 of 24 items judged" in live.render_markdown(full)
    assert "not comparable" not in live.render_markdown(full)


def test_history_entry_without_judge_has_no_mode(tmp_path):
    report = {
        "status": "passed",
        "provider": "gemini",
        "model": "m",
        "metadata": {"run_id": "1", "revision": "abc", "evaluated_at": "2026-12-15T00:00:00+00:00"},
    }
    entry = live.history_entry(report)
    assert entry["judge_mode"] is None and entry["judge_agreement"] is None


def test_reports_from_before_judge_modes_still_render_as_full():
    old = {
        "status": "completed",
        "agreement": 0.9583,
        "agreed": 23,
        "total": 24,
        "unparseable": 0,
        "model_calls": 24,
        "cost_usd_est": 0.0012,
    }
    line = live.render_judge(old)
    assert "mode full, 24 of 24 items judged" in line and "agreement 0.9583 (23/24)" in line


def test_workflow_runs_borderline_daily_and_full_weekly():
    workflow = (live.ROOT / ".github" / "workflows" / "nightly-llm-eval.yml").read_text()
    assert 'cron: "43 3 * * 1-6"' in workflow and 'cron: "13 4 * * 0"' in workflow
    assert '"$SCHEDULE" = "13 4 * * 0"' in workflow and "judge_mode=full" in workflow
    assert "judge_mode=borderline" in workflow
    assert '--judge-mode "$judge_mode"' in workflow
    assert "judge_mode:" in workflow and "type: choice" in workflow
    # Untrusted dispatch input only reaches the script through env, validated by case.
    assert "${{ inputs.judge_mode }}" not in workflow.split("run: |", 1)[1]
    assert "vars.LIVE_LLM_EVAL_ENABLED == 'true'" in workflow


# --- PR 256 review: provider keys only on the default branch -----------------------------------

_DEFAULT_REF = "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)"
_NOT_DEFAULT_REF = "github.ref != format('refs/heads/{0}', github.event.repository.default_branch)"


def _workflow_jobs() -> dict[str, str]:
    """The text of each job under ``jobs:`` (keys at two-space indent), so a test can see per job."""
    lines = (live.ROOT / ".github" / "workflows" / "nightly-llm-eval.yml").read_text().splitlines()
    jobs: dict[str, list[str]] = {}
    current = None
    for line in lines[lines.index("jobs:") + 1 :]:
        if line.startswith("  ") and not line.startswith("   ") and line.rstrip().endswith(":"):
            current = line.strip()[:-1]
            jobs[current] = []
        elif current is not None:
            jobs[current].append(line)
    return {name: "\n".join(lines) for name, lines in jobs.items()}


def _job_if(job_text: str) -> str:
    """The job-level ``if:`` expression, folded to one line."""
    lines = job_text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith("    if:"))
    expression = []
    for line in lines[start + 1 :]:
        if not line.startswith("      "):
            break
        expression.append(line.strip())
    return " ".join(expression)


def test_only_the_default_branch_job_receives_provider_secrets():
    jobs = _workflow_jobs()
    secret_jobs = {name for name, text in jobs.items() if "secrets." in text}
    # The alert job only forwards the Slack webhook to the reusable alert workflow.
    assert secret_jobs == {"live-llm-eval", "alert"}
    assert "_API_KEY" not in jobs["alert"]
    live_if = _job_if(jobs["live-llm-eval"])
    # The default-branch condition is ANDed in front of both triggers, so no trigger can
    # run the secret-bearing job on another ref.
    assert live_if.startswith(_DEFAULT_REF + " && ("), live_if
    assert live_if.endswith("(github.event_name == 'workflow_dispatch' || vars.LIVE_LLM_EVAL_ENABLED == 'true')")
    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"):
        assert f"{key}: ${{{{ secrets.{key} }}}}" in jobs["live-llm-eval"]


def test_a_dispatch_from_another_branch_fails_with_a_notice_and_no_secrets():
    jobs = _workflow_jobs()
    refused = jobs["branch-dispatch-refused"]
    assert _job_if(refused) == f"github.event_name == 'workflow_dispatch' && {_NOT_DEFAULT_REF}"
    assert "secrets." not in refused and "uses:" not in refused, "no secret and no branch code"
    assert "::error title=Live LLM evaluation not run::" in refused and "exit 1" in refused
    # Untrusted values reach the shell through env, never as an expression in run.
    assert "${{" not in refused.split("run: |", 1)[1]


def test_the_schedule_still_needs_the_opt_in_and_alerts_stay_schedule_only():
    jobs = _workflow_jobs()
    assert "vars.LIVE_LLM_EVAL_ENABLED == 'true'" in _job_if(jobs["live-llm-eval"])
    alert_if = _job_if(jobs["alert"])
    assert "github.event_name == 'schedule'" in alert_if and "needs.live-llm-eval.result != 'skipped'" in alert_if
