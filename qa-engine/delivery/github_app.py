"""Build an exact-head/base draft PR request for a trusted external adapter.

No token retrieval, authentication, network writes, merge or deployment occurs
here. This only describes the authorized draft action; a separate integration
must authenticate a repo-scoped installation and recheck both refs immediately.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from delivery.intake import valid_repo, valid_sha


@dataclass(frozen=True)
class DraftPR:
    repository: str
    head: str
    expected_head_sha: str
    expected_base_sha: str
    title: str
    body: str


def draft_pr_request(pr: DraftPR, *, observed_base_sha: str, observed_head_sha: str) -> dict:
    if not valid_repo(pr.repository) or not re.fullmatch(
        r"agent/qa-engine-agent/[A-Za-z0-9][A-Za-z0-9-]{0,100}", pr.head
    ):
        raise ValueError("Draft PR target outside authorized scope")
    if (
        not valid_sha(pr.expected_base_sha)
        or not valid_sha(pr.expected_head_sha)
        or observed_base_sha != pr.expected_base_sha
        or observed_head_sha != pr.expected_head_sha
        or observed_base_sha == observed_head_sha
    ):
        raise ValueError("Ref lease failed")
    if not isinstance(pr.title, str) or not pr.title.strip() or len(pr.title) > 160:
        raise ValueError("Invalid PR title")
    if not isinstance(pr.body, str) or not pr.body.strip() or len(pr.body) > 16_000:
        raise ValueError("Invalid PR body")
    return {
        "base": "main",
        "head": pr.head,
        "title": pr.title,
        "body": pr.body,
        "draft": True,
        "maintainer_can_modify": False,
    }
