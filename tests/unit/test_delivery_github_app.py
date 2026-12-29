import hashlib
import json
import unittest
from dataclasses import replace

import delivery.github_app as github_app
from delivery.github_app import (
    BlobChange,
    CandidatePublication,
    DraftPR,
    PublicationError,
    draft_pr_request,
    publish_draft,
)


class GitHubAppTests(unittest.TestCase):
    def test_draft_pr_request_is_not_merge_or_release(self):
        p = DraftPR(
            repository="owner/repo",
            head="agent/qa-engine-agent/delivery-17",
            expected_head_sha="a" * 40,
            expected_base_sha="b" * 40,
            title="Synthetic test",
            body="Evidence",
        )
        request = draft_pr_request(p, observed_base_sha="b" * 40, observed_head_sha="a" * 40)
        self.assertTrue(request["draft"])
        self.assertEqual(request["base"], "main")
        self.assertEqual(request["head"], p.head)
        with self.assertRaises(ValueError):
            draft_pr_request(p, observed_base_sha="c" * 40, observed_head_sha="a" * 40)

    def test_protected_head_rejected(self):
        p = DraftPR(
            repository="owner/repo",
            head="main",
            expected_head_sha="a" * 40,
            expected_base_sha="b" * 40,
            title="Synthetic test",
            body="Evidence",
        )
        with self.assertRaises(ValueError):
            draft_pr_request(p, observed_base_sha="b" * 40, observed_head_sha="a" * 40)


REPO = "madhurprayag1-cpu/qa-intelligence-hub"
BRANCH = "agent/frontend-agent/delivery-17-abc12345"
BASE, BASE_TREE, TREE, REMOTE = "a" * 40, "b" * 40, "c" * 40, "d" * 40
TOKEN = "fake-installation-token"
PATH = "frontend/src/App.tsx"
CONTENT = "export const X = 1;\n"


def candidate(**kwargs):
    value = CandidatePublication(
        repository=REPO,
        branch=BRANCH,
        base_sha=BASE,
        candidate_tree_sha=TREE,
        approved_paths=(PATH,),
        changes=(BlobChange(PATH, CONTENT),),
        title="Draft for issue 17",
        body="Focused local evidence; remote full CI required.",
    )
    return replace(value, **kwargs)


