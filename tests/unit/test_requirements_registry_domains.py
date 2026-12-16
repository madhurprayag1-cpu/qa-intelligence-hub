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


def test_ecommerce_requirements_are_marked_for_owner_review():
    matrix = (REPO_ROOT / "COVERAGE_MATRIX.md").read_text(encoding="utf-8")
    note = matrix.split("<!-- BEGIN GENERATED")[0]
    assert "REQ-EC-" in note and "owner review" in note
