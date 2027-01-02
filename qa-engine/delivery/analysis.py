"""Requirement analysis: criteria IDs, scenarios and a deterministic risk tier.

Pure and offline. No model call, no network. The tier is computed from the
requirement's approved paths, its text and (later) the real diff, never from a
label or from text that claims a tier. This module grants no authority: a tier
0 or 1 result is an input to a separately activated policy, not a permission.
Unknown input fails toward the higher tier.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Iterable

from autonomous.unattended_policy import PRESENTATION_PATH, ROUTINE_PATHS
from delivery.intake import Requirement

ANALYSIS_VERSION = "analysis-v1"
MAX_DIFF_LINES = 400  # ASSUMPTION: starting value, tune with pilot data.

# Tier 3: never automatic for an agent.
_TIER3_PATHS = (".env", "backend/vercel_migrate.py")
_TIER3_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
# Tier 2: owner approval. Prefix match on the repository path.
_TIER2_PREFIXES = (
    ".github/",
    ".qa/",
    ".agents/",
    ".claude/",
    "backend/migrations/",
    "backend/app/core/",
    "backend/app/db/",
    "backend/app/models/",
    "api/",
    "docker/",
    "scripts/",
    "qa-engine/",
    "ai-engine/",
    "requirements/",
    "backend/app/routers/qa/",
    "frontend/src/generated/",
)
_TIER2_FILES = frozenset(
    {
        "AGENTS.md",
        "CLAUDE.md",
        "QUALITY_GATE.md",
        "SYSTEM_CONTEXT.md",
        "SECURITY.md",
        "vercel.json",
        "render.yaml",
        "package.json",
        "package-lock.json",
        "frontend/package.json",
        "frontend/package-lock.json",
        "requirements.txt",
        "pytest.ini",
        "ruff.toml",
        "mypy.ini",
        "conftest.py",
        "backend/app/routers/health.py",
        "backend/app/routers/ai.py",
        "backend/app/routers/llm_eval.py",
        "backend/app/routers/quality_gate.py",
        "backend/app/routers/_domain_common.py",
    }
)
_TIER2_PATH_TERMS = (
    "auth",
    "login",
    "password",
    "payment",
    "refund",
    "billing",
    "secret",
    "credential",
    "security",
    "permission",
    "migration",
    "deploy",
    "governance",
    "policy",
    "workflow",
    "config",
    # personal-data and money-adjacent names, same spirit as delivery/external_scope.py
    "user",
    "passenger",
    "patient",
    "customer",
    "profile",
    "privacy",
    "ownership",
    "database",
    "ledger",
    "transfer",
    "fraud",
    "kyc",
    "aml",
    "dosage",
    "masking",
    # domains that hold money or health records: owner decides, whatever the wording
    "healthcare",
    "fintech",
)
# Generated from the tests by a trusted command; changes follow the tests it lists.
_TIER1_FILES = frozenset({"COVERAGE_MATRIX.md"})
# Tier 1: where a low-risk change may live. Anything else is unknown, so tier 2.
_TIER1_PREFIXES = (
    "frontend/src/",
    "tests/",
    "domains/",
    "backend/app/domains/",
    "backend/app/routers/",  # business routers; infrastructure ones are tier 2 above
    "backend/app/schemas/",
)
_TIER_TERMS = re.compile(
    r"\b(pay\w*|refund\w*|price\w*|charg\w*|invoice\w*|billing|money|card|"
    r"log[- ]?in|password\w*|auth\w*|permission\w*|roles?|admin\w*|token\w*|secret\w*|credential\w*|"
    r"personal data|pii|gdpr|dpdp|passport|email address\w*|phone number\w*|"
    r"delet\w+|drop|migrat\w*|schema|database\w*|db|sql\w*|table\w*|column\w*|security|csp|encrypt\w*|cost\w*|spend\w*|paid|"
    r"deploy\w*|workflow\w*|production|prod)\b",
    re.IGNORECASE,
)
_VAGUE = re.compile(
    r"\b(fast|quick\w*|user-friendly|appropriate\w*|etc|as needed|properly|good|better|nice|easy|easily|"
    r"should work|and so on|tbd|tba|somehow|reasonable|intuitive)\b",
    re.IGNORECASE,
)
_GWT = re.compile(r"^given\b.+\bwhen\b.+\bthen\b.+", re.IGNORECASE | re.DOTALL)
_NEGATIVE = re.compile(
    r"\b(not|no|never|without|reject\w*|invalid|empty|error\w*|den(?:y|ied|ies)|fail\w*|missing|"
    r"unauthori[sz]ed|forbidden|blocked?|cannot|can't|null|zero|over|under|limit\w*|maximum|minimum)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TierDecision:
    tier: int
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    criterion_id: str
    kind: str  # "positive" or "negative_or_edge"
    title: str


@dataclass(frozen=True)
class Analysis:
    requirement_digest: str
    issue_number: int
    criteria: tuple[tuple[str, str], ...]  # (criterion id, text)
    scenarios: tuple[Scenario, ...]
    tier: TierDecision
    questions: tuple[str, ...]  # must be answered by the owner when non-empty and blocking
    blocking: bool
    digest: str


def _norm(path: str) -> str:
    if not isinstance(path, str):
        return ""
    path = path.strip()
    return path[2:] if path.startswith("./") else path


def classify_paths(paths: Iterable[str], *, cosmetic_verified: bool = False) -> TierDecision:
    """Tier by path. Highest tier touched wins; an unknown path is tier 2."""
    found: list[tuple[int, str]] = []
    seen = False
    for raw in paths:
        seen = True
        path = _norm(raw)
        low = path.lower()
        if not path or ".." in path.split("/") or path.startswith("/"):
            found.append((2, f"invalid path {raw!r}"))
        elif path in _TIER3_PATHS or low.endswith(_TIER3_SUFFIXES) or low.rsplit("/", 1)[-1].startswith(".env"):
            found.append((3, f"never-automatic path {path}"))
        elif path in _TIER2_FILES or path.startswith(_TIER2_PREFIXES) or low.rsplit("/", 1)[-1] == "conftest.py":
            found.append((2, f"protected path {path}"))
        elif any(term in low for term in _TIER2_PATH_TERMS):
            found.append((2, f"sensitive path name {path}"))
        elif path in ROUTINE_PATHS and (path != PRESENTATION_PATH or cosmetic_verified):
            found.append((0, f"routine path {path}"))
        elif path.startswith(_TIER1_PREFIXES) or path in _TIER1_FILES:
            found.append((1, f"approved low-risk area {path}"))
        else:
            found.append((2, f"unknown path {path}"))
    if not seen:
        return TierDecision(2, ("no paths given",))
    tier = max(t for t, _ in found)
    return TierDecision(tier, tuple(sorted({r for t, r in found if t == tier})))


def classify(
    paths: Iterable[str],
    text: str = "",
    *,
    diff_lines: int | None = None,
    cosmetic_verified: bool = False,
) -> TierDecision:
    """Combine path, requirement-text and diff-size signals. Highest tier wins."""
    base = classify_paths(paths, cosmetic_verified=cosmetic_verified)
    tier, reasons = base.tier, list(base.reasons)
    hits = sorted({m.group(0).lower() for m in _TIER_TERMS.finditer(text or "")})
    if hits and tier < 2:
        tier = 2
        reasons = [f"sensitive wording: {', '.join(hits[:8])}"]
    elif hits and tier == 2:
        reasons.append(f"sensitive wording: {', '.join(hits[:8])}")
    if diff_lines is not None and (type(diff_lines) is not int or diff_lines < 0 or diff_lines > MAX_DIFF_LINES):
        if tier < 2:
            tier = 2
            reasons = []
        reasons.append(f"diff size not within {MAX_DIFF_LINES} lines")
    return TierDecision(tier, tuple(reasons))


def _digest(data: object) -> str:
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def analyse(requirement: Requirement, *, cosmetic_verified: bool = False) -> Analysis:
    """Turn an accepted requirement into criteria, scenarios, a tier and questions."""
    criteria = tuple((f"AC{i}", text) for i, text in enumerate(requirement.acceptance_criteria, 1))
    scenarios: list[Scenario] = []
    questions: list[str] = []
    blocking = False
    for cid, text in criteria:
        if _VAGUE.search(text):
            questions.append(f"{cid} is not measurable ({_VAGUE.search(text).group(0)!r}): state an observable result.")
            blocking = True
        if len(text) < 12:
            questions.append(f"{cid} is too short to test: state the condition and the expected result.")
            blocking = True
        if not _GWT.match(text):
            questions.append(f"{cid} is not in Given/When/Then form (advice, not blocking).")
        n = cid[2:]
        kind = "negative_or_edge" if _NEGATIVE.search(text) else "positive"
        scenarios.append(Scenario(f"SC{n}", cid, kind, text))
    if not any(s.kind == "negative_or_edge" for s in scenarios):
        questions.append("No negative or edge criterion: add one (invalid input, empty data, permission denied).")
    text_all = "\n".join(
        (requirement.problem, requirement.proposed_behavior, *requirement.acceptance_criteria, requirement.risks)
    )
    tier = classify(requirement.approved_paths, text_all, cosmetic_verified=cosmetic_verified)
    if blocking and tier.tier < 2:
        tier = TierDecision(2, ("unclear requirement", *tier.reasons))
    elif blocking:
        tier = TierDecision(tier.tier, (*tier.reasons, "unclear requirement"))
    body = {
        "version": ANALYSIS_VERSION,
        "requirement_digest": requirement.digest,
        "criteria": criteria,
        "scenarios": [(s.scenario_id, s.criterion_id, s.kind, s.title) for s in scenarios],
        "tier": [tier.tier, list(tier.reasons)],
        "questions": questions,
        "blocking": blocking,
    }
    return Analysis(
        requirement.digest,
        requirement.issue_number,
        criteria,
        tuple(scenarios),
        tier,
        tuple(questions),
        blocking,
        _digest(body),
    )