class FakeAPI:
    """Faithful in-memory API boundaries; no live requests or keys."""

    def __init__(self, request=None):
        request = request or candidate()
        self.branch = request.branch
        self.path = request.changes[0].path
        self.content = request.changes[0].content
        self.calls = []
        self.posts = []
        self.ref = None
        self.remote_tree = TREE
        self.remote_parent = BASE
        self.pr = None
        self.main_sha = BASE
        self.main_reads = 0
        self.stale_after = None
        self.bad_blob = False
        self.bad_tree = False
        self.extra_change = False
        self.pr_failure = False
        self.ref_collision = False
        self.redirect = False

    def __call__(self, method, url, headers, body, timeout):
        assert url.startswith("https://api.github.com/repos/" + REPO + "/")
        assert headers["Authorization"] == "Bearer " + TOKEN
        assert timeout == 20
        path = url.split("/repos/" + REPO, 1)[1]
        data = json.loads(body) if body else None
        self.calls.append((method, path, data))
        if method == "POST":
            self.posts.append(path)
        if self.redirect:
            return 302, b"redirect-with-" + TOKEN.encode()

        def reply(status, result):
            return status, json.dumps(result).encode()

        if path == "/git/ref/heads/main":
            self.main_reads += 1
            sha = "f" * 40 if self.stale_after and self.main_reads >= self.stale_after else self.main_sha
            return reply(200, {"ref": "refs/heads/main", "object": {"type": "commit", "sha": sha}})
        if path == "/git/ref/heads/" + self.branch:
            return (
                reply(200, {"ref": "refs/heads/" + self.branch, "object": {"type": "commit", "sha": self.ref}})
                if self.ref
                else reply(404, {})
            )
        if path == "/git/commits/" + BASE:
            return reply(200, {"sha": BASE, "tree": {"sha": BASE_TREE}, "parents": []})
        if path == "/git/commits/" + REMOTE:
            return reply(
                200, {"sha": REMOTE, "tree": {"sha": self.remote_tree}, "parents": [{"sha": self.remote_parent}]}
            )
        if path == "/git/trees/" + BASE_TREE + "?recursive=1":
            return reply(
                200,
                {
                    "sha": BASE_TREE,
                    "truncated": False,
                    "tree": [{"path": self.path, "type": "blob", "mode": "100644", "sha": "e" * 40}],
                },
            )
        if path == "/git/trees/" + TREE + "?recursive=1":
            raw = self.content.encode()
            blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
            entries = [{"path": self.path, "type": "blob", "mode": "100644", "sha": blob}]
            if self.extra_change:
                entries.append(
                    {"path": ".github/workflows/release.yml", "type": "blob", "mode": "100644", "sha": "f" * 40}
                )
            return reply(200, {"sha": TREE, "truncated": False, "tree": entries})
        if path == "/git/blobs":
            assert data["encoding"] == "utf-8"
            raw = data["content"].encode()
            sha = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
            return reply(201, {"sha": "0" * 40 if self.bad_blob else sha})
        if path == "/git/trees":
            assert data["base_tree"] == BASE_TREE
            assert [x["path"] for x in data["tree"]] == [self.path]
            return reply(201, {"sha": "f" * 40 if self.bad_tree else TREE})
        if path == "/git/commits":
            assert data["tree"] == TREE and data["parents"] == [BASE]
            return reply(201, {"sha": REMOTE})
        if path == "/git/refs":
            assert data == {"ref": "refs/heads/" + self.branch, "sha": REMOTE}
            if self.ref_collision:
                self.ref = REMOTE
                return reply(422, {})
            self.ref = REMOTE
            return reply(201, {"ref": data["ref"], "object": {"sha": REMOTE}})
        if path.startswith("/pulls?"):
            return reply(200, [] if self.pr is None else [self.pr])
        if path == "/pulls":
            assert data["draft"] is True and data["base"] == "main"
            assert data["head"] == self.branch and data["maintainer_can_modify"] is False
            if self.pr_failure:
                return reply(503, {"message": TOKEN})
            self.pr = {
                "number": 17,
                "draft": True,
                "state": "open",
                "title": data["title"],
                "body": data["body"],
                "base": {"ref": "main", "sha": BASE, "repo": {"full_name": REPO}},
                "head": {"ref": self.branch, "sha": REMOTE, "repo": {"full_name": REPO}},
            }
            return reply(201, self.pr)
        raise AssertionError(f"Unexpected API path: {method} {path}")


