"""GET /qa/llm-eval/latest: the committed live-LLM eval results, read-only (gap review S25).

Hermetic: the report and history fixtures are produced by the real runner
(ai-engine/run_live_llm_eval.py) with a stub provider, so a change to the
runner's file format breaks these tests instead of silently blanking the panel.
"""

import asyncio
import json
import shutil
from pathlib import Path

import pytest

import run_live_llm_eval as live
from app.core.ai_provider import AIProvider, MockAIProvider
from app.core.config import settings
from app.core.production_safety import ProductionSafetyMiddleware
from app.routers import llm_eval

REPO_ROOT = Path(__file__).resolve().parents[2]


class _StubProvider(AIProvider):
    """Answers with the offline mock model; no network, no key."""

    def __init__(self):
        self.delegate = MockAIProvider(model_name="stub")

    async def generate(self, prompt, system=None, temperature=0.0):
        return await self.delegate.generate(prompt, system=system, temperature=temperature)


@pytest.fixture
def qa_dir(tmp_path, monkeypatch):
    """A repo root holding only the real committed config, so no result file exists yet."""
    (tmp_path / ".qa").mkdir()
    shutil.copy(REPO_ROOT / llm_eval.CONFIG_FILE, tmp_path / llm_eval.CONFIG_FILE)
    monkeypatch.setattr(llm_eval, "REPO_ROOT", tmp_path)
    return tmp_path


