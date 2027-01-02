"""Traceability record and gate: requirement -> criteria -> tests -> results -> review.

A gate result of no blockers is evidence for a later step, not an approval to
merge or release. Missing, skipped or unmatched items always block.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from delivery.analysis import Analysis, classify
from delivery.frozen_tests import FrozenTests
from delivery.intake import valid_sha

PASSED = "passed"


@dataclass(frozen=True)
class Review:
    reviewer_id: str
    verdict: str  # "approve" or other
    head_sha: str


@dataclass(frozen=True)
class TraceInput:
    analysis: Analysis
    frozen: FrozenTests
    criterion_tests: Mapping[str, tuple[str, ...]]  # criterion id -> test ids
    test_results: Mapping[str, str]  # test id -> "passed" | "failed" | "skipped" | ...
    head_sha: str
    final_paths: tuple[str, ...]
    final_diff_lines: int
    analyst_id: str
    test_author_id: str
    developer_id: str
    review: Review | None
    owner_approved_head_sha: str | None = None
    # Only an independent trusted check may set this (see analysis.cosmetic_css_only).
    final_cosmetic_verified: bool = False


def gate(rec: TraceInput) -> tuple[str, ...]:
    """All reasons the record cannot proceed. Empty tuple means the record is complete."""
    blockers: list[str] = []
    a = rec.analysis
    if not valid_sha(rec.head_sha):
        blockers.append("head SHA is missing or not a full 40-character SHA")
    if a.blocking:
        blockers.append("requirement has unanswered blocking questions")
    if rec.frozen.analysis_digest != a.digest:
        blockers.append("frozen tests are bound to a different analysis")
    for cid, _text in a.criteria:
        tests = rec.criterion_tests.get(cid, ())
        if not tests:
            blockers.append(f"{cid} has no test")
            continue
        for tid in tests:
            status = rec.test_results.get(tid)
            if status != PASSED:
                blockers.append(f"{cid}: test {tid} is {status or 'not run'}, not passed")
    # Chain: requirement -> mapped tests -> frozen test sources. Every frozen file must be
    # covered by at least one mapped test id that starts with its path (pytest node id
    # "path::name", or "path" followed by a space or ">" for a Vitest title).
    mapped = {tid for tests in rec.criterion_tests.values() for tid in tests}
    for path, _digest in rec.frozen.files:
        if not any(tid == path or tid.startswith((f"{path}::", f"{path} ", f"{path}>")) for tid in mapped):
            blockers.append(f"frozen test file {path} has no mapped test result")
    for tid, status in rec.test_results.items():
        if status != PASSED:
            blockers.append(f"result for {tid} is {status}, not passed")
    known = {cid for cid, _ in a.criteria}
    for cid in rec.criterion_tests:
        if cid not in known:
            blockers.append(f"tests mapped to unknown criterion {cid}")
    roles = {"analyst": rec.analyst_id, "test author": rec.test_author_id, "developer": rec.developer_id}
    if any(not v for v in roles.values()):
        blockers.append("every role needs an identity")
    if len({v for v in roles.values() if v}) < len([v for v in roles.values() if v]):
        blockers.append("analyst, test author and developer must be different agents")
    if rec.review is None:
        blockers.append("no independent review")
    else:
        if rec.review.verdict != "approve":
            blockers.append("review did not approve")
        if not rec.review.reviewer_id or rec.review.reviewer_id in roles.values():
            blockers.append("reviewer is not independent of analyst, test author and developer")
        if not valid_sha(rec.review.head_sha) or rec.review.head_sha != rec.head_sha:
            blockers.append("review is for a different head SHA")
    final = classify(
        rec.final_paths, "", diff_lines=rec.final_diff_lines, cosmetic_verified=rec.final_cosmetic_verified
    )
    if final.tier > a.tier.tier:
        blockers.append(f"tier rose from {a.tier.tier} to {final.tier} after development: {'; '.join(final.reasons)}")
    effective = max(final.tier, a.tier.tier)
    if effective >= 3:
        blockers.append("tier 3: never automatic")
    elif effective == 2 and (not valid_sha(rec.head_sha) or rec.owner_approved_head_sha != rec.head_sha):
        blockers.append("tier 2 needs owner approval of this exact head SHA")
    return tuple(blockers)
