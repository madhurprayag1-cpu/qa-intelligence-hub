"""Authorization HTTP observer: oracle expansion and verdict logic (no server needed).

The observer re-reads the policy as text, so these tests pin that it agrees with
the repo's own matrix policy and that its verdict function rejects wrong outcomes.
"""

from pathlib import Path

import pytest

import authz_http_observer as obs
from tests.security.authz_matrix_policy import POLICY
from tests.security.authz_matrix_policy import expected_allowed as repo_expected
from tests.security.authz_matrix_policy import identities as repo_identities

ROOT = Path(__file__).resolve().parents[2]
RULES = obs.parse_policy(
    (ROOT / "tests/security/authz_matrix_policy.py").read_text(encoding="utf-8"),
    (ROOT / "docs/SECURITY_ENDPOINT_INVENTORY.md").read_text(encoding="utf-8"),
)


def test_oracle_covers_every_policy_route_and_case():
    assert set(RULES) == set(POLICY)
    cases = obs.expand_cases(RULES)
    assert len(cases) == len(set(cases))
    assert len(cases) == sum(len(repo_identities(m, POLICY[k])) for m in ("edge", "app") for k in POLICY)


def test_text_oracle_agrees_with_repo_policy_for_every_case():
    for mode, key, ident in obs.expand_cases(RULES):
        assert obs.expected_allowed(RULES, mode, key, ident) == repo_expected(mode, POLICY[key], ident), (
            mode,
            key,
            ident,
        )


def test_policy_and_inventory_disagreement_is_rejected():
    policy = (ROOT / "tests/security/authz_matrix_policy.py").read_text(encoding="utf-8")
    inventory = (ROOT / "docs/SECURITY_ENDPOINT_INVENTORY.md").read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        obs.parse_policy(
            policy, inventory.replace("| `/health` | Public read-only |", "| `/health` | Privileged / disabled |", 1)
        )


@pytest.mark.parametrize(
    "mode, kind, expected, status, body, passes",
    [
        ("app", "roles", False, 403, {}, True),
        ("app", "roles", False, 200, {}, False),  # expected denied but allowed
        ("app", "roles", True, 403, {}, False),  # expected allowed but denied
        ("app", "roles", True, 422, {}, True),
        ("app", "roles", True, 500, {}, False),  # allowed call crashed
        ("app", "roles", True, 429, {}, False),
        ("app", "roles", True, 405, {}, False),
        ("app", "owner", True, 201, {}, True),
        ("app", "owner", True, 422, {}, False),  # owner/admin call must succeed
        ("app", "owner", False, 404, {}, True),  # hiding a record is a denial
        ("edge", "public", False, 404, {"detail": "Not found"}, True),
        ("edge", "public", False, 404, {"detail": "other"}, False),  # arbitrary 404 is not a denial
    ],
)
def test_verdict_rejects_wrong_outcomes(mode, kind, expected, status, body, passes):
    assert obs.judge(mode, kind, expected, status, body)["pass_"] is passes
