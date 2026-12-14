"""Expected authorization policy for every API route (gap review M6).

One row per HTTP operation. ``tests/security/test_authz_matrix.py`` calls each
route as each identity below and compares the answer with this table.

Two modes are checked:

* ``edge`` - the deployed public demo (ENVIRONMENT=production or Vercel
  preview/production). The policy is the one written in
  docs/SECURITY_ENDPOINT_INVENTORY.md and is decided by the inventory
  classification alone: public rows are open to everyone, the authenticated
  read needs a token, privileged rows answer 403 and sensitive reads answer
  404 for every identity, admin included.
* ``app`` - the application's own checks with the edge middleware switched
  off (a local, Docker or Render deploy; roadmap P1-6). Here the ``kind`` of
  the row decides:

  - PUBLIC: anyone, anonymous included.
  - AUTHENTICATED: any valid bearer token; anonymous is denied. Whether an
    operation should be limited to staff roles is not written down anywhere
    yet, so this table only asserts authentication for those rows.
  - ROLES: only the listed roles (admin always passes, as in require_roles).
  - OWNER: the record is created by the passenger demo user (id 101) before
    the call. Allowed: that owner, admin and the roles in ``staff``. Denied:
    anonymous, another passenger and every other role. ``staff`` is
    ("qa_engineer",) only for booking/payment reads, which
    tests/security/test_auth_rbac_idor.py documents as a support use case.

A case that the current app gets wrong is listed in KNOWN_GAPS with its
roadmap ID. Those cases run as ``test_authz_known_gap`` and PASS by asserting
the current (gap) behaviour exactly: the caller is NOT denied. The release
gate counts skipped/xfailed tests as not passed, so gaps are never xfail.
When a fix lands the call is denied, the known-gap case FAILS, and the fixer
must delete that KNOWN_GAPS entry (the matrix case then asserts the denial)
and lower EXPECTED_KNOWN_GAP_COUNTS.
"""
from __future__ import annotations

from dataclasses import dataclass

# Inventory classifications, spelled exactly as in the doc's table.
PUBLIC_READ = "Public read-only"
PUBLIC_ACTION = "Public action"
PUBLIC_DISABLED = "Public read-only / disabled"
AUTHENTICATED_READ = "Authenticated read"
PRIVILEGED = "Privileged / disabled"
SENSITIVE_READ = "Sensitive read / disabled"

# Application-level policy kinds.
PUBLIC = "public"
AUTHENTICATED = "authenticated"
ROLES = "roles"
OWNER = "owner"

ANONYMOUS = "anonymous"
OTHER_PASSENGER = "other_passenger"
# Roles defined in backend/app/core/auth.py (User.role / DEMO_USERS).
APP_ROLES = ("passenger", "qa_engineer", "release_manager", "admin")
# The passenger demo user (id 101) owns every record that OWNER rows act on.
RECORD_OWNER = "passenger"


@dataclass(frozen=True)
class Rule:
    inventory_class: str
    kind: str
    roles: tuple[str, ...] = ()  # ROLES: allowed roles besides admin
    staff: tuple[str, ...] = ()  # OWNER: non-owner roles allowed besides admin


def public(inventory_class: str) -> Rule:
    return Rule(inventory_class, PUBLIC)


def authenticated(inventory_class: str) -> Rule:
    return Rule(inventory_class, AUTHENTICATED)


def roles(inventory_class: str, *allowed: str) -> Rule:
    return Rule(inventory_class, ROLES, roles=allowed)


def owner(inventory_class: str, staff: tuple[str, ...] = ()) -> Rule:
    return Rule(inventory_class, OWNER, staff=staff)