class ActualPublisherTests(unittest.TestCase):
    def publish(self, api, request=None):
        return publish_draft(request or candidate(), token=TOKEN, transport=api)

    def test_publish_binds_tree_and_remote_revision_then_drafts_only(self):
        fake = FakeAPI()
        result = self.publish(fake)
        self.assertEqual(result.remote_tree_sha, TREE)
        self.assertEqual(result.remote_head_sha, REMOTE)
        self.assertEqual(result.number, 17)
        self.assertEqual(result.url, "https://github.com/" + REPO + "/pull/17")
        self.assertFalse(result.reused)
        self.assertEqual(fake.posts, ["/git/blobs", "/git/trees", "/git/commits", "/git/refs", "/pulls"])

    def test_exact_retry_reuses_branch_and_draft_without_posts(self):
        fake = FakeAPI()
        first = self.publish(fake)
        fake.posts.clear()
        second = self.publish(fake)
        self.assertEqual(first.remote_head_sha, second.remote_head_sha)
        self.assertTrue(second.reused)
        self.assertEqual(fake.posts, [])

    def test_partial_failure_recovers_existing_branch_without_duplicate_blobs(self):
        fake = FakeAPI()
        fake.pr_failure = True
        with self.assertRaises(PublicationError) as caught:
            self.publish(fake)
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertEqual(fake.ref, REMOTE)
        fake.pr_failure = False
        fake.posts.clear()
        self.assertEqual(self.publish(fake).number, 17)
        self.assertEqual(fake.posts, ["/pulls"])

    def test_stale_main_blocks_before_writes(self):
        fake = FakeAPI()
        fake.main_sha = "f" * 40
        with self.assertRaises(PublicationError):
            self.publish(fake)
        self.assertEqual(fake.posts, [])

    def test_superseded_main_after_object_creation_blocks_branch_and_pr(self):
        fake = FakeAPI()
        fake.stale_after = 2
        with self.assertRaises(PublicationError):
            self.publish(fake)
        self.assertNotIn("/git/refs", fake.posts)
        self.assertNotIn("/pulls", fake.posts)

    def test_existing_branch_collision_never_replaces_ref(self):
        fake = FakeAPI()
        fake.ref = REMOTE
        fake.remote_tree = "f" * 40
        with self.assertRaises(PublicationError):
            self.publish(fake)
        self.assertEqual(fake.posts, [])

    def test_concurrent_ref_creation_is_verified(self):
        fake = FakeAPI()
        fake.ref_collision = True
        self.assertEqual(self.publish(fake).remote_head_sha, REMOTE)

    def test_blob_or_tree_mismatch_blocks_before_ref(self):
        for attribute in ("bad_blob", "bad_tree"):
            with self.subTest(attribute=attribute):
                fake = FakeAPI()
                setattr(fake, attribute, True)
                with self.assertRaises(PublicationError):
                    self.publish(fake)
                self.assertNotIn("/git/refs", fake.posts)

    def test_protected_and_wrong_repo_paths_rejected_without_network(self):
        for value in (
            candidate(repository="other/repo"),
            candidate(branch="main"),
            candidate(approved_paths=("frontend/src/auth.tsx",), changes=(BlobChange("frontend/src/auth.tsx", "bad"),)),
            candidate(changes=(BlobChange("frontend/src/Other.tsx", "bad"),)),
        ):
            with self.subTest(value=value):
                fake = FakeAPI()
                with self.assertRaises((ValueError, PublicationError)):
                    self.publish(fake, value)
                self.assertEqual(fake.calls, [])

    def test_redirect_redacts_and_never_follows_location(self):
        fake = FakeAPI()
        fake.redirect = True
        with self.assertRaises(PublicationError) as caught:
            self.publish(fake)
        self.assertNotIn(TOKEN, str(caught.exception))
        self.assertEqual(len(fake.calls), 1)

    def test_existing_non_draft_pr_is_collision(self):
        fake = FakeAPI()
        self.publish(fake)
        fake.pr["draft"] = False
        fake.posts.clear()
        with self.assertRaises(PublicationError):
            self.publish(fake)
        self.assertEqual(fake.posts, [])

    def test_existing_candidate_tree_with_unapproved_extra_file_blocks(self):
        fake = FakeAPI()
        fake.ref = REMOTE
        fake.extra_change = True
        with self.assertRaises(PublicationError):
            self.publish(fake)
        self.assertEqual(fake.posts, [])


