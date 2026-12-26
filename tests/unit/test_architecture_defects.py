"""The defect lists and domain steps in the docs match the code.

docs/ARCHITECTURE.md has one table row per engineered defect switch, and the
demo tour in docs/DEPLOYMENT.md names the same switches per domain. Both must
equal the five defect registries. A switch marked "planned" in the docs must be
one that no router reads, and every other switch must be read by its router.
The two onboarding docs must name each core file that keeps its own domain list.
The chunk size in ARCHITECTURE.md must be the one the RAG pipeline uses.
"""

import re
from pathlib import Path
from typing import NamedTuple

import pytest

from app.domains.airline.defects import DEFECT_REGISTRY, DefectType
from domains.ecommerce.defects import ECOMMERCE_DEFECT_REGISTRY, EcommerceDefectType
from domains.fintech.defects import FINTECH_DEFECT_REGISTRY, FinTechDefectType
from domains.healthcare.defects import HEALTHCARE_DEFECT_REGISTRY, HealthcareDefectType
from domains.telecom.defects import TELECOM_DEFECT_REGISTRY, TelecomDefectType
from rag import RAGPipeline

REPO_ROOT = Path(__file__).resolve().parents[2]
ROUTERS = REPO_ROOT / "backend" / "app" / "routers"
ARCHITECTURE = "docs/ARCHITECTURE.md"
DEPLOYMENT = "docs/DEPLOYMENT.md"
NO_CODE = "none"

# Core files that hold their own list of domains, or a branch per domain.
CORE_DOMAIN_LISTS = (
    "qa-engine/domain_registry.py",
    "backend/app/core/config.py",
    "qa-engine/catalog_manager.py",
    "qa-engine/ci_evidence_snapshot.py",
    "qa-engine/evidence_engine.py",
    "backend/app/core/evidence_explorer.py",
)


# The telecom registry has a long description and no name, so the text of each
# table row is held here: (text in the docs, words of the registry description
# that it rests on). A changed row or a changed registry entry fails, and the
# text must then be compared with the telecom router again.
TELECOM_DESCRIPTIONS = {
    "DEF-TC-001": ("Two SIMs stay active after a SIM swap", "remain concurrently active"),
    "DEF-TC-002": (
        "Data overage is rounded up to whole gigabytes before pricing",
        "rounds fractional megabytes up to whole gigabytes prior to tariff multiplication",
    ),
    "DEF-TC-003": (
        "A roaming record is rated for a line that may not roam",
        "roaming_allowed=False instead of rejecting",
    ),
    "DEF-TC-004": (
        "The same usage record is billed twice",
        "same network usage record to be rated and billed multiple times",
    ),
    "DEF-TC-005": ("A cancelled or barred line goes back to active", "barred or cancelled subscribers to reactivate"),
    "DEF-TC-006": ("The subscriber answer exposes unmasked MSISDN and IMSI", "expose unmasked MSISDN, IMSI"),
}


class Defect(NamedTuple):
    switch: str
    code: str
    name: str


def _registry_defects() -> dict[str, list[Defect]]:
    """Switch, code and name of every defect, read from the registries."""
    return {
        "Airline": [Defect(key, NO_CODE, d.name) for key, d in DEFECT_REGISTRY.items()],
        "Healthcare": [Defect(key, d.code, d.name) for key, d in HEALTHCARE_DEFECT_REGISTRY.items()],
        "FinTech": [Defect(key, d.code, d.name) for key, d in FINTECH_DEFECT_REGISTRY.items()],
        "E-Commerce": [
            Defect(EcommerceDefectType(key).name, key, d.name) for key, d in ECOMMERCE_DEFECT_REGISTRY.items()
        ],
        "Telecom": [
            Defect(TelecomDefectType(key).name, key, TELECOM_DESCRIPTIONS[key][0]) for key in TELECOM_DEFECT_REGISTRY
        ],
    }