POLICY: dict[str, Rule] = {
    "GET /health": public(PUBLIC_READ),
    "GET /health/ready": public(PUBLIC_READ),
    "POST /auth/login": public(PRIVILEGED),
    "GET /auth/demo-users": public(PUBLIC_DISABLED),
    "POST /auth/demo-session": public(PUBLIC_ACTION),
    "GET /auth/me": authenticated(AUTHENTICATED_READ),
    "GET /airlines": public(PUBLIC_READ),
    "GET /airports": public(PUBLIC_READ),
    "GET /flights/search": public(PUBLIC_READ),
    "GET /flights": public(PUBLIC_READ),
    "GET /search/flights": public(PUBLIC_READ),
    "GET /bookings/ancillaries/catalog": public(PUBLIC_READ),
    "POST /bookings": authenticated(PRIVILEGED),
    "GET /bookings/{booking_id}": owner(SENSITIVE_READ, staff=("qa_engineer",)),
    "GET /bookings/reference/{reference}": owner(SENSITIVE_READ, staff=("qa_engineer",)),
    "POST /bookings/{booking_id}/cancel": owner(PRIVILEGED),
    "POST /payments": owner(PRIVILEGED),
    "GET /payments/{booking_id}": owner(SENSITIVE_READ, staff=("qa_engineer",)),
    "GET /ai/providers": public(PUBLIC_READ),
    "POST /ai/evaluate/groundedness": public(PUBLIC_ACTION),
    "GET /ai/rag/knowledge": public(PUBLIC_READ),
    "POST /ai/rag/knowledge": authenticated(PRIVILEGED),
    "POST /ai/rag/query": public(PUBLIC_ACTION),
    "POST /ai/rca": public(PUBLIC_ACTION),
    "POST /ai/rca/remediate": authenticated(PRIVILEGED),
    "POST /ai/security/audit": authenticated(PRIVILEGED),
    "POST /ai/security/scan-suite": authenticated(PRIVILEGED),
    "GET /defects": public(PUBLIC_READ),
    "GET /defects/{defect_id}": public(PUBLIC_READ),
    "GET /quality-gate/policies": public(PUBLIC_READ),
    "POST /quality-gate/evaluate": authenticated(PRIVILEGED),
    "GET /quality-gate/runs": public(PUBLIC_READ),
    "GET /quality-gate/runs/{run_id}": public(PUBLIC_READ),
    "POST /quality-gate/override": roles(PRIVILEGED, "release_manager"),
    "GET /qa/layers": public(PUBLIC_READ),
    "POST /qa/regression/impact": public(PUBLIC_ACTION),
    "POST /qa/test-runner/execute": authenticated(PRIVILEGED),
    "POST /qa/requirements/analyze": authenticated(PRIVILEGED),
    "GET /qa/requirements/{requirement_id}": authenticated(SENSITIVE_READ),
    "POST /qa/requirements/{requirement_id}/engineering-plan": authenticated(PRIVILEGED),
    "GET /qa/requirements/{requirement_id}/test-plan": authenticated(SENSITIVE_READ),
    "POST /qa/production/observations": authenticated(PRIVILEGED),
    "GET /qa/production/incidents": authenticated(SENSITIVE_READ),
    "GET /qa/production/incidents/{incident_id}": authenticated(SENSITIVE_READ),
    "POST /qa/production/incidents/{incident_id}/resolve": authenticated(PRIVILEGED),
    "POST /qa/reporting/release-report": public(PUBLIC_ACTION),
    "POST /qa/self-heal/selector": public(PUBLIC_ACTION),
    "POST /qa/performance/stress-test": authenticated(PRIVILEGED),
    "GET /qa/runtime/metrics": authenticated(SENSITIVE_READ),
    "GET /qa/ai/providers/status": public(PUBLIC_READ),
    "GET /qa/domain": public(PUBLIC_READ),
    "POST /qa/domain/switch": authenticated(PRIVILEGED),
    "POST /qa/domain/reset": authenticated(PRIVILEGED),
    "GET /qa/catalog": public(PUBLIC_READ),
    "GET /qa/catalog/summary": public(PUBLIC_READ),
    "GET /qa/evidence/latest": public(PUBLIC_READ),
    "POST /qa/orchestrator/run": authenticated(PRIVILEGED),
    "GET /qa/capabilities": public(PUBLIC_READ),
    "GET /qa/capabilities/{capability_id}": public(PUBLIC_READ),
    "GET /qa/tests": public(PUBLIC_READ),
    "GET /qa/tests/{test_id}": public(PUBLIC_READ),
    "GET /qa/runs": public(PUBLIC_READ),
    "GET /qa/runs/{run_id}": public(PUBLIC_READ),
    "GET /qa/runs/{run_id}/tests": public(PUBLIC_READ),
    "GET /qa/release/serving-revision": public(PUBLIC_READ),
    "POST /healthcare/patients": authenticated(PRIVILEGED),
    "GET /healthcare/patients": authenticated(SENSITIVE_READ),
    "GET /healthcare/patients/{patient_id}": owner(SENSITIVE_READ),
    "GET /healthcare/practitioners": public(PUBLIC_READ),
    "POST /healthcare/observations": owner(PRIVILEGED),
    "GET /healthcare/observations": owner(SENSITIVE_READ),
    "POST /healthcare/appointments": owner(PRIVILEGED),
    "GET /healthcare/appointments": authenticated(SENSITIVE_READ),
    "POST /healthcare/dosage/calculate": public(PUBLIC_ACTION),
    "GET /healthcare/defects": public(PUBLIC_READ),
    "POST /fintech/accounts": authenticated(PRIVILEGED),
    "GET /fintech/accounts": authenticated(SENSITIVE_READ),
    "GET /fintech/accounts/{account_id}": owner(SENSITIVE_READ),
    "GET /fintech/transactions/{account_id}": owner(SENSITIVE_READ),
    "POST /fintech/transfers": owner(PRIVILEGED),
    "POST /fintech/transfers/swift": authenticated(PRIVILEGED),
    "POST /fintech/kyc/verify": public(PUBLIC_ACTION),
    "POST /fintech/fraud/evaluate": public(PUBLIC_ACTION),
    "POST /fintech/exchange/calculate": public(PUBLIC_ACTION),
    "GET /fintech/defects": public(PUBLIC_READ),
    "GET /ecommerce/products": public(PUBLIC_READ),
    "POST /ecommerce/products": authenticated(PRIVILEGED),
    "POST /ecommerce/cart/validate": public(PUBLIC_ACTION),
    "POST /ecommerce/checkout": authenticated(PRIVILEGED),
    "GET /ecommerce/orders": authenticated(SENSITIVE_READ),
    "GET /ecommerce/orders/{order_id}": owner(SENSITIVE_READ),
    "PUT /ecommerce/orders/{order_id}/status": owner(PRIVILEGED),
    "POST /ecommerce/refunds": owner(PRIVILEGED),
    "GET /ecommerce/defects": public(PUBLIC_READ),
    "POST /telecom/reset": authenticated(PRIVILEGED),
    "GET /telecom/plans": public(PUBLIC_READ),
    "POST /telecom/subscribers": authenticated(PRIVILEGED),
    "GET /telecom/subscribers/{msisdn}": owner(SENSITIVE_READ),
    "GET /telecom/subscribers/{msisdn}/cdrs": owner(SENSITIVE_READ),
    "POST /telecom/subscribers/{msisdn}/status": owner(PRIVILEGED),
    "POST /telecom/subscribers/{msisdn}/sim-swap": owner(PRIVILEGED),
    "POST /telecom/cdr/rate": owner(PRIVILEGED),
}


