"""Every non-airline domain pack has requirements in the registry (gap review M14).

E-commerce had none. Airline requirements use functional areas (booking,
payment, ...) instead of a domain area, so it is checked by those areas.
"""

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
REGISTRY = REPO_ROOT / "requirements" / "registry.json"
AIRLINE_AREAS = {"search", "booking", "payment", "cancellation", "ancillaries"}


def _requirements():
    return json.loads(REGISTRY.read_text(encoding="utf-8"))["requirements"]


def _domain_packs():
    return sorted(p.name for p in (REPO_ROOT / "domains").iterdir() if (p / "domain_pack.py").is_file())


def test_every_domain_pack_has_requirements():
    areas = {r["area"] for r in _requirements()}
    packs = _domain_packs()
    assert "ecommerce" in packs
    missing = [p for p in packs if p != "airline" and p not in areas]
    assert not missing, f"no requirements for domain packs: {missing}"
    assert AIRLINE_AREAS <= areas


def test_ecommerce_requirements_follow_the_registry_conventions():
    ecommerce = [r for r in _requirements() if r["area"] == "ecommerce"]
    assert len(ecommerce) >= 10
    for req in ecommerce:
        assert req["id"].startswith("REQ-EC-"), req["id"]
        assert set(req) == {"id", "title", "risk", "area", "source"}, req["id"]
        for source in req["source"].split("; "):
            assert source.startswith("tests/domains/ecommerce/"), (req["id"], source)
            assert (REPO_ROOT / source).is_file(), (req["id"], source)
    assert {r["risk"] for r in ecommerce} >= {"HIGH", "MEDIUM", "LOW"}


def test_owner_review_of_every_requirement_is_recorded():
    # The registry has no per-entry status field, so the owner's review
    # (Dec 17 2026: all 61 entries kept) is recorded in the registry note
    # and the matrix note. Neither may still say the review is pending.
    note = json.loads(REGISTRY.read_text(encoding="utf-8"))["note"]
    matrix = (REPO_ROOT / "COVERAGE_MATRIX.md").read_text(encoding="utf-8")
    matrix_note = matrix.split("<!-- BEGIN GENERATED")[0]
    governance = (REPO_ROOT / "docs" / "GOVERNANCE.md").read_text(encoding="utf-8")
    for text in (note, matrix_note):
        assert "2026-12-17" in text and "kept all" in text, text
    assert "REQ-EC-" in matrix_note
    for text in (note, matrix_note, governance):
        lowered = text.lower()
        assert "review pending" not in lowered
        assert "pending owner review" not in lowered
        assert "await owner review" not in lowered
    assert "E-commerce has no entries yet" not in governance