class BranchOwnershipTests(unittest.TestCase):
    UNIT = "tests/unit/test_widget.py"
    E2E = "tests/ui/widget.spec.ts"

    def test_resolver_uses_only_the_fixed_ownership_classes(self):
        for paths, role in (
            ((PATH,), "frontend-agent"),
            ((PATH, self.UNIT), "frontend-agent"),
            ((self.E2E,), "e2e-agent"),
            ((self.UNIT, self.E2E), "e2e-agent"),
            ((self.UNIT,), "qa-engine-agent"),
        ):
            with self.subTest(paths=paths):
                self.assertEqual(github_app.resolve_branch_role(paths), role)

    def test_resolver_rejects_mixed_owners_or_invalid_paths(self):
        for paths in (
            (PATH, self.E2E),
            (PATH, self.UNIT, self.E2E),
            (".github/workflows/release.yml",),
            ("frontend/src/../App.tsx",),
            ("frontend/src/auth.tsx",),
            ("frontend/src/generated/api-types.ts",),
            (PATH, PATH),
            (),
        ):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                github_app.resolve_branch_role(paths)

    def test_draft_intent_accepts_exact_fixed_roles_but_not_arbitrary_prefixes(self):
        p = DraftPR(REPO, BRANCH, REMOTE, BASE, "Draft", "Evidence")
        for role in ("frontend-agent", "e2e-agent", "qa-engine-agent"):
            with self.subTest(role=role):
                head = f"agent/{role}/delivery-17"
                request = draft_pr_request(replace(p, head=head), observed_base_sha=BASE, observed_head_sha=REMOTE)
                self.assertEqual(request["head"], head)
                self.assertTrue(request["draft"])
                self.assertEqual(request["base"], "main")
        for role in ("devops-agent", "backend-agent", "integrator", "frontend-agent/extra"):
            with self.subTest(role=role), self.assertRaises(ValueError):
                draft_pr_request(
                    replace(p, head=f"agent/{role}/delivery-17"), observed_base_sha=BASE, observed_head_sha=REMOTE
                )

    def test_scoped_frontend_e2e_and_unit_candidates_publish_only_drafts(self):
        for role, paths, changed in (
            ("frontend-agent", (PATH,), PATH),
            ("frontend-agent", (PATH, self.UNIT), self.UNIT),
            ("e2e-agent", (self.E2E,), self.E2E),
            ("e2e-agent", (self.E2E, self.UNIT), self.UNIT),
            ("qa-engine-agent", (self.UNIT,), self.UNIT),
        ):
            with self.subTest(role=role, paths=paths, changed=changed):
                request = candidate(
                    branch=f"agent/{role}/delivery-17-abc12345",
                    approved_paths=paths,
                    changes=(BlobChange(changed, CONTENT),),
                )
                fake = FakeAPI(request)
                result = publish_draft(request, token=TOKEN, transport=fake)
                self.assertEqual(result.remote_head_sha, REMOTE)
                self.assertEqual(fake.posts, ["/git/blobs", "/git/trees", "/git/commits", "/git/refs", "/pulls"])
                self.assertTrue(fake.pr["draft"])
                self.assertEqual(fake.pr["head"]["ref"], request.branch)

    def test_branch_role_mismatch_or_mixed_approved_scope_blocks_before_any_api_call(self):
        for role, approved, changed in (
            ("qa-engine-agent", (PATH,), PATH),
            ("e2e-agent", (PATH,), PATH),
            ("frontend-agent", (self.E2E,), self.E2E),
            ("qa-engine-agent", (self.E2E, self.UNIT), self.UNIT),
            ("frontend-agent", (self.UNIT,), self.UNIT),
            ("frontend-agent", (PATH, self.E2E), PATH),
            ("e2e-agent", (PATH, self.E2E, self.UNIT), self.E2E),
            ("devops-agent", (PATH,), PATH),
        ):
            with self.subTest(role=role, approved=approved, changed=changed):
                request = candidate(
                    branch=f"agent/{role}/delivery-17-abc12345",
                    approved_paths=approved,
                    changes=(BlobChange(changed, CONTENT),),
                )
                fake = FakeAPI(request)
                with self.assertRaises(ValueError):
                    publish_draft(request, token=TOKEN, transport=fake)
                self.assertEqual(fake.calls, [])


DIGEST = "9" * 64
CLAIM = "refs/tags/autosdlc-claims/" + DIGEST