def identities(mode: str, rule: Rule) -> tuple[str, ...]:
    """Who calls the route. Another passenger only matters for owned records."""
    if mode == "app" and rule.kind == OWNER:
        return (ANONYMOUS, *APP_ROLES, OTHER_PASSENGER)
    return (ANONYMOUS, *APP_ROLES)


def expected_allowed(mode: str, rule: Rule, identity: str) -> bool:
    if mode == "edge":
        if rule.inventory_class in (PUBLIC_READ, PUBLIC_ACTION):
            return True
        if rule.inventory_class == AUTHENTICATED_READ:
            return identity != ANONYMOUS
        return False  # privileged -> 403, sensitive / disabled reads -> 404
    if rule.kind == PUBLIC:
        return True
    if identity == ANONYMOUS:
        return False
    if rule.kind == AUTHENTICATED:
        return True
    if rule.kind == ROLES:
        return identity == "admin" or identity in rule.roles
    if rule.kind == OWNER:
        return identity in (RECORD_OWNER, "admin", *rule.staff)
    raise ValueError(f"unknown policy kind {rule.kind!r}")


GAP_REASONS = {
    "P1-6": (
        "the app answers an anonymous caller; only the production edge "
        "middleware blocks it, so a non-Vercel deploy is open"
    ),
    "P1-2": "no ownership check: a caller who does not own the record can act on it",
}

# P1-6, kind 1: the route has no authentication dependency at all, so any
# anonymous caller reaches the handler unless the edge middleware is active.
_P1_6_NO_AUTH_DEPENDENCY = (
    "GET /qa/production/incidents",
    "GET /qa/production/incidents/{incident_id}",
    "GET /qa/requirements/{requirement_id}",
    "GET /qa/requirements/{requirement_id}/test-plan",
    "GET /qa/runtime/metrics",
    "POST /ai/rag/knowledge",
    "POST /ai/rca/remediate",
    "POST /ai/security/audit",
    "POST /ai/security/scan-suite",
    "POST /ecommerce/products",
    "POST /fintech/transfers/swift",
    "POST /qa/domain/reset",
    "POST /qa/domain/switch",
    "POST /qa/orchestrator/run",
    "POST /qa/performance/stress-test",
    "POST /qa/production/incidents/{incident_id}/resolve",
    "POST /qa/production/observations",
    "POST /qa/requirements/analyze",
    "POST /qa/requirements/{requirement_id}/engineering-plan",
    "POST /qa/test-runner/execute",
    "POST /quality-gate/evaluate",
    "POST /telecom/reset",
)