@pytest.fixture(scope="module")
def runner_report(tmp_path_factory):
    config = json.loads(live.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config.update(min_seconds_between_calls={}, rate_limit_wait_seconds=0, judge={"enabled": False})
    path = tmp_path_factory.mktemp("cfg") / "live.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    settings_ = live.load_settings(path, {})
    return asyncio.run(live.run_live_eval(settings_, _StubProvider())), settings_


def _write(root, relative, data):
    (root / relative).write_text(json.dumps(data), encoding="utf-8")


def test_no_results_yet_returns_200_with_configured_thresholds(client, qa_dir):
    response = client.get("/qa/llm-eval/latest")

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "no_results"
    assert body["run"] is None and body["thresholds"] == [] and body["domains"] == [] and body["trend"] == []
    assert body["sources"] == {"config_file": ".qa/live-llm-eval.json", "report_file": None, "history_file": None}
    config = json.loads((qa_dir / llm_eval.CONFIG_FILE).read_text(encoding="utf-8"))
    assert body["configured"]["provider"] == config["default_provider"]
    assert body["configured"]["model"] == config["default_models"][config["default_provider"]]
    assert body["configured"]["budget_usd"] == config["budget_usd"]
    assert body["configured"]["min_case_pass_rate"] == config["thresholds"]["min_case_pass_rate"]
    assert body["configured"]["domain_thresholds"] == config["category_thresholds"]["domain"]


def test_missing_config_and_results_still_answer_200(client, tmp_path, monkeypatch):
    monkeypatch.setattr(llm_eval, "REPO_ROOT", tmp_path)

    response = client.get("/qa/llm-eval/latest")

    assert response.status_code == 200
    assert response.json()["state"] == "no_results"
    assert response.json()["configured"] is None


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", ""])
def test_unreadable_result_files_are_treated_as_missing(client, qa_dir, content):
    (qa_dir / llm_eval.REPORT_FILE).write_text(content, encoding="utf-8")
    (qa_dir / llm_eval.HISTORY_FILE).write_text(content, encoding="utf-8")

    response = client.get("/qa/llm-eval/latest")

    assert response.status_code == 200
    assert response.json()["state"] == "no_results"


def test_report_and_history_are_reported_as_written(client, qa_dir, runner_report):
    report, run_settings = runner_report
    history_path = qa_dir / llm_eval.HISTORY_FILE
    live.record_history(history_path, report, run_settings.history_max_runs)
    report = dict(report, trend=live.record_history(history_path, report, run_settings.history_max_runs))
    _write(qa_dir, llm_eval.REPORT_FILE, report)

    response = client.get("/qa/llm-eval/latest")

    assert response.status_code == 200
    body = response.json()
    assert body["state"] == "results" and body["thresholds_from"] == "report"
    assert body["sources"]["report_file"] == llm_eval.REPORT_FILE
    assert body["sources"]["history_file"] == llm_eval.HISTORY_FILE
    run, meta = body["run"], report["metadata"]
    assert run["status"] == report["status"]
    assert run["passed"] is (report["status"] == "passed")
    assert (run["provider"], run["model"]) == (report["provider"], report["model"])
    assert run["model_version_reported"] == meta["model_version_reported"]
    assert run["prompt_set_hash"] == meta["prompt_set_hash"] and run["prompt_set_hash"].startswith("sha256:")
    assert (run["run_id"], run["revision"], run["evaluated_at"]) == (
        meta["run_id"],
        meta["revision"],
        meta["evaluated_at"],
    )
    assert (run["evaluated_cases"], run["total_cases"], run["passed_cases"]) == (
        report["evaluated_cases"],
        report["total_cases"],
        report["passed_cases"],
    )
    overall = {t["name"]: t for t in body["thresholds"]}
    expected = {name: t for name, t in report["thresholds"].items() if ":" not in name}
    assert set(overall) == set(expected) and "case_pass_rate" in overall
    for name, t in expected.items():
        assert (overall[name]["threshold"], overall[name]["actual"], overall[name]["passed"]) == (
            t["threshold"],
            t["actual"],
            t["passed"],
        )
    domains = {d["name"]: d for d in body["domains"]}
    expected_domains = report["categories"]["domain"]
    assert {"airline", "fintech", "healthcare"} <= set(expected_domains)
    assert set(domains) == set(expected_domains)
    for name, c in expected_domains.items():
        d = domains[name]
        assert (d["cases"], d["passed_cases"], d["pass_rate"], d["threshold"], d["passed"]) == (
            c["cases"],
            c["passed"],
            c["pass_rate"],
            c["threshold"],
            c["passed_threshold"],
        )
    usage = report["usage"]
    assert body["usage"] == {
        "model_calls": usage["model_calls"],
        "input_tokens_est": usage["input_tokens_est"],
        "output_tokens_est": usage["output_tokens_est"],
        "cost_usd_est": usage["cost_usd_est"],
        "budget_usd": report["budget_usd"],
    }
    assert body["cost_is_estimate"] is True
    assert len(body["trend"]) == 2
    assert body["trend"][-1]["case_pass_rate"] == report["thresholds"]["case_pass_rate"]["actual"]
    assert body["trend"][-1]["cost_usd_est"] == usage["cost_usd_est"]


def test_history_only_uses_last_run_and_current_config_thresholds(client, qa_dir, runner_report):
    report, run_settings = runner_report
    history_path = qa_dir / llm_eval.HISTORY_FILE
    live.record_history(history_path, report, run_settings.history_max_runs)
    history = json.loads(history_path.read_text(encoding="utf-8"))
    older = dict(history["runs"][0], run_id="older", status="provider_error")
    history["runs"].insert(0, older)
    _write(qa_dir, llm_eval.HISTORY_FILE, history)

    body = client.get("/qa/llm-eval/latest").json()

    assert body["state"] == "results" and body["thresholds_from"] == "config"
    assert body["sources"]["report_file"] is None
    entry = history["runs"][-1]
    assert body["run"]["run_id"] == entry["run_id"] and body["run"]["status"] == entry["status"]
    assert [p["run_id"] for p in body["trend"]] == ["older", entry["run_id"]]
    assert body["trend"][0]["status"] == "provider_error"
    config = json.loads((qa_dir / llm_eval.CONFIG_FILE).read_text(encoding="utf-8"))
    domains = {d["name"]: d for d in body["domains"]}
    assert {"airline", "fintech", "healthcare"} <= set(domains)
    assert {name: d["pass_rate"] for name, d in domains.items()} == entry["domains"]
    for name, d in domains.items():
        limit = config["category_thresholds"]["domain"].get(name)
        assert d["threshold"] == limit
        assert d["passed"] == (None if limit is None else d["pass_rate"] >= limit)
    case_rate = next(t for t in body["thresholds"] if t["name"] == "case_pass_rate")
    assert case_rate["threshold"] == config["thresholds"]["min_case_pass_rate"]
    assert case_rate["actual"] == entry["scores"]["case_pass_rate"]
    assert body["usage"]["cost_usd_est"] == entry["cost_usd_est"]


def test_failure_reasons_case_details_and_answers_are_not_returned(client, qa_dir, runner_report):
    report, _ = runner_report
    leaked = "HTTP 500 from gemini (quota exceeded for project demo-1234)"
    _write(qa_dir, llm_eval.REPORT_FILE, dict(report, status="provider_error", reason=leaked))

    response = client.get("/qa/llm-eval/latest")

    body = response.json()
    assert body["run"]["status"] == "provider_error" and body["run"]["passed"] is False
    assert leaked not in response.text
    assert "cases" not in body and "reason" not in response.text
    for case in report["cases"]:
        assert case["id"] not in response.text


def test_skipped_report_has_no_pass_verdict(client, qa_dir):
    _write(
        qa_dir,
        llm_eval.REPORT_FILE,
        {
            "status": "skipped",
            "reason": "no key",
            "provider": "gemini",
            "model": "gemini-3.1-flash-lite",
            "budget_usd": 0.25,
            "metadata": {},
        },
    )

    body = client.get("/qa/llm-eval/latest").json()

    assert body["state"] == "results"
    assert body["run"]["status"] == "skipped" and body["run"]["passed"] is None
    assert body["usage"] is None and body["thresholds"] == [] and body["domains"] == []


def test_repository_files_are_served(client):
    """Against the real .qa folder: always 200, and the configured block mirrors the committed config."""
    response = client.get("/qa/llm-eval/latest")

    assert response.status_code == 200
    body = response.json()
    assert body["state"] in {"results", "no_results"}
    config = json.loads((REPO_ROOT / llm_eval.CONFIG_FILE).read_text(encoding="utf-8"))
    assert body["configured"]["domain_thresholds"] == config["category_thresholds"]["domain"]
    expected_state = (
        "results"
        if (REPO_ROOT / llm_eval.REPORT_FILE).exists() or (REPO_ROOT / llm_eval.HISTORY_FILE).exists()
        else "no_results"
    )
    assert body["state"] == expected_state


def test_public_read_is_allowed_in_production(client, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    ProductionSafetyMiddleware.reset_rate_limits()
    try:
        response = client.get("/qa/llm-eval/latest")
        head = client.head("/qa/llm-eval/latest")
    finally:
        ProductionSafetyMiddleware.reset_rate_limits()

    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert head.status_code in {200, 405}


def test_write_methods_are_not_served(client):
    assert client.post("/qa/llm-eval/latest").status_code == 405
