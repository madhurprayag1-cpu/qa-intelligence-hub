# Domain Pack Extension Guide: Adding New Industry Domains

> **Core Portfolio Principle**:  
> *"Build the QA platform once. Plug in the domain. Reuse the engineering."*

Instead of a separate test framework per industry, the five domain packs (Airline, Healthcare, FinTech, E-Commerce, Telecom) share one harness: the same pack contract, registry, test tooling, RAG pipeline and quality gate. Business rules, synthetic data and knowledge texts stay in the pack.

**Adding a pack needs small edits in core files.** There is no auto-discovery: a folder copied into `domains/` is not registered until the lists in section 3 name it.

For the step-by-step checklist of every place a new domain touches, taken from the current code (Telecom is the reference pack; the worked example is an "insurance" pack), see [FDE_ONBOARD_A_DOMAIN.md](FDE_ONBOARD_A_DOMAIN.md).

---

## 1. Architectural Model: Platform Core vs. Domain Packs

| Shared harness | Where |
|---|---|
| Domain registry and pack contract | `qa-engine/domain_registry.py` |
| Playwright base page | `tests/ui/core/BasePage.ts` |
| Synthetic data primitives | `qa-engine/base_factories.py` |
| RAG pipeline with a domain filter | `ai-engine/rag.py` |
| AI provider interface (mock, Gemini, Claude, OpenAI) | `backend/app/core/ai_provider.py` |
| Release quality gate | `qa-engine/quality_gate.py`, `qa-engine/cli_gate.py` |
| Regression selector | `qa-engine/regression_selector.py` |
| In-process benchmark | `qa-engine/load_generator.py` |
| Rule-based QA assistants (no model is called) | `ai-engine/agents.py` |
| Request ID and timing | `backend/app/core/observability.py` |

| Domain pack | Main topics |
|---|---|
| `domains/airline` | Flight search, booking, payment and 3DS, seat inventory |
| `domains/healthcare` | Patients in FHIR style, dosage, appointments, masking |
| `domains/fintech` | Accounts and transfers, KYC tiers, fraud rules, exchange |
| `domains/ecommerce` | Catalog, cart, order states, refunds |
| `domains/telecom` | Plans, SIM swap, usage rating, roaming |

---

## 2. What a New Domain Reuses

Once a pack is registered, these work for it without a copy:
1. **Playwright base classes**: locators, waits and screenshots ([BasePage.ts](../tests/ui/core/BasePage.ts)).
2. **API and database test setup**: fixtures, test client and migrations.
3. **RAG pipeline**: chunking, similarity search, citations and refusal, filtered by domain ([rag.py](../ai-engine/rag.py)).
4. **Regression selector**: reads the pack's `regression_patterns`.
5. **Rule-based QA assistants, quality gate and in-process benchmark**: they take plain inputs and do not depend on a domain.
6. **CI and deployment**: the same GitHub Actions workflows, Docker Compose stack, Vercel project and Neon database.

The API routes, database tables and UI view of a new domain are new code.

---

## 3. What a New Domain Must Change

### Core files with a fixed list of domains

Checked by adding a copied pack: without the first edit the pack is not registered; without the second the app stops at startup with "QA_DOMAIN ... is not supported".

| File | Edit | Without it |
|---|---|---|
| `qa-engine/domain_registry.py` | Add the package name to the tuple in `DomainRegistry.auto_discover()` | The pack is never loaded |
| `backend/app/core/config.py` | Add the ID to `SUPPORTED_QA_DOMAINS` | The app does not start with `QA_DOMAIN=<id>`; `tests/unit/test_config_validation.py` fails because the two lists differ |
| `qa-engine/catalog_manager.py` | Domain list, ID prefixes and classification branches | Its tests are listed under `platform` |
| `qa-engine/ci_evidence_snapshot.py` | `_DOMAIN_KEYWORDS` | Its results are stored under `platform` |
| `qa-engine/evidence_engine.py` | JUnit and Playwright domain branches | Its results are stored under `platform` |
| `backend/app/core/evidence_explorer.py` | `domains` bucket | It is missing from the per-domain counts until it has stored results |

