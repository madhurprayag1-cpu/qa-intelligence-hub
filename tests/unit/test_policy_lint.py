"""qa-engine/policy_lint.py checks docs/GOVERNANCE.md sections, not pointer stubs (P3-9)."""

import importlib.util
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("policy_lint", REPO_ROOT / "qa-engine" / "policy_lint.py")
policy_lint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(policy_lint)

STUBS = [
    "API_TESTING.md",
    "CODING_STANDARDS.md",
    "DEFINITION_OF_DONE.md",
    "EXECUTION_POLICY.md",
    "FAILURE_ANALYSIS.md",
    "LOCATOR_STRATEGY.md",
    "REPORTING.md",
    "REQUIREMENTS.md",
    "SECURITY_GUARDRAILS.md",
    "SELF_HEALING.md",
    "TEST_DATA.md",
    "TEST_STRATEGY.md",
]


def _copy_docs(tmp_path: Path) -> Path:
    for name in policy_lint.REQUIRED_FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / name, tmp_path / name)
    return tmp_path


def test_repository_passes_policy_lint(capsys):
    assert policy_lint.main() == 0
    assert "PASSED" in capsys.readouterr().out


def test_pointer_stubs_are_gone_and_not_required():
    for stub in STUBS:
        assert not (REPO_ROOT / stub).exists(), stub
        assert stub not in policy_lint.REQUIRED_FILES


def test_every_required_section_is_in_governance_doc():
    text = (REPO_ROOT / policy_lint.GOVERNANCE_DOC).read_text(encoding="utf-8")
    sections = policy_lint.h2_sections(text)
    for title in policy_lint.REQUIRED_SECTIONS:
        assert title in sections, title


def test_missing_section_fails(tmp_path):
    root = _copy_docs(tmp_path)
    doc = root / policy_lint.GOVERNANCE_DOC
    doc.write_text(
        doc.read_text(encoding="utf-8").replace("## Security guardrails", "## Security notes"), encoding="utf-8"
    )
    errors = policy_lint.check(root)
    assert errors == ["missing required section in docs/GOVERNANCE.md: Security guardrails"]
    assert policy_lint.main(root) == 1


def test_empty_section_fails(tmp_path):
    root = _copy_docs(tmp_path)
    doc = root / policy_lint.GOVERNANCE_DOC
    text = doc.read_text(encoding="utf-8")
    start = text.index("## Definition of done")
    end = text.index("## Governance implementation matrix")
    doc.write_text(text[:start] + "## Definition of done\n\nShort.\n\n" + text[end:], encoding="utf-8")
    assert policy_lint.check(root) == ["section is unexpectedly short in docs/GOVERNANCE.md: Definition of done"]


def test_heading_inside_code_fence_does_not_count(tmp_path):
    sections = policy_lint.h2_sections("# T\n\n```\n## Test strategy\n```\n\n## Other\nbody\n")
    assert "Test strategy" not in sections
    assert sections["Other"] == "body"


def test_missing_file_and_todo_marker_fail(tmp_path):
    root = _copy_docs(tmp_path)
    (root / "COVERAGE_MATRIX.md").unlink()
    agents = root / "AGENTS.md"
    agents.write_text(agents.read_text(encoding="utf-8") + "\nTODO: finish\n", encoding="utf-8")
    errors = policy_lint.check(root)
    assert "missing required policy: COVERAGE_MATRIX.md" in errors
    assert "unresolved TODO/TBD marker in policy: AGENTS.md" in errors
