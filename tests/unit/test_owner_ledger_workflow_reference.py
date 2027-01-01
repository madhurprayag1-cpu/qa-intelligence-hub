"""Source-level safety controls for the test-only disposable ledger workflow."""

from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/owner-ledger-rehearsal.yml"


def test_ledger_workflow_is_path_filtered_public_standard_runner():
    text = WORKFLOW.read_text()
    assert "on:\n  pull_request:\n    paths:" in text
    assert "github.event.repository.private == false" in text
    assert "runs-on: ubuntu-24.04" in text
    assert "timeout-minutes: 8" in text
    assert "pull_request_target:" not in text
    assert "push:" not in text
    assert "workflow_dispatch:" not in text


def test_ledger_workflow_has_no_external_privileges_or_protected_environment():
    text = WORKFLOW.read_text()
    assert "permissions:\n  contents: read\n" in text
    assert text.count("permissions:") == 1
    assert "persist-credentials: false" in text
    for forbidden in ("secrets.", "environment:", "services:", "container:", "sudo ", "id-token:", "contents: write"):
        assert forbidden not in text
    assert "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1" in text
    assert "actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0" in text


def test_ledger_workflow_invokes_only_private_socket_harness_with_clean_env():
    text = WORKFLOW.read_text()
    assert "env -i PATH=/usr/bin LC_ALL=C HOME=" in text
    assert "scripts/rehearse_owner_ledger_postgres.py --postgres-bin /usr/lib/postgresql/16/bin" in text
    assert "DATABASE_URL" not in text
    assert "alembic " not in text
    assert "systemctl " not in text
    assert "continue-on-error:" not in text