The API, database, security policy, Vercel routes, frontend and test files are in [FDE_ONBOARD_A_DOMAIN.md, section 3](FDE_ONBOARD_A_DOMAIN.md#3-checklist-every-place-a-new-domain-touches).

### Example: an "insurance" pack

The names below are an example; this pack does not exist in the repo. The onboarding page works the same example through to requirements and tests.

### Step 1: Create Domain Directory
```bash
mkdir -p domains/insurance
touch domains/insurance/__init__.py
```

### Step 2: Implement Domain Pack Definition (`domains/insurance/domain_pack.py`)
```python
from domain_registry import DomainCapability, DomainPack, domain_registry

insurance_domain_pack = DomainPack(
    domain_id="insurance",
    name="Insurance / Policy & Claims",
    version="1.0.0",
    description="Policy lifecycle and claim settlement against cover limits.",
    capabilities=[
        DomainCapability.API_TESTING,
        DomainCapability.DATABASE_TESTING,
        DomainCapability.RAG_AI,
        DomainCapability.DEFECT_INJECTION,
    ],
    rag_sources=["INSURANCE-CLAIMS-01"],
    defect_catalog={"DEF-IN-001": "Claim settlement ignores the policy cover limit."},
)

# Runs when auto_discover() imports this module, so the package name must be in its tuple.
domain_registry.register(insurance_domain_pack)
```

### Step 3: Implement Domain Data Factories (`domains/insurance/factories.py`)
Reuse core primitives from `base_factories.py`:
```python
from base_factories import IdentifierGenerator, PersonGenerator


class PolicyFactory:
    @classmethod
    def build_policy(cls, cover_limit: str = "1000.00"):
        person = PersonGenerator.generate()
        return {
            "policy_id": IdentifierGenerator.generate_reference("POL", 10),
            "holder": person.full_name,
            "email": person.email,
            "cover_limit": cover_limit,
        }
```

### Step 4: Implement Domain Regression Mappings (`domains/insurance/regression_map.py`)
```python
INSURANCE_REGRESSION_MAP = {
    "claims": {
        "patterns": ["insurance", "claim"],
        "tests": ["tests/domains/insurance/test_insurance_domain.py"],
        "tags": ["insurance"],
        "ui_specs": ["tests/ui/insurance_e2e.spec.ts"],
    },
}
```

### Step 5: Add Domain RAG Knowledge
Return the policy texts from a `rag_docs_provider` in `domains/insurance/knowledge.py` and pass it to the pack. `RAGPipeline.bootstrap_registered_domains()` then loads them, tagged with `domain="insurance"`. Precedent: [`domains/telecom/knowledge.py`](../domains/telecom/knowledge.py).

### Step 6: Create Domain UI Page Objects Extending `BasePage`
```typescript
import { Page, Locator } from "@playwright/test";
import { BasePage } from "../core/BasePage";

export class ClaimPage extends BasePage {
  readonly amountInput: Locator;
  readonly submitButton: Locator;

  constructor(page: Page) {
    super(page);
    this.amountInput = this.byTestId("claim-amount");
    this.submitButton = this.byTestId("submit-claim-btn");
  }

  async submitClaim(amount: string) {
    await this.fillField(this.amountInput, amount);
    await this.clickElement(this.submitButton);
  }
}
```

### Step 7: Select the Default Domain
After both core lists name the pack:
```bash
QA_DOMAIN=insurance PYTHONPATH=backend:qa-engine:ai-engine python -m pytest tests/domains -q
```
`QA_DOMAIN` is read at startup. To use another domain in one request, pass `domain` in that request.

---

## 4. Verification Checklist for New Domains

- [ ] `GET /qa/domain` lists the pack, and the app starts with `QA_DOMAIN=<id>`.
- [ ] Every core file in section 3 is edited; the pack's tests are counted under its own domain, not `platform`.
- [ ] Synthetic data only; no employer or customer data.
- [ ] RAG texts are tagged with `domain="<domain_id>"`, so a domain filter keeps them apart.
- [ ] UI page objects extend `tests/ui/core/BasePage.ts`.
- [ ] The full test suite passes, with no failed or skipped tests.
- [ ] New tables have an Alembic migration that is additive ([DEPLOYMENT.md, section 8](DEPLOYMENT.md#automated-database-migration-policy)).
