"""Read-only, immutable work packet for a trusted external coding worker.

A packet is not a credential or permission to merge, spend or deploy. Its
authority comes only from a verified owner-dispatched main workflow and a
fresh independently retrieved owner-authored issue at the same exact base.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any
from dataclasses import asdict

from delivery.domain_router import verify_routing
from delivery.github_app import REPOSITORY
from delivery.external_scope import EXTERNAL_SCOPE_VERSION, external_path_role, normalize_external_paths
from delivery.intake import Requirement, valid_sha


def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def external_task_packet(requirement: Requirement, approved_requirement_digest: str) -> dict[str, Any]:
    """Split exact approved paths by engineering owner, preserving domain context."""
    decision = requirement.routing_decision
    if (
        requirement.repository != REPOSITORY
        or requirement.scope_version != EXTERNAL_SCOPE_VERSION
        or decision is None
        or not verify_routing(requirement.problem, decision)
        or not valid_sha(requirement.base_sha)
        or requirement.risks.strip().rstrip(".").casefold() != "none"
        or not isinstance(approved_requirement_digest, str)
        or len(approved_requirement_digest) != 64
        or approved_requirement_digest != requirement.digest
    ):
        raise ValueError("Verified routing and exact low-risk owner-approved requirement required")
    groups: dict[tuple[str, str], list[str]] = {}
    for path in normalize_external_paths(requirement.approved_paths, decision):
        domain, role = external_path_role(path, decision)
        groups.setdefault((domain, role), []).append(path)
    tasks = []
    for (domain, role), paths in sorted(groups.items()):
        task = {
            "role": role,
            "approved_paths": paths,
            "domains": [domain],
            "requirement_digest": requirement.digest,
            "base_sha": requirement.base_sha,
        }
        task_id = _hash(task)
        tasks.append(
            {
                **task,
                "task_id": task_id,
                "branch": f"agent/{role}/delivery-{requirement.issue_number}-{task_id}",
            }
        )
    packet = {
        "version": "external-task-v1",
        "scope_version": EXTERNAL_SCOPE_VERSION,
        "repository": requirement.repository,
        "issue_number": requirement.issue_number,
        "base_sha": requirement.base_sha,
        "requirement_digest": requirement.digest,
        "routing_digest": decision.digest,
        "routing_decision": json.loads(json.dumps(asdict(decision))),
        "approved_paths": list(requirement.approved_paths),
        "primary_domain": decision.primary_domain,
        "secondary_domains": list(decision.secondary_domains),
        "decision_type": decision.decision_type,
        "acceptance_count": len(requirement.acceptance_criteria),
        "tasks": tasks,
        "mutation_performed": False,
        "provider_invoked": False,
        "publication_authorized": False,
        "release_authorized": False,
    }
    return {**packet, "packet_digest": _hash(packet)}


def verify_external_task_packet(requirement: Requirement, approved_requirement_digest: str, packet: object) -> bool:
    """Recompute exactly from trusted fresh inputs rather than trust artifact data."""
    try:
        expected = external_task_packet(requirement, approved_requirement_digest)
        return isinstance(packet, dict) and packet == expected and _hash(packet) == _hash(expected)
    except (ValueError, TypeError, AttributeError):
        return False
