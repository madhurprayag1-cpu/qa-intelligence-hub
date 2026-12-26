"""Unit tests for Unified End-to-End Portfolio Demonstration Runner.

Verifies:
- All 7 QE modules execute synchronously and asynchronously without error.
- Returns PASSED status and 7/7 passed modules.
- Formatted output and CLI arguments work as expected.
"""

import pytest
from portfolio_demo import run_portfolio_demonstration, PortfolioDemoReport


@pytest.mark.anyio
async def test_run_portfolio_demonstration_success():
    """Verify that run_portfolio_demonstration completes with PASSED and all 7 modules pass."""
    report: PortfolioDemoReport = await run_portfolio_demonstration(verbose=False)

    assert report.overall_status == "PASSED"
    assert report.total_modules == 7
    assert report.passed_modules == 7
    assert report.failed_modules == 0
    assert report.total_duration_ms > 0

    expected_modules = {
        "M1_DOMAIN_REGISTRY",
        "M2_DATA_FACTORIES",
        "M3_DEFECT_ENGINEERING",
        "M4_RAG_PIPELINE",
        "M5_SPECIALIST_AGENTS",
        "M6_REGRESSION_SELECTOR",
        "M7_QUALITY_GATE",
    }
    actual_modules = {mod.module_id for mod in report.modules}
    assert actual_modules == expected_modules

    for mod in report.modules:
        assert mod.status == "PASSED"
        assert mod.elapsed_ms >= 0
        assert len(mod.summary) > 0


@pytest.mark.anyio
async def test_portfolio_demo_text_claims_only_a_local_run(capsys):
    """The demo runs in memory, so its text must not claim production or a no-edit extension path."""
    await run_portfolio_demonstration(verbose=True)
    out = capsys.readouterr().out
    assert "All 7 local demo modules passed (in memory, synthetic data)." in out
    assert "production-verified" not in out
    assert "zero core code" not in out


def test_portfolio_demo_cli_execution():
    """Verify that portfolio_demo CLI runs and exits with status code 0."""
    import subprocess
    import sys

    res = subprocess.run(
        [sys.executable, "qa-engine/portfolio_demo.py", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert res.returncode == 0
    assert '"overall_status": "PASSED"' in res.stdout
    assert '"passed_modules": 7' in res.stdout


@pytest.mark.anyio
async def test_demo_names_the_assistants_and_the_selector_for_what_they_are():
    report = await run_portfolio_demonstration(verbose=False)
    titles = {module.module_id: module.title for module in report.modules}
    text = " ".join(f"{module.title} {module.summary}" for module in report.modules)

    assert titles["M5_SPECIALIST_AGENTS"] == ("Rule-based QA assistants (RCA, locator suggestion, release summary)")
    assert "no model is called" in text
    for word in ("Specialist", "Self-Healing", "healing", "automated root cause", "Intelligent", "dynamically"):
        assert word not in text, word