REGISTRY = _registry_defects()
ENUM_ROUTERS = {
    "Airline": (DefectType, ("bookings.py", "payments.py", "flight_search.py")),
    "Healthcare": (HealthcareDefectType, ("healthcare.py",)),
    "FinTech": (FinTechDefectType, ("fintech.py",)),
    "E-Commerce": (EcommerceDefectType, ("ecommerce.py",)),
    "Telecom": (TelecomDefectType, ("telecom.py",)),
}


def _read(rel: str) -> str:
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def _architecture_rows() -> dict[str, list[tuple[Defect, str]]]:
    """(defect, state) per domain from the table in ARCHITECTURE.md."""
    rows: dict[str, list[tuple[Defect, str]]] = {}
    for line in _read(ARCHITECTURE).splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 5 and cells[0] in REGISTRY:
            domain, switch, code, name, state = cells
            rows.setdefault(domain, []).append((Defect(switch.strip("`"), code.strip("`"), name), state))
    return rows


def _unread_switches() -> set[str]:
    """Switches that no line of their domain's routers refers to."""
    unread = set()
    for enum_type, files in ENUM_ROUTERS.values():
        source = "\n".join((ROUTERS / name).read_text(encoding="utf-8") for name in files)
        used = set(re.findall(rf"\b{enum_type.__name__}\.(\w+)", source))
        unread |= {member.name for member in enum_type if member.name not in used}
    return unread


@pytest.mark.parametrize("domain", sorted(REGISTRY))
def test_architecture_defects_equal_the_registry(domain):
    documented = [defect for defect, _ in _architecture_rows().get(domain, [])]
    assert documented == REGISTRY[domain]


def test_telecom_descriptions_rest_on_the_registry_text():
    assert set(TELECOM_DESCRIPTIONS) == set(TELECOM_DEFECT_REGISTRY)
    for code, (_, basis) in TELECOM_DESCRIPTIONS.items():
        assert basis in TELECOM_DEFECT_REGISTRY[code], code


@pytest.mark.parametrize("domain", sorted(REGISTRY))
def test_demo_tour_defects_equal_the_registry(domain):
    line = re.search(rf"^\s*- {re.escape(domain)}: (.*)$", _read(DEPLOYMENT), re.M)
    assert line, f"{DEPLOYMENT} has no defect line for {domain}"
    assert re.findall(r"`([A-Z_]+)`", line.group(1)) == [defect.switch for defect in REGISTRY[domain]]


def test_planned_switches_are_the_ones_no_router_reads():
    states = {defect.switch: state for rows in _architecture_rows().values() for defect, state in rows}
    assert set(states.values()) == {"works", "planned"}
    planned = {switch for switch, state in states.items() if state == "planned"}
    assert planned == _unread_switches()


@pytest.mark.parametrize("rel", [ARCHITECTURE, DEPLOYMENT])
def test_docs_state_how_many_switches_change_behaviour(rel):
    total = sum(len(defects) for defects in REGISTRY.values())
    working = total - len(_unread_switches())
    assert f"{working} of {total} switches change behaviour" in _read(rel)


@pytest.mark.parametrize("rel", ["docs/domain-extension-guide.md", "docs/FDE_ONBOARD_A_DOMAIN.md"])
@pytest.mark.parametrize("core_file", CORE_DOMAIN_LISTS)
def test_onboarding_docs_name_each_core_file_with_a_domain_list(rel, core_file):
    assert "telecom" in _read(core_file), f"{core_file} no longer names a domain; update the docs and this list"
    assert f"`{core_file}`" in _read(rel)


@pytest.mark.parametrize("fixed_list", ["frontend/src/qa/platform/QaCatalogTab.tsx", "qa-engine/portfolio_demo.py"])
def test_onboarding_checklist_names_the_display_lists(fixed_list):
    assert "telecom" in _read(fixed_list), f"{fixed_list} no longer names a domain; update the doc and this test"
    assert f"`{fixed_list}`" in _read("docs/FDE_ONBOARD_A_DOMAIN.md")


def test_architecture_chunk_size_is_the_one_the_pipeline_uses():
    chunker = RAGPipeline().chunker
    expected = f"windows of {chunker.chunk_size} words with {chunker.overlap} words of overlap"
    assert expected in _read(ARCHITECTURE)