# P1-6, kind 2: the route uses get_current_domain_user, which outside
# production treats a caller with no token as the passenger demo user (id 101),
# who also owns the records these cases act on.
_P1_6_ANONYMOUS_BECOMES_DEMO_USER = (
    "GET /ecommerce/orders",
    "GET /ecommerce/orders/{order_id}",
    "GET /fintech/accounts",
    "GET /fintech/accounts/{account_id}",
    "GET /fintech/transactions/{account_id}",
    "GET /healthcare/appointments",
    "GET /healthcare/observations",
    "GET /healthcare/patients",
    "GET /healthcare/patients/{patient_id}",
    "GET /telecom/subscribers/{msisdn}",
    "GET /telecom/subscribers/{msisdn}/cdrs",
    "POST /ecommerce/checkout",
    "POST /ecommerce/refunds",
    "POST /fintech/accounts",
    "POST /fintech/transfers",
    "POST /healthcare/appointments",
    "POST /healthcare/observations",
    "POST /healthcare/patients",
    "POST /telecom/cdr/rate",
    "POST /telecom/subscribers",
    "POST /telecom/subscribers/{msisdn}/sim-swap",
    "POST /telecom/subscribers/{msisdn}/status",
    "PUT /ecommerce/orders/{order_id}/status",
)

# P1-2: a caller who does not own the record can act on it. Bookings and
# payments only stop the passenger role; the domain write handlers never
# compare the record's owner with the caller.
_P1_2_NON_OWNER_ALLOWED = {
    "GET /bookings/{booking_id}": ("release_manager",),
    "GET /bookings/reference/{reference}": ("release_manager",),
    "GET /payments/{booking_id}": ("release_manager",),
    "POST /bookings/{booking_id}/cancel": ("qa_engineer", "release_manager"),
    "POST /payments": ("qa_engineer", "release_manager"),
    "POST /fintech/transfers": ("qa_engineer", "release_manager", OTHER_PASSENGER),
    "POST /healthcare/observations": ("qa_engineer", "release_manager", OTHER_PASSENGER),
    "POST /healthcare/appointments": ("qa_engineer", "release_manager", OTHER_PASSENGER),
    "PUT /ecommerce/orders/{order_id}/status": ("qa_engineer", "release_manager", OTHER_PASSENGER),
    "POST /ecommerce/refunds": ("qa_engineer", "release_manager", OTHER_PASSENGER),
    "POST /telecom/subscribers/{msisdn}/status": ("qa_engineer", "release_manager", OTHER_PASSENGER),
    "POST /telecom/subscribers/{msisdn}/sim-swap": ("qa_engineer", "release_manager", OTHER_PASSENGER),
    "POST /telecom/cdr/rate": ("qa_engineer", "release_manager", OTHER_PASSENGER),
}

# (mode, "METHOD /path", identity) -> roadmap gap ID. Delete an entry when
# its fix lands (its known-gap case fails until you do).
KNOWN_GAPS: dict[tuple[str, str, str], str] = {
    **{
        ("app", key, ANONYMOUS): "P1-6"
        for key in _P1_6_NO_AUTH_DEPENDENCY + _P1_6_ANONYMOUS_BECOMES_DEMO_USER
    },
    **{
        ("app", key, identity): "P1-2"
        for key, callers in _P1_2_NON_OWNER_ALLOWED.items()
        for identity in callers
    },
}


# Pinned size of KNOWN_GAPS per roadmap item, so gaps cannot grow silently.
# Lower a number when you delete fixed entries; never raise it to add a gap
# without a roadmap item and review.
EXPECTED_KNOWN_GAP_COUNTS: dict[str, int] = {"P1-6": 45, "P1-2": 31}


def known_gap_id(mode: str, key: str, identity: str) -> str:
    """Stable, visible ID of one known gap, e.g. 'known_gap-P1-6|app|GET /x|anonymous'."""
    return f"known_gap-{KNOWN_GAPS[(mode, key, identity)]}|{mode}|{key}|{identity}"