class FakeReservationAPI:
    def __init__(self):
        self.calls = []
        self.claim = None
        self.main_reads = 0
        self.main_moves_at = None
        self.conflict = False
        self.timeout = False
        self.bad_response = False
        self.bad_readback = False
        self.unknown_read = False

    def __call__(self, method, url, headers, body, timeout):
        assert url.startswith("https://api.github.com/repos/" + REPO + "/")
        assert headers["Authorization"] == "Bearer " + TOKEN and timeout == 20
        path = url.split("/repos/" + REPO, 1)[1]
        data = json.loads(body) if body else None
        self.calls.append((method, path, data))

        def reply(status, result):
            return status, json.dumps(result).encode()

        def ref(name, sha):
            return {"ref": name, "object": {"type": "commit", "sha": sha}}

        if method == "GET" and path == "/git/ref/heads/main":
            self.main_reads += 1
            main = "f" * 40 if self.main_moves_at and self.main_reads >= self.main_moves_at else BASE
            return reply(200, ref("refs/heads/main", main))
        if method == "GET" and path == "/git/ref/" + CLAIM.removeprefix("refs/"):
            if self.unknown_read:
                return reply(503, {"message": TOKEN})
            if self.claim is None:
                return reply(404, {})
            return reply(200, ref(CLAIM, "f" * 40 if self.bad_readback else self.claim))
        if method == "POST" and path == "/git/refs":
            assert data == {"ref": CLAIM, "sha": BASE}
            self.claim = BASE
            if self.conflict:
                return reply(422, {})
            if self.timeout:
                raise TimeoutError(TOKEN)
            return reply(201, ref(CLAIM, "f" * 40 if self.bad_response else BASE))
        raise AssertionError(f"Unexpected reservation API call: {method} {path}")

    @property
    def writes(self):
        return [(method, path, data) for method, path, data in self.calls if method != "GET"]


class ReservationTests(unittest.TestCase):
    def reserve(self, fake, **overrides):
        args = {"repository": REPO, "base_sha": BASE, "envelope_digest": DIGEST, "token": TOKEN, "transport": fake}
        return github_app.reserve_execution(**{**args, **overrides})

    def test_fresh_claim_is_exact_readback_evidence_not_reusable_authorization(self):
        fake = FakeReservationAPI()
        result = self.reserve(fake)
        self.assertEqual(
            (result.repository, result.base_sha, result.envelope_digest, result.ref), (REPO, BASE, DIGEST, CLAIM)
        )
        self.assertEqual(fake.writes, [("POST", "/git/refs", {"ref": CLAIM, "sha": BASE})])
        with self.assertRaises(PublicationError):
            self.reserve(fake)
        self.assertEqual(len(fake.writes), 1)

    def test_invalid_input_fails_without_api(self):
        for values in (
            {"repository": "other/repo"},
            {"base_sha": "main"},
            {"envelope_digest": "../other"},
            {"envelope_digest": "A" * 64},
            {"envelope_digest": "1" * 63},
            {"envelope_digest": None},
            {"base_sha": None},
        ):
            with self.subTest(values=values):
                fake = FakeReservationAPI()
                with self.assertRaises(ValueError):
                    self.reserve(fake, **values)
                self.assertEqual(fake.calls, [])

    def test_any_existing_claim_never_reused_even_at_another_base(self):
        for sha in (BASE, "f" * 40):
            with self.subTest(sha=sha):
                fake = FakeReservationAPI()
                fake.claim = sha
                with self.assertRaises(PublicationError):
                    self.reserve(fake)
                self.assertEqual(fake.writes, [])

    def test_concurrent_duplicate_and_ambiguous_timeout_never_authorize_or_retry(self):
        for fault in ("conflict", "timeout", "bad_response", "bad_readback"):
            with self.subTest(fault=fault):
                fake = FakeReservationAPI()
                setattr(fake, fault, True)
                with self.assertRaises(PublicationError) as caught:
                    self.reserve(fake)
                self.assertNotIn(TOKEN, str(caught.exception))
                self.assertEqual(len(fake.writes), 1)
                with self.assertRaises(PublicationError):
                    self.reserve(fake)
                self.assertEqual(len(fake.writes), 1)

    def test_main_moves_before_or_after_reservation_fails_closed(self):
        for when, writes in ((1, 0), (2, 0), (3, 1)):
            with self.subTest(when=when):
                fake = FakeReservationAPI()
                fake.main_moves_at = when
                with self.assertRaises(PublicationError):
                    self.reserve(fake)
                self.assertEqual(len(fake.writes), writes)

    def test_unknown_claim_lookup_never_authorizes_or_mutates(self):
        fake = FakeReservationAPI()
        fake.unknown_read = True
        with self.assertRaises(PublicationError):
            self.reserve(fake)
        self.assertEqual(fake.writes, [])
