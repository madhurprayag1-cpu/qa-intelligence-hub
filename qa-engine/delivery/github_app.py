"""Trusted, repository-scoped GitHub App draft publisher (no merge or release).

The caller supplies an installation token only in the privileged publisher job,
never the model/test sandbox. A trusted caller must bind the candidate tree and
file contents to the validated sandbox evidence before invoking this adapter.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable, Iterable

from delivery.intake import normalize_paths, valid_repo, valid_sha


@dataclass(frozen=True)
class DraftPR:
    repository: str
    head: str
    expected_head_sha: str
    expected_base_sha: str
    title: str
    body: str


def draft_pr_request(pr: DraftPR, *, observed_base_sha: str, observed_head_sha: str) -> dict:
    if not valid_repo(pr.repository) or not isinstance(pr.head, str) or not BRANCH_PATTERN.fullmatch(pr.head):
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


REPOSITORY = "madhurprayag1-cpu/qa-intelligence-hub"
API_ROOT = "https://api.github.com/repos/" + REPOSITORY
BRANCH_PATTERN = re.compile(r"agent/(?P<role>frontend-agent|e2e-agent|qa-engine-agent)/[A-Za-z0-9][A-Za-z0-9-]{0,100}")
CLAIM_PREFIX = "refs/tags/autosdlc-claims/"
ENVELOPE_DIGEST = re.compile(r"[0-9a-f]{64}")
MAX_RESPONSE = 8 * 1024 * 1024
MAX_CHANGE_BYTES = 128_000
TIMEOUT = 20

Transport = Callable[[str, str, dict[str, str], bytes | None, int], tuple[int, bytes]]


class PublicationError(RuntimeError):
    """Fail closed without returning headers, response bodies or credentials."""


@dataclass(frozen=True)
class ExecutionReservation:
    """Evidence of one fresh claim, not independent authorization to spend."""

    repository: str
    base_sha: str
    envelope_digest: str
    ref: str


@dataclass(frozen=True)
class BlobChange:
    path: str
    content: str


@dataclass(frozen=True)
class CandidatePublication:
    repository: str
    branch: str
    base_sha: str
    candidate_tree_sha: str
    approved_paths: tuple[str, ...]
    changes: tuple[BlobChange, ...]
    title: str
    body: str


@dataclass(frozen=True)
class PublishedDraft:
    remote_head_sha: str
    remote_tree_sha: str
    number: int
    url: str
    reused: bool


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward the authorization header to a location chosen by a server.
        return None


def _http(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: int) -> tuple[int, bytes]:
    request = urllib.request.Request(url, method=method, headers=headers, data=body)
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(MAX_RESPONSE + 1)
    except urllib.error.HTTPError as exc:
        # Neither response bodies nor redirects belong in logs or errors.
        exc.close()
        return exc.code, b""


def _blob_sha(content: str) -> str:
    raw = content.encode("utf-8")
    return hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw, usedforsecurity=False).hexdigest()


def resolve_branch_role(approved_paths: Iterable[str]) -> str:
    """Resolve one owner for the exact validated pilot scope.

    Unit tests are shared by the repository ownership map: they accompany a
    frontend or E2E owner when that is in scope, otherwise the QA engine owner.
    A requirement spanning frontend and E2E must be split by orchestration
    before the model/test sandbox or publisher is invoked.
    """
    owners = set()
    for path in normalize_paths(approved_paths):
        if path.startswith("frontend/src/"):
            owners.add("frontend-agent")
        elif path.startswith("tests/ui/"):
            owners.add("e2e-agent")
        elif not path.startswith("tests/unit/"):
            raise ValueError("Path has no approved publisher owner")
    if len(owners) > 1:
        raise ValueError("Mixed frontend and E2E scopes require separate delivery tasks")
    return next(iter(owners), "qa-engine-agent")


def _validate(candidate: CandidatePublication) -> None:
    if not isinstance(candidate, CandidatePublication) or candidate.repository != REPOSITORY:
        raise ValueError("Repository outside authorized publisher scope")
    branch = BRANCH_PATTERN.fullmatch(candidate.branch) if isinstance(candidate.branch, str) else None
    if branch is None:
        raise ValueError("Branch outside authorized publisher scope")
    if not valid_sha(candidate.base_sha) or not valid_sha(candidate.candidate_tree_sha):
        raise ValueError("Invalid candidate identity")
    if (
        not isinstance(candidate.title, str)
        or not candidate.title.strip()
        or len(candidate.title) > 160
        or not isinstance(candidate.body, str)
        or not candidate.body.strip()
        or len(candidate.body) > 16_000
    ):
        raise ValueError("Invalid draft metadata")
    approved = normalize_paths(candidate.approved_paths)
    if branch.group("role") != resolve_branch_role(approved):
        raise ValueError("Branch role does not match approved path ownership")
    allowed = set(approved)
    if not isinstance(candidate.changes, tuple) or not candidate.changes:
        raise ValueError("Expected validated text changes")
    if not all(isinstance(change, BlobChange) for change in candidate.changes):
        raise ValueError("Expected validated text changes")
    changed = normalize_paths(change.path for change in candidate.changes)
    if not set(changed).issubset(allowed):
        raise ValueError("Unapproved changed paths")
    total = 0
    for change in candidate.changes:
        if not isinstance(change.content, str) or "\0" in change.content:
            raise ValueError("Expected regular UTF-8 text")
        try:
            total += len(change.content.encode("utf-8"))
        except UnicodeEncodeError:
            raise ValueError("Invalid UTF-8 text") from None
    if total > MAX_CHANGE_BYTES:
        raise ValueError("Changed text exceeds publisher byte budget")


class _GitHub:
    def __init__(self, token: str, transport: Transport):
        if not isinstance(token, str) or not token or any(c.isspace() for c in token):
            raise ValueError("Invalid installation token")
        self._token = token
        self._transport = transport

    def request(
        self, method: str, path: str, *, payload: dict | None = None, ok: tuple[int, ...] = (200,)
    ) -> tuple[int, object]:
        if method not in {"GET", "POST"} or not path.startswith("/") or path.startswith("//"):
            raise PublicationError("Invalid publisher API request")
        headers = {
            "Authorization": "Bearer " + self._token,
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        try:
            status, raw = self._transport(method, API_ROOT + path, headers, body, TIMEOUT)
        except Exception:  # noqa: BLE001 - redact even an injected transport exception
            # A network write may have succeeded. Stop; a fresh invocation
            # must reconcile exact refs and draft state before resuming.
            raise PublicationError("GitHub API transport failed; reconcile before retry") from None
        if type(status) is not int or status not in ok:
            raise PublicationError(f"GitHub API request failed ({status if type(status) is int else 'invalid status'})")
        if status in {404, 422}:
            return status, None
        if not isinstance(raw, bytes) or len(raw) > MAX_RESPONSE:
            raise PublicationError("GitHub API response exceeds expected bounds")
        try:
            return status, json.loads(raw)
        except (UnicodeError, ValueError, RecursionError):
            raise PublicationError("Invalid GitHub API response") from None

    def ref(self, branch: str, *, optional: bool = False) -> str | None:
        # Branch names have already been constrained to main or BRANCH_PATTERN.
        status, data = self.request("GET", "/git/ref/heads/" + branch, ok=(200, 404) if optional else (200,))
        if status == 404:
            return None
        obj = data.get("object") if isinstance(data, dict) else None
        if (
            not isinstance(obj, dict)
            or obj.get("type") != "commit"
            or not valid_sha(obj.get("sha"))
            or data.get("ref") != "refs/heads/" + branch
        ):
            raise PublicationError("Invalid remote ref identity")
        return obj["sha"]

    def claim_ref(self, envelope_digest: str, *, optional: bool = False) -> str | None:
        # Claim tags are deliberately outside branch cleanup. Only fixed-prefix,
        # fully validated lightweight tags pointing directly to commits qualify.
        if not isinstance(envelope_digest, str) or not ENVELOPE_DIGEST.fullmatch(envelope_digest):
            raise ValueError("Invalid execution envelope digest")
        ref = CLAIM_PREFIX + envelope_digest
        status, data = self.request(
            "GET", "/git/ref/" + ref.removeprefix("refs/"), ok=(200, 404) if optional else (200,)
        )
        if status == 404:
            return None
        obj = data.get("object") if isinstance(data, dict) else None
        if (
            not isinstance(obj, dict)
            or obj.get("type") != "commit"
            or not valid_sha(obj.get("sha"))
            or data.get("ref") != ref
        ):
            raise PublicationError("Invalid execution claim ref identity")
        return obj["sha"]

    def assert_main(self, base_sha: str) -> None:
        if self.ref("main") != base_sha:
            raise PublicationError("Main moved; candidate requires new validation")

    def commit(self, sha: str) -> dict:
        _, value = self.request("GET", "/git/commits/" + sha)
        if (
            not isinstance(value, dict)
            or value.get("sha") != sha
            or not isinstance(value.get("tree"), dict)
            or not valid_sha(value["tree"].get("sha"))
            or not isinstance(value.get("parents"), list)
        ):
            raise PublicationError("Invalid remote commit identity")
        return value

    def verify_candidate(self, candidate: CandidatePublication, sha: str) -> str:
        value = self.commit(sha)
        parents = value["parents"]
        if (
            value["tree"]["sha"] != candidate.candidate_tree_sha
            or len(parents) != 1
            or not isinstance(parents[0], dict)
            or parents[0].get("sha") != candidate.base_sha
        ):
            raise PublicationError("Remote branch or commit does not match trusted candidate")
        self.verify_tree_changes(candidate)
        return sha

    def tree_entries(self, tree_sha: str) -> dict:
        _, listing = self.request("GET", "/git/trees/" + tree_sha + "?recursive=1")
        if (
            not isinstance(listing, dict)
            or listing.get("sha") != tree_sha
            or listing.get("truncated") is not False
            or not isinstance(listing.get("tree"), list)
        ):
            raise PublicationError("Cannot validate complete base tree")
        entries = {}
        for entry in listing["tree"]:
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str) or entry["path"] in entries:
                raise PublicationError("Invalid remote base tree")
            entries[entry["path"]] = entry
        return entries

    def verify_tree_changes(self, candidate: CandidatePublication) -> None:
        base = self.tree_entries(self.commit(candidate.base_sha)["tree"]["sha"])
        tree = self.tree_entries(candidate.candidate_tree_sha)

        # Ignore ancestor tree hashes; leaf identity contains mode, type and
        # blob/gitlink SHA. A candidate must change precisely the validated files.
        def leaves(entries):
            return {
                path: (entry.get("mode"), entry.get("type"), entry.get("sha"))
                for path, entry in entries.items()
                if entry.get("type") != "tree"
            }

        before, after = leaves(base), leaves(tree)
        changed = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
        if changed != {change.path for change in candidate.changes}:
            raise PublicationError("Remote tree changes differ from approved files")
        for change in candidate.changes:
            if after.get(change.path) != ("100644", "blob", _blob_sha(change.content)):
                raise PublicationError("Remote changed blob differs from approved content")
            if change.path in before and before[change.path][:2] != ("100644", "blob"):
                raise PublicationError("Changed file has protected base mode")

    def create_commit(self, candidate: CandidatePublication) -> str:
        base_tree = self.commit(candidate.base_sha)["tree"]["sha"]
        if candidate.candidate_tree_sha == base_tree:
            raise PublicationError("Candidate tree has no change")
        entries = self.tree_entries(base_tree)
        changes = []
        for change in candidate.changes:
            # No symlinks, submodules, executable files, directory replacement
            # or path traversal. New regular files may create ordinary directories.
            parts = change.path.split("/")
            for index in range(1, len(parts)):
                parent = entries.get("/".join(parts[:index]))
                if parent and (parent.get("type") != "tree" or parent.get("mode") != "040000"):
                    raise PublicationError("Changed path crosses a non-directory")
            old = entries.get(change.path)
            expected_blob = _blob_sha(change.content)
            if old and (
                old.get("type") != "blob"
                or old.get("mode") != "100644"
                or not valid_sha(old.get("sha"))
                or old["sha"] == expected_blob
            ):
                raise PublicationError("Invalid changed file mode or unchanged content")
            changes.append((change, expected_blob))

        tree_elements = []
        for change, expected_blob in changes:
            _, result = self.request(
                "POST", "/git/blobs", payload={"content": change.content, "encoding": "utf-8"}, ok=(201,)
            )
            if not isinstance(result, dict) or result.get("sha") != expected_blob:
                raise PublicationError("GitHub blob hash did not match validated content")
            tree_elements.append({"path": change.path, "mode": "100644", "type": "blob", "sha": expected_blob})
        _, tree = self.request("POST", "/git/trees", payload={"base_tree": base_tree, "tree": tree_elements}, ok=(201,))
        if not isinstance(tree, dict) or tree.get("sha") != candidate.candidate_tree_sha:
            raise PublicationError("GitHub tree does not match the tested candidate tree")
        _, commit = self.request(
            "POST",
            "/git/commits",
            payload={
                "message": "Create reviewed delivery candidate",
                "tree": candidate.candidate_tree_sha,
                "parents": [candidate.base_sha],
            },
            ok=(201,),
        )
        sha = commit.get("sha") if isinstance(commit, dict) else None
        if not valid_sha(sha) or sha == candidate.base_sha:
            raise PublicationError("Invalid created commit")
        return self.verify_candidate(candidate, sha)

    def create_branch(self, candidate: CandidatePublication, sha: str) -> str:
        self.assert_main(candidate.base_sha)
        status, result = self.request(
            "POST", "/git/refs", payload={"ref": "refs/heads/" + candidate.branch, "sha": sha}, ok=(201, 422)
        )
        observed = self.ref(candidate.branch, optional=True)
        if observed is None:
            raise PublicationError("Branch creation not confirmed")
        if status == 201 and (
            observed != sha
            or not isinstance(result, dict)
            or result.get("ref") != "refs/heads/" + candidate.branch
            or not isinstance(result.get("object"), dict)
            or result["object"].get("sha") != sha
        ):
            raise PublicationError("Created ref differs from returned commit")
        # On 422 a concurrent creator could have made the same exact tree.
        # Accept only a verified one-parent candidate; never overwrite a ref.
        return self.verify_candidate(candidate, observed)

    def existing_draft(self, candidate: CandidatePublication, sha: str) -> PublishedDraft | None:
        query = urllib.parse.urlencode(
            {"state": "all", "head": REPOSITORY.split("/")[0] + ":" + candidate.branch, "base": "main", "per_page": 100}
        )
        _, result = self.request("GET", "/pulls?" + query)
        if not isinstance(result, list) or len(result) > 1:
            raise PublicationError("Ambiguous prior draft state")
        return self.verify_draft(candidate, sha, result[0], reused=True) if result else None

    def verify_draft(self, candidate: CandidatePublication, sha: str, raw: object, *, reused: bool) -> PublishedDraft:
        if not isinstance(raw, dict):
            raise PublicationError("Invalid draft identity")
        base, head = raw.get("base"), raw.get("head")
        if (
            not isinstance(base, dict)
            or not isinstance(head, dict)
            or not isinstance(base.get("repo"), dict)
            or not isinstance(head.get("repo"), dict)
            or base["repo"].get("full_name") != REPOSITORY
            or head["repo"].get("full_name") != REPOSITORY
            or base.get("ref") != "main"
            or base.get("sha") != candidate.base_sha
            or head.get("ref") != candidate.branch
            or head.get("sha") != sha
            or raw.get("draft") is not True
            or raw.get("state") != "open"
            or raw.get("title") != candidate.title
            or raw.get("body") != candidate.body
            or type(raw.get("number")) is not int
            or raw["number"] < 1
        ):
            raise PublicationError("Prior or created pull request differs from authorized draft")
        number = raw["number"]
        return PublishedDraft(
            sha, candidate.candidate_tree_sha, number, f"https://github.com/{REPOSITORY}/pull/{number}", reused
        )


def publish_draft(candidate: CandidatePublication, *, token: str, transport: Transport | None = None) -> PublishedDraft:
    """Publish a validated tree as a draft only; exact remote CI is still required.

    No destructive writes, force updates or retries of uncertain writes are done.
    A retry re-reads the branch and any existing draft, then resumes only when
    the remote tree and sole parent match. The caller must use this returned
    remote head SHA, not the local sandbox commit ID, for full CI evidence.
    """
    _validate(candidate)
    api = _GitHub(token, _http if transport is None else transport)
    api.assert_main(candidate.base_sha)
    sha = api.ref(candidate.branch, optional=True)
    if sha is None:
        sha = api.create_branch(candidate, api.create_commit(candidate))
    else:
        api.verify_candidate(candidate, sha)
    existing = api.existing_draft(candidate, sha)
    api.assert_main(candidate.base_sha)
    observed = api.ref(candidate.branch)
    if observed != sha:
        raise PublicationError("Remote branch moved; refusing draft")
    api.verify_candidate(candidate, sha)
    if existing:
        return existing
    request = draft_pr_request(
        DraftPR(candidate.repository, candidate.branch, sha, candidate.base_sha, candidate.title, candidate.body),
        observed_base_sha=candidate.base_sha,
        observed_head_sha=sha,
    )
    status, raw = api.request("POST", "/pulls", payload=request, ok=(201, 422))
    if status == 422:
        result = api.existing_draft(candidate, sha)
        if result is None:
            raise PublicationError("Draft creation not confirmed")
    else:
        result = api.verify_draft(candidate, sha, raw, reused=False)
    # Detect a concurrent main/branch update after the draft write; never
    # publish another draft or undo another actor's changes automatically.
    api.assert_main(candidate.base_sha)
    if api.ref(candidate.branch) != sha:
        raise PublicationError("Remote branch moved during draft creation")
    return result


def reserve_execution(
    *,
    repository: str,
    base_sha: str,
    envelope_digest: str,
    token: str,
    transport: Transport | None = None,
) -> ExecutionReservation:
    """Atomically claim one trusted, stable execution envelope before spend.

    Only a fresh acknowledged creation and exact readback against still-current
    main qualify. Unlike draft publication, an existing claim is never reused:
    a prior run could already have spent money, including after a timeout.
    The caller independently validates authorization, policy and the complete
    stable envelope, then binds this evidence to the current run/attempt.
    Claim tags must be protected from deletion/update in the repository before
    live use. No release object or tag metadata is created here.
    """
    if repository != REPOSITORY or not valid_sha(base_sha):
        raise ValueError("Execution claim outside authorized repository or base")
    if not isinstance(envelope_digest, str) or not ENVELOPE_DIGEST.fullmatch(envelope_digest):
        raise ValueError("Invalid execution envelope digest")
    api = _GitHub(token, _http if transport is None else transport)
    api.assert_main(base_sha)
    if api.claim_ref(envelope_digest, optional=True) is not None:
        raise PublicationError("Execution already reserved; no spend authorized")
    api.assert_main(base_sha)
    ref = CLAIM_PREFIX + envelope_digest
    status, raw = api.request("POST", "/git/refs", payload={"ref": ref, "sha": base_sha}, ok=(201, 422))
    if status != 201:
        raise PublicationError("Execution claim collision; no spend authorized")
    obj = raw.get("object") if isinstance(raw, dict) else None
    if not isinstance(obj, dict) or obj.get("type") != "commit" or obj.get("sha") != base_sha or raw.get("ref") != ref:
        raise PublicationError("Unconfirmed execution reservation; no spend authorized")
    if api.claim_ref(envelope_digest) != base_sha:
        raise PublicationError("Execution claim ref changed; no spend authorized")
    api.assert_main(base_sha)
    return ExecutionReservation(repository, base_sha, envelope_digest, ref)
