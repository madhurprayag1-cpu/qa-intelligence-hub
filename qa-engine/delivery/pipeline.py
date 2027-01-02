"""Command line for the scripted steps of one requirement run.

Steps: analyse, freeze, check-diff, gate. Each reads trusted inputs named on the
command line and writes one JSON record into --out. Nothing here calls a model,
the network, GitHub or a deployment, and a zero exit is evidence, not approval.

Exit codes: 0 ok, 1 blocked (reasons printed), 2 bad input, 3 needs the owner
(tier 2 or higher).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from delivery.analysis import Analysis, analyse, classify
from delivery.frozen_tests import FrozenTests, check_dev_diff, freeze, verify_frozen
from delivery.intake import Requirement, parse_issue
from delivery.trace_record import Review, TraceInput, gate

OK, BLOCKED, BAD_INPUT, NEEDS_OWNER = 0, 1, 2, 3
# Derived files that a trusted command regenerates (see AGENTS.md "Generated files"). They may change
# without being listed in the owner's paths; CI checks their content against the tests.
GENERATED_PATHS = frozenset({"tests/catalog/master_catalog.json", "COVERAGE_MATRIX.md"})


def _json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _requirement(args: argparse.Namespace) -> Requirement:
    receipt = _json(Path(args.routing_receipt)) if args.routing_receipt else None
    return parse_issue(
        _json(Path(args.issue_json)),
        repository=args.repository,
        trusted_owner=args.owner,
        base_sha=args.base_sha,
        approved_paths=args.paths,
        routing_receipt=receipt,
        external_scope=receipt is not None,  # backend and domain-pack paths use the external scope
    )


def _analysis(args: argparse.Namespace) -> Analysis:
    return analyse(_requirement(args), cosmetic_verified=False)


def _write(out: Path, name: str, data: object) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _git(repo: Path, *argv: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *argv], capture_output=True, text=True, timeout=60, check=False)
    if done.returncode:
        raise ValueError(f"git {argv[0]} failed")
    return done.stdout


def cmd_analyse(args: argparse.Namespace) -> int:
    a = _analysis(args)
    _write(
        Path(args.out),
        "analysis.json",
        {
            "digest": a.digest,
            "requirement_digest": a.requirement_digest,
            "issue_number": a.issue_number,
            "tier": a.tier.tier,
            "tier_reasons": list(a.tier.reasons),
            "criteria": [list(c) for c in a.criteria],
            "scenarios": [[s.scenario_id, s.criterion_id, s.kind, s.title] for s in a.scenarios],
            "questions": list(a.questions),
            "blocking": a.blocking,
        },
    )
    for q in a.questions:
        print(f"QUESTION: {q}")
    print(f"tier={a.tier.tier} digest={a.digest}")
    if a.blocking:
        return BLOCKED
    return NEEDS_OWNER if a.tier.tier >= 2 else OK


def _blob(repo: Path, ref: str, path: str) -> bytes | None:
    """File bytes as committed at ref, or None when the commit has no such file."""
    done = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{path}"], capture_output=True, check=False)
    return done.stdout if done.returncode == 0 else None


def cmd_freeze(args: argparse.Namespace) -> int:
    a = _analysis(args)
    repo = Path(args.repo)
    files: dict[str, bytes] = {}
    for p in args.test_files:
        committed = _blob(repo, "HEAD", p)
        if committed is None or committed != (repo / p).read_bytes():
            raise ValueError(f"test file {p} must be committed and unchanged before freezing")
        files[p] = committed
    f = freeze(a.digest, files)
    _write(
        Path(args.out),
        "frozen.json",
        {
            "analysis_digest": f.analysis_digest,
            "files": [list(x) for x in f.files],
            "digest": f.digest,
            "freeze_sha": _git(repo, "rev-parse", "HEAD").strip(),
        },
    )
    print(f"frozen {len(f.files)} test file(s) digest={f.digest}")
    return OK


def _frozen(out: Path) -> tuple[FrozenTests, str]:
    """Frozen set and the commit it was frozen at. The developer diff starts there."""
    raw = _json(out / "frozen.json")
    frozen = FrozenTests(raw["analysis_digest"], tuple((p, d) for p, d in raw["files"]), raw["digest"])
    return frozen, raw["freeze_sha"]


def _dev_problems(a: Analysis, out: Path, repo: Path, approved: tuple[str, ...]) -> list[str]:
    frozen, freeze_sha = _frozen(out)
    if frozen.analysis_digest != a.digest:
        return ["frozen tests belong to a different analysis"]
    changed = [
        p
        for p in _git(repo, "diff", "--no-renames", "--name-only", f"{freeze_sha}..HEAD").splitlines()
        if p and p not in GENERATED_PATHS
    ]
    current = {p: b for p, _ in frozen.files if (b := _blob(repo, "HEAD", p)) is not None}
    return list(verify_frozen(frozen, current)) + list(check_dev_diff(frozen, changed, approved))


def cmd_check_diff(args: argparse.Namespace) -> int:
    problems = _dev_problems(_analysis(args), Path(args.out), Path(args.repo), tuple(args.paths))
    for p in problems:
        print(f"BLOCK: {p}")
    return BLOCKED if problems else OK


def cmd_gate(args: argparse.Namespace) -> int:
    a = _analysis(args)
    out, repo = Path(args.out), Path(args.repo)
    frozen, _ = _frozen(out)
    changed = [p for p in _git(repo, "diff", "--no-renames", "--name-only", f"{args.base_sha}..HEAD").splitlines() if p]
    lines = 0
    for row in _git(repo, "diff", "--no-renames", "--numstat", f"{args.base_sha}..HEAD").splitlines():
        added, removed, _ = row.split("\t", 2)
        lines += (int(added) if added.isdigit() else 10**6) + (int(removed) if removed.isdigit() else 10**6)
    roles, review = _json(Path(args.roles)), _json(Path(args.review))
    head = _git(repo, "rev-parse", "HEAD").strip()
    evidence = _json(Path(args.results))
    extra: list[str] = []
    if (
        not isinstance(evidence, dict)
        or set(evidence) != {"tested_sha", "results"}
        or not isinstance(evidence["results"], dict)
    ):
        raise ValueError('results file must be {"tested_sha": "<sha>", "results": {"test id": "status"}}')
    if evidence["tested_sha"] != head:
        extra.append("test results are for a different revision than the candidate head")
    # Scope is checked over everything changed since the approved base, not only after the freeze.
    extra += [
        f"path outside approved scope: {p}" for p in changed if p not in set(args.paths) and p not in GENERATED_PATHS
    ]
    rec = TraceInput(
        analysis=a,
        frozen=frozen,
        criterion_tests={k: tuple(v) for k, v in _json(Path(args.criterion_tests)).items()},
        test_results=evidence["results"] if evidence["tested_sha"] == head else {},
        head_sha=head,
        final_paths=tuple(changed),
        final_diff_lines=lines,
        analyst_id=roles["analyst"],
        test_author_id=roles["test_author"],
        developer_id=roles["developer"],
        review=Review(review["reviewer_id"], review["verdict"], review["head_sha"]),
        owner_approved_head_sha=args.owner_approved_head_sha,
    )
    blockers = [*gate(rec), *_dev_problems(a, out, repo, tuple(args.paths)), *extra]
    final = classify(changed, "", diff_lines=lines)
    _write(
        out, "gate.json", {"head_sha": rec.head_sha, "tier": max(a.tier.tier, final.tier), "blockers": list(blockers)}
    )
    for b in blockers:
        print(f"BLOCK: {b}")
    print(f"head={rec.head_sha} tier={max(a.tier.tier, final.tier)} blockers={len(blockers)}")
    return BLOCKED if blockers else OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    for name, fn in (
        ("analyse", cmd_analyse),
        ("freeze", cmd_freeze),
        ("check-diff", cmd_check_diff),
        ("gate", cmd_gate),
    ):
        s = sub.add_parser(name)
        s.set_defaults(fn=fn)
        s.add_argument("--issue-json", required=True, help="authenticated issue event JSON fetched by a trusted job")
        s.add_argument("--repository", required=True)
        s.add_argument("--owner", required=True, help="trusted owner login")
        s.add_argument("--base-sha", required=True)
        s.add_argument("--paths", nargs="+", required=True, help="owner-approved paths")
        s.add_argument("--out", required=True, help="directory for this run's records")
        s.add_argument("--routing-receipt", help="confirmed domain routing receipt JSON; selects the external scope")
        if name != "analyse":
            s.add_argument("--repo", default=".", help="git checkout of the candidate")
        if name == "freeze":
            s.add_argument("--test-files", nargs="+", required=True)
        if name == "gate":
            s.add_argument(
                "--results",
                required=True,
                help='JSON {"tested_sha": "<candidate head>", "results": {"test id": "passed"|...}}',
            )
            s.add_argument("--criterion-tests", required=True, help='JSON {"AC1": ["test id"]}')
            s.add_argument("--roles", required=True, help="JSON analyst/test_author/developer ids")
            s.add_argument("--review", required=True, help="JSON reviewer_id/verdict/head_sha")
            s.add_argument("--owner-approved-head-sha", default=None)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
        print(f"bad input: {exc}", file=sys.stderr)
        return BAD_INPUT


if __name__ == "__main__":
    raise SystemExit(main())
