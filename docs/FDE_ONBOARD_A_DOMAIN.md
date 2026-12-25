# Onboarding a new client domain (FDE playbook)

A forward-deployed engineer (FDE) joins a client and has to get *their* business
under test quickly. In this repo a client's business is a **domain pack**. This
page lists, from the current code, every place a new domain has to be added,
and walks through a worked example.

Facts here come from the code on `main`. The Telecom pack is the reference
because it has every piece (models, defects, factories, knowledge, regression
map, router, migration, tests, requirements); every "precedent" points at it.
[domain-extension-guide.md](domain-extension-guide.md) owns domain extension
(see [GOVERNANCE.md, "Documentation governance"](GOVERNANCE.md#documentation-governance)) and explains
the idea; this page is the FDE walk-through: the concrete checklist, including
the places that still need a manual edit.

## 1. What a domain is in this repo

The contract is `DomainPack` in [`qa-engine/domain_registry.py`](../qa-engine/domain_registry.py):

| Field | What it holds | Telecom precedent |
|---|---|---|
| `domain_id`, `name`, `version`, `description` | Identity | `"telecom"` |
| `capabilities` | `DomainCapability` values (API, DB, contract, RAG, QA assistants, security, performance, quality gate, defect injection, UI) | 9 capabilities |
| `rag_sources` | Document IDs of the pack's knowledge corpus | 5 IDs, `TELECOM-*` |
| `defect_catalog` | `{defect_code: description}` | `TELECOM_DEFECT_REGISTRY`, `DEF-TC-001`..`006` |
| `regression_patterns` | file-pattern -> tests map for the regression selector | `TELECOM_REGRESSION_MAP` |
| `factories_provider` | callable returning synthetic data factories | `get_telecom_factories` |
| `rag_docs_provider` | callable returning knowledge documents | `get_telecom_rag_docs` |
| `metadata` | free-form (standards, protocols) | 3GPP / FCC CPNI / GSMA |

The registry (`domain_registry`, a module-level `DomainRegistry`) picks the
instance's default domain from the `QA_DOMAIN` environment variable, then the
default `airline`. There is no runtime switch: a caller that needs another
domain passes `domain` per request (for example on `/ai/rag/query` and
`/ai/rag/knowledge`). `GET /qa/domain` lists the registered packs.

## 2. Discovery: map the client to the contract

Before writing code, get these from the client (synthetic data only; see
[CONTRIBUTING.md](../CONTRIBUTING.md)):

1. **Entities and states** -> `domains/<id>/models.py` (Pydantic models, a state machine if records have a lifecycle).
2. **Business rules with money, safety or privacy impact** -> requirements (`REQ-<XX>-*`) with a risk level.
3. **Known failure modes** -> the defect catalog (`DEF-<XX>-NNN`), each reproducible through an `X-Simulate-Defect` header.
4. **Policy documents** -> the RAG corpus (`knowledge.py`), rewritten as synthetic text.
5. **Who may see what** -> the authorization policy rows (public, authenticated, owner-only).

## 3. Checklist: every place a new domain touches

Steps marked **manual edit** are places where the domain list is hard-coded
today; a new pack is not loaded, or is counted as `platform`, until it is
added there.

### 3.1 Domain pack (`domains/<id>/`)

| File | Content | Precedent |
|---|---|---|
| `models.py` | Pydantic models, validators, state machine, calculation engine | [`domains/telecom/models.py`](../domains/telecom/models.py) (`SubscriptionStateMachine`, `RatingEngine`) |
| `defects.py` | `str` Enum of defect codes + `<ID>_DEFECT_REGISTRY` dict | [`domains/telecom/defects.py`](../domains/telecom/defects.py) |
| `factories.py` | Deterministic synthetic data + `get_<id>_factories()` | [`domains/telecom/factories.py`](../domains/telecom/factories.py) |
| `knowledge.py` | `<ID>_KNOWLEDGE_DOCS` (each with `document_id`, `domain`, `title`, `text`, `metadata`) + `get_<id>_rag_docs()` | [`domains/telecom/knowledge.py`](../domains/telecom/knowledge.py) |
| `regression_map.py` | `{group: {patterns, tests, tags, ui_specs}}` | [`domains/telecom/regression_map.py`](../domains/telecom/regression_map.py) |
| `domain_pack.py` | Builds the `DomainPack` and calls `domain_registry.register(...)` | [`domains/telecom/domain_pack.py`](../domains/telecom/domain_pack.py) |
| `__init__.py` | Re-exports | [`domains/telecom/__init__.py`](../domains/telecom/__init__.py) |

### 3.2 Registry and settings (**manual edit**)

`DomainRegistry.auto_discover()` imports `domains.<pkg>.domain_pack` for a
fixed tuple: `("airline", "healthcare", "fintech", "ecommerce", "telecom")`.
Add the new package name there, or the pack never registers. A pack that fails
to import is skipped with a logged warning, so check registration with a test
(3.5), not by eye.

Also add the ID to `SUPPORTED_QA_DOMAINS` in `backend/app/core/config.py`.
Without it the app refuses to start with `QA_DOMAIN=<id>`, and
`tests/unit/test_config_validation.py` fails because the two lists differ.

Once registered, these pick the pack up with no further change:

- regression selection (`qa-engine/regression_selector.py` merges every pack's `regression_patterns`);
- RAG ingestion (`RAGPipeline.bootstrap_registered_domains()` in `ai-engine/rag.py` loads every pack's `rag_docs_provider`, tagged with `domain=<domain_id>`);
- `GET /qa/domain` and the per-request `domain` parameter on `/ai/rag/query` and `/ai/rag/knowledge`.

### 3.3 System under test (API, database, deployment)

| Where | What | Precedent |
|---|---|---|
| `backend/app/routers/<id>.py` | `APIRouter(prefix="/<id>")`, `get_current_domain_user` dependency, `X-Simulate-Defect` header on endpoints that carry a defect, a `/reset` for the hermetic store | [`backend/app/routers/telecom.py`](../backend/app/routers/telecom.py) (8 operations) |
| `backend/app/models/<id>.py` + `models/__init__.py` | SQLAlchemy tables | [`backend/app/models/telecom.py`](../backend/app/models/telecom.py) |
| `backend/migrations/versions/` | One Alembic migration for the new tables | `d4e5f6a7b8c9_add_multidomain_sut_tables.py` |
| `backend/app/main.py` | `app.include_router(<id>.router)` | `app.include_router(telecom.router)` |
| `backend/app/core/production_safety.py` | Add sensitive GET paths to `_SENSITIVE_GET_PATTERNS`. `X-Simulate-Defect` is already stripped in production (`_BLOCKED_HEADERS`) | `^/telecom/subscribers(?:/.*)?$` |
| `vercel.json` | A rewrite `/<id>(.*)` -> `/api/index.py` | `/telecom(.*)` |
| `docker/nginx.conf` | The `/<id>` prefix in the backend proxy rule (local Compose stack only) | |
| `.qa/openapi-baseline.json` | Regenerate (see `tests/contract/test_openapi_baseline.py`) | |

### 3.4 Defects

Each defect is a code in `defects.py`, a branch in the router that only runs
when `X-Simulate-Defect` names it, and a test that shows the normal path is
correct **and** the defect path is detectably wrong. Precedent:
`test_defect_def_tc_001_sim_swap_race_detected` asserts `twin_sim_active is
False` without the header and `True` with it.

### 3.5 Tests

| Test | Why it fails without your change | Precedent |
|---|---|---|
| `tests/domains/<id>/test_<id>_domain.py` | Models, factories, state machine, API, one test per defect, RAG docs, pack registration | [`tests/domains/telecom/test_telecom_domain.py`](../tests/domains/telecom/test_telecom_domain.py) |
| `tests/domains/test_domain_switching.py` | Add a `QA_DOMAIN=<id>` selection case and the regression-selector case | `test_telecom_selection_via_env` |
| `tests/security/authz_matrix_policy.py` | `test_every_app_route_has_a_policy_row` fails for any route without a row | `"GET /telecom/subscribers/{msisdn}": owner(SENSITIVE_READ)` |
| `docs/SECURITY_ENDPOINT_INVENTORY.md` | `test_policy_table_matches_security_inventory` compares it with the policy table | |
| `tests/api/test_route_coverage_<id>.py` | `tests/unit/test_route_inventory.py` fails for an OpenAPI operation no test calls | [`tests/api/test_route_coverage_telecom.py`](../tests/api/test_route_coverage_telecom.py) |
| `tests/ui/pages/<Id>Page.ts` + `tests/ui/<id>_e2e.spec.ts` | Browser flow; page objects extend `BasePage` | [`tests/ui/pages/TelecomPage.ts`](../tests/ui/pages/TelecomPage.ts) |
| `ai-engine/rag_dataset.py` | Benchmark questions with `domain="<id>"` and an expected citation | `expected_doc_citation="TELECOM-FUP-01"` |

Frontend: a view component in `frontend/src/components/`, the `SUTDomain`
union and `DOMAINS` list in `frontend/src/navigation.ts`, a domain tab in
`frontend/src/App.tsx` (precedent: `TelecomView.tsx`,
`data-testid="domain-select-telecom"`), and the domain filters in
`TestExplorerView.tsx` and `qa/platform/CatalogFilters.tsx`. The per-domain
count tiles are a fixed list in `frontend/src/qa/platform/QaCatalogTab.tsx`:
without a tile the domain's count is not shown.

### 3.6 Requirements and traceability

1. Add `REQ-<XX>-*` entries to [`requirements/registry.json`](../requirements/registry.json) with `risk` and `source` (Telecom has 12, `REQ-TC-PACK-001` .. `REQ-TC-RAG-001`).
2. Tag tests: `@pytest.mark.requirement("REQ-XX-...")` (Playwright: `tag: ["@REQ-XX-..."]`).
3. Regenerate the matrix: `python qa-engine/traceability.py --matrix COVERAGE_MATRIX.md --write`.
4. CI runs `traceability.py --require-executed --check --block-risk HIGH,CRITICAL`: a HIGH or CRITICAL requirement with no executed, passing test blocks the build.
5. Update the "Registry scope" line in [GOVERNANCE.md, "Requirements and traceability"](GOVERNANCE.md#requirements-and-traceability). (E-commerce is the precedent for a pack with no entries yet; it is listed as such.)

### 3.7 Evidence and catalogs (**manual edit**)

These classify results by substring and have a fixed domain list. Without an
edit, the new domain's tests are counted under `platform`:

| File | What to add |
|---|---|
| `qa-engine/catalog_manager.py` | `classify_pytest_test` branch, ID prefix (`"telecom": "TC"`), Playwright prefix, `by_domain` key; then regenerate `tests/catalog/master_catalog.json` with `python qa-engine/catalog_manager.py` |
| `qa-engine/ci_evidence_snapshot.py` | `_DOMAIN_KEYWORDS` entry |
| `qa-engine/evidence_engine.py` | JUnit and Playwright domain branches |
| `backend/app/core/evidence_explorer.py` | `domains` bucket |

The demo command `qa-engine/portfolio_demo.py` also has fixed domain lists and
defect counts (`EXPECTED_DEFECT_COUNTS`, `EXPECTED_TOTAL_DEFECTS` and the
sentences that name the domains). It still passes without an edit, but it does
not check or count the new pack.

## 4. Worked example: an "insurance" pack

Insurance is named in the registry docstring as a future domain; nothing below
exists in the repo yet. Prefix `IN`, defect codes `DEF-IN-NNN`.

**Discovery result (synthetic):** policies (`QUOTED -> ACTIVE -> LAPSED | CANCELLED`),
claims (`SUBMITTED -> APPROVED | REJECTED -> PAID`), one rule with money impact
("a claim above the policy's cover limit is capped at the limit"), one privacy
rule ("claim lookups mask the claimant's ID").

**`domains/insurance/defects.py`**

```python
from enum import Enum
from typing import Dict


class InsuranceDefectType(str, Enum):
    CLAIM_OVER_LIMIT_PAID = "DEF-IN-001"
    CLAIMANT_ID_UNMASKED = "DEF-IN-002"


INSURANCE_DEFECT_REGISTRY: Dict[str, str] = {
    InsuranceDefectType.CLAIM_OVER_LIMIT_PAID.value: ("DEF-IN-001: Claim settlement ignores the policy cover limit."),
    InsuranceDefectType.CLAIMANT_ID_UNMASKED.value: ("DEF-IN-002: Claim lookup returns the claimant ID unmasked."),
}
```

**`domains/insurance/domain_pack.py`** (same shape as Telecom's)

```python
from domain_registry import DomainCapability, DomainPack, domain_registry
from domains.insurance.defects import INSURANCE_DEFECT_REGISTRY
from domains.insurance.factories import get_insurance_factories
from domains.insurance.knowledge import get_insurance_rag_docs
from domains.insurance.regression_map import INSURANCE_REGRESSION_MAP

insurance_domain_pack = DomainPack(
    domain_id="insurance",
    name="Insurance / Policy & Claims",
    description="Policy lifecycle, claim submission and settlement against cover limits.",
    capabilities=[
        DomainCapability.API_TESTING,
        DomainCapability.DATABASE_TESTING,
        DomainCapability.RAG_AI,
        DomainCapability.QUALITY_GATE,
        DomainCapability.DEFECT_INJECTION,
    ],
    rag_sources=["INSURANCE-CLAIMS-01"],
    factories_provider=get_insurance_factories,
    rag_docs_provider=get_insurance_rag_docs,
    defect_catalog=INSURANCE_DEFECT_REGISTRY,
    regression_patterns=INSURANCE_REGRESSION_MAP,
)

domain_registry.register(insurance_domain_pack)
```

**Registry and settings:** add `"insurance"` to the tuple in
`DomainRegistry.auto_discover()` and to `SUPPORTED_QA_DOMAINS` in
`backend/app/core/config.py`.

**Router** `backend/app/routers/insurance.py`, settlement with its defect:

```python
@router.post("/claims/{claim_id}/settle")
def settle_claim(
    claim_id: str,
    current_user: User = Depends(get_current_domain_user),
    x_simulate_defect: Optional[str] = Header(default=None, alias="X-Simulate-Defect"),
):
    claim = _CLAIMS[claim_id]
    if x_simulate_defect == InsuranceDefectType.CLAIM_OVER_LIMIT_PAID.value:
        paid = claim.amount
    else:
        paid = min(claim.amount, claim.policy.cover_limit)
    ...
```

**Requirement** in `requirements/registry.json`:

```json
{"id": "REQ-IN-CLAIM-001", "title": "A claim above the cover limit is settled at the limit", "risk": "HIGH", "area": "insurance", "source": "tests/domains/insurance/test_insurance_domain.py"}
```

**Test** in `tests/domains/insurance/test_insurance_domain.py`:

```python
@pytest.mark.requirement("REQ-IN-CLAIM-001", "REQ-IN-DEFECT-001")
def test_defect_def_in_001_claim_over_limit_detected(client):
    claim_id = _create_claim(client, amount=1500.0, cover_limit=1000.0)

    normal = client.post(f"/insurance/claims/{claim_id}/settle")
    assert normal.json()["paid"] == 1000.0

    claim_id = _create_claim(client, amount=1500.0, cover_limit=1000.0)
    defect = client.post(
        f"/insurance/claims/{claim_id}/settle",
        headers={"X-Simulate-Defect": "DEF-IN-001"},
    )
    assert defect.json()["paid"] == 1500.0
```

Then, in order: model + migration, `main.py`, production-safety pattern,
`vercel.json` rewrite, authz policy rows + endpoint inventory, route-coverage
test, OpenAPI baseline, `domain_switching` case, RAG doc + benchmark question,
evidence classifiers (3.7), catalog and coverage-matrix regeneration, UI view
and Playwright spec.

## 5. Verify

Run from the repo root with `PYTHONPATH=backend:qa-engine:ai-engine` and a
migrated, seeded database (see [CONTRIBUTING.md](../CONTRIBUTING.md)):

```bash
python -m pytest tests/domains/insurance tests/domains/test_domain_switching.py -q
python -m pytest tests/security/test_authz_matrix.py tests/unit/test_route_inventory.py tests/contract -q
python qa-engine/traceability.py --matrix COVERAGE_MATRIX.md --check --block-risk HIGH,CRITICAL
python -m pytest -q   # full suite: 0 failed, 0 skipped, 0 xfailed
```

Done means: `GET /qa/domain` lists the pack, every new route has a policy row
and a calling test, every HIGH requirement has an executed passing test, every
defect has a normal-path and defect-path assertion, and the new tests appear
under the new domain (not `platform`) in `tests/catalog/master_catalog.json`
(their `domain` key and the `summary.by_domain` count; there are no per-domain files).

## 6. Known gaps in the extension path

- Registration, settings and evidence classification use hard-coded domain lists (3.2, 3.7), so a new pack always needs small core edits. Making `auto_discover` scan `domains/*/domain_pack.py`, and the classifiers read `domain_registry.list_domain_ids()`, would remove those edits.
- `auto_discover` skips a pack that fails to import; it shows up as a logged warning and a missing domain, not as a failed start.
