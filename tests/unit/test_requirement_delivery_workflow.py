"""Offline tests of the owner-dispatched read-only delivery workflow."""

import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/requirement-delivery.yml"
REPO = "madhurprayag1-cpu/qa-intelligence-hub"
OWNER = "madhurprayag1-cpu"
SHA = "a" * 40
PATHS = ["frontend/src/example.tsx", "tests/unit/test_example.py"]


def step_script(name):
    """Extract a literal run block without PyYAML (not a CI dependency)."""
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"      - name: {name}")
    offset = next(i for i in range(start, len(lines)) if lines[i] == "        run: |")
    body = []
    for line in lines[offset + 1 :]:
        if line.strip() and not line.startswith(" " * 10):
            break
        body.append(line[10:])
    return "\n".join(body) + "\n"


def dispatch_env(**overrides):
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": SHA,
        "GITHUB_ACTOR": OWNER,
        "TRIGGERING_ACTOR": OWNER,
        "APPROVED_BASE_SHA": SHA,
        **overrides,
    }


def issue(**overrides):
    return {
        "number": 12,
        "state": "open",
        "user": {"login": OWNER},
        "body": "### Problem statement\nSensitive untrusted body, never log it.\n",
        **overrides,
    }


def plan(**overrides):
    return {
        "mode": "dry-run",
        "state": {"stage": "PLANNED"},
        "mutation_performed": False,
        "release_authorized": False,
        "requirement_digest": "b" * 64,
        "base_sha": SHA,
        "approved_paths": PATHS,
        "acceptance_count": 3,
        "untrusted_extra": "SECRET_SENTINEL",
        **overrides,
    }


class TestRequirementDeliveryWorkflow(unittest.TestCase):
    def test_only_owner_dispatch_trigger_and_read_only_permissions(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("on:\n  workflow_dispatch:", text)
        for trigger in ("\n  issues:", "\n  issue_comment:", "\n  pull_request:", "\n  pull_request_target:"):
            self.assertNotIn(trigger, text.split("\npermissions:", 1)[0])
        self.assertIn("permissions:\n  contents: read\n  issues: read", text)
        dry_plan = text.split("\n  publisher-config:", 1)[0]
        self.assertNotIn(": write", dry_plan)
        self.assertNotIn("secrets.", dry_plan)
        self.assertIn("ref: ${{ github.sha }}", text)
        self.assertIn("persist-credentials: false", text)

    def test_candidate_mode_is_default_off_and_separates_secrets(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("default: dry-run", text)
        provider = text.split("\n  proposal:", 1)[1].split("\n  sandbox:", 1)[0]
        sandbox = text.split("\n  sandbox:", 1)[1].split("\n  publish:", 1)[0]
        publisher = text.split("\n  publish:", 1)[1]
        self.assertNotIn("AUTOSDLC_GITHUB_APP_PRIVATE_KEY", provider)
        self.assertNotIn("secrets.", sandbox)
        self.assertNotIn("AUTOSDLC_OPENAI_API_KEY", publisher)
        self.assertLess(
            publisher.index("Verify exact tree before app token is minted"),
            publisher.index("Mint restricted GitHub App installation token"),
        )
        self.assertIn("permission-contents: write", publisher)
        self.assertIn("permission-pull-requests: write", publisher)
        self.assertNotIn("git checkout", publisher)

    def test_candidate_opt_in_refuses_missing_configuration(self):
        script = step_script("Check opt-in candidate configuration")
        dry = subprocess.run(
            ["bash", "-c", script], env=dispatch_env(MODE="dry-run"), capture_output=True, text=True, check=False
        )
        self.assertEqual(dry.returncode, 0)
        candidate = subprocess.run(
            ["bash", "-c", script],
            env=dispatch_env(
                MODE="candidate",
                EXECUTION_ENABLED="false",
                PROVIDER_ENABLED="true",
                PUBLISH_ENABLED="true",
                BUDGET_JSON="{}",
                SANDBOX_IMAGE="image@sha256:" + "a" * 64,
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(candidate.returncode, 0)

    def test_preflight_accepts_exact_owner_main_dispatch(self):
        result = subprocess.run(
            ["bash", "-c", step_script("Verify owner and immutable base")],
            env=dispatch_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_preflight_refuses_other_actor_event_repo_ref_and_sha(self):
        for override in (
            {"GITHUB_ACTOR": "other"},
            {"TRIGGERING_ACTOR": "other"},
            {"GITHUB_EVENT_NAME": "issues"},
            {"GITHUB_REPOSITORY": "someone/fork"},
            {"GITHUB_REF": "refs/heads/feature"},
            {"GITHUB_SHA": "main"},
            {"APPROVED_BASE_SHA": "b" * 40},
        ):
            with self.subTest(override=override):
                result = subprocess.run(
                    ["bash", "-c", step_script("Verify owner and immutable base")],
                    env=dispatch_env(**override),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0)

    def run_plan(
        self,
        *,
        issue_data=None,
        ref_sha=SHA,
        result_data=None,
        paths=PATHS,
        issue_number="12",
        cli_code=0,
        expect_error=False,
        mode="dry-run",
        approved_digest="",
    ):
        raw = step_script("Read trusted issue and run offline planner")
        start = raw.index("python3 - <<'PY'\n") + len("python3 - <<'PY'\n")
        code = raw[start : raw.rindex("\nPY")]
        responses = [
            io.BytesIO(json.dumps({"object": {"sha": ref_sha}}).encode()),
            io.BytesIO(json.dumps(issue_data if issue_data is not None else issue()).encode()),
        ]
        with tempfile.TemporaryDirectory() as temp:
            env = dispatch_env(
                GH_TOKEN="TOKEN_SENTINEL",
                ISSUE_NUMBER=issue_number,
                APPROVED_PATHS_JSON=json.dumps(paths),
                RUNNER_TEMP=temp,
                MODE=mode,
                APPROVED_REQUIREMENT_DIGEST=approved_digest,
            )
            with (
                patch.dict(os.environ, env, clear=True),
                patch("urllib.request.urlopen", side_effect=responses) as urlopen,
                patch(
                    "subprocess.run",
                    return_value=subprocess.CompletedProcess(
                        [], cli_code, json.dumps(result_data if result_data is not None else plan()), "SECRET_STDERR"
                    ),
                ) as execute,
            ):
                if expect_error:
                    with self.assertRaises(SystemExit):
                        exec(compile(code, "workflow-planner", "exec"), {"__name__": "__main__"})
                else:
                    exec(compile(code, "workflow-planner", "exec"), {"__name__": "__main__"})
                report_path = Path(temp) / "requirement-delivery-plan.json"
                report = report_path.read_text() if report_path.exists() else None
                return urlopen.call_args_list, execute.call_args_list, report

    def test_fetches_verified_issue_and_runs_cli_without_token(self):
        reads, calls, output = self.run_plan()
        self.assertEqual(
            [args.args[0].full_url for args in reads],
            [
                f"https://api.github.com/repos/{REPO}/git/ref/heads/main",
                f"https://api.github.com/repos/{REPO}/issues/12",
            ],
        )
        self.assertEqual(len(calls), 1)
        command = calls[0].args[0]
        self.assertIn("delivery.orchestrator", command)
        self.assertIn(SHA, command)
        self.assertEqual(command.count("--approved-path"), 2)
        self.assertNotIn("GH_TOKEN", calls[0].kwargs["env"])
        self.assertNotIn("TOKEN_SENTINEL", str(calls[0].kwargs["env"]))
        report = json.loads(output)
        self.assertEqual(report["state"], "PLANNED")
        self.assertEqual(report["base_sha"], SHA)
        self.assertFalse(report["mutation_performed"])
        self.assertFalse(report["release_authorized"])
        self.assertNotIn("Sensitive untrusted", output)
        self.assertNotIn("SECRET_SENTINEL", output)

    def test_rejects_stale_main_and_untrusted_closed_or_pr_issue(self):
        for kwargs in (
            {"ref_sha": "c" * 40},
            {"issue_data": issue(user={"login": "other"})},
            {"issue_data": issue(state="closed")},
            {"issue_data": issue(pull_request={})},
            {"issue_data": issue(number=13)},
        ):
            with self.subTest(kwargs=kwargs):
                _, calls, output = self.run_plan(**kwargs, expect_error=True)
                self.assertEqual(calls, [])
                self.assertIsNone(output)

    def test_rejects_invalid_issue_number_duplicate_empty_and_unsafe_paths(self):
        for kwargs in (
            {"issue_number": "12?state=all"},
            {"paths": []},
            {"paths": [PATHS[0], PATHS[0]]},
            {"paths": ["../secret"]},
            {"paths": ["frontend/src/*"]},
            {"paths": ["frontend/src/generated/api-types.ts"]},
            {"paths": ["frontend/src/file\n.ts"]},
            {"paths": ["backend/app/example.py"]},
            {"paths": ["tests/unit/test_payment.py"]},
        ):
            with self.subTest(kwargs=kwargs):
                reads, calls, output = self.run_plan(**kwargs, expect_error=True)
                self.assertEqual(reads, [])
                self.assertEqual(calls, [])
                self.assertIsNone(output)

    def test_rejects_failed_or_non_dry_run_planner_output(self):
        for kwargs in (
            {"cli_code": 2},
            {"result_data": plan(mutation_performed=True)},
            {"result_data": plan(release_authorized=True)},
            {"result_data": plan(state={"stage": "DEPLOYED"})},
            {"result_data": plan(base_sha="c" * 40)},
            {"result_data": plan(approved_paths=["frontend/src/other.ts"])},
            {"result_data": plan(acceptance_count=0)},
        ):
            with self.subTest(kwargs=kwargs):
                _, calls, output = self.run_plan(**kwargs, expect_error=True)
                self.assertEqual(len(calls), 1)
                self.assertIsNone(output)

    def test_candidate_plan_requires_exact_approved_digest(self):
        for digest in ("", "c" * 64):
            with self.subTest(digest=digest):
                _, calls, report = self.run_plan(mode="candidate", approved_digest=digest, expect_error=True)
                self.assertEqual(len(calls), 1)
                self.assertIsNone(report)
        _, _, report = self.run_plan(mode="candidate", approved_digest="b" * 64)
        self.assertEqual(json.loads(report)["requirement_digest"], "b" * 64)

    def test_candidate_image_must_be_fixed_digest_and_all_opt_ins(self):
        script = step_script("Check opt-in candidate configuration")
        env = dispatch_env(
            MODE="candidate",
            EXECUTION_ENABLED="true",
            PROVIDER_ENABLED="true",
            PUBLISH_ENABLED="true",
            BUDGET_JSON="{}",
            APPROVED_REQUIREMENT_DIGEST="b" * 64,
            SANDBOX_IMAGE="ghcr.io/madhurprayag1-cpu/qa-intelligence-hub-autosdlc-sandbox@sha256:" + "a" * 64,
        )
        self.assertEqual(subprocess.run(["bash", "-c", script], env=env, capture_output=True).returncode, 0)
        for image in (
            "ghcr.io/other/image@sha256:" + "a" * 64,
            "ghcr.io/madhurprayag1-cpu/qa-intelligence-hub-autosdlc-sandbox:latest",
        ):
            self.assertNotEqual(
                subprocess.run(
                    ["bash", "-c", script], env={**env, "SANDBOX_IMAGE": image}, capture_output=True
                ).returncode,
                0,
            )

    def test_candidate_has_unconditional_independent_acceptance_barrier(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        gate = step_script("Require authenticated independent acceptance verifier")
        self.assertIn(
            "if: inputs.mode == 'candidate'",
            text.split("      - name: Require authenticated independent acceptance verifier", 1)[1].split(
                "        run:", 1
            )[0],
        )
        self.assertLess(
            text.index("Require authenticated independent acceptance verifier"),
            text.index("Check opt-in candidate configuration"),
        )
        self.assertLess(
            text.index("Require authenticated independent acceptance verifier"), text.index("\n  proposal:")
        )
        all_opt_ins = dispatch_env(
            MODE="candidate",
            EXECUTION_ENABLED="true",
            PROVIDER_ENABLED="true",
            PUBLISH_ENABLED="true",
            INDEPENDENT_REVIEW_PASSED="true",
            FOCUSED_REVIEW_PASSED="true",
        )
        result = subprocess.run(["bash", "-c", gate], env=all_opt_ins, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Candidate mode is blocked before spend", result.stdout)

    def test_focused_green_alone_cannot_mint_publisher_token(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        publisher = text.split("\n  publish:", 1)[1]
        self.assertLess(
            publisher.index("Verify exact tree before app token is minted"),
            publisher.index("Require independently authenticated publication evidence"),
        )
        self.assertLess(
            publisher.index("Require independently authenticated publication evidence"),
            publisher.index("Mint restricted GitHub App installation token"),
        )
        gate = step_script("Require independently authenticated publication evidence")
        result = subprocess.run(
            ["bash", "-c", gate],
            env=dispatch_env(
                FOCUSED_REVIEW_PASSED="true", FOCUSED_REPORT_DIGEST="d" * 64, INDEPENDENT_REVIEW_PASSED="true"
            ),
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("focused results alone cannot authorize a draft", result.stdout)

    def test_synthetic_probe_is_separate_and_has_no_live_authority(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("options: [dry-run, candidate, synthetic-probe]", text)
        self.assertIn("  plan:\n    if: inputs.mode != 'synthetic-probe'", text)
        synthetic = text.split("\n  synthetic-candidate:\n", 1)[1]
        self.assertEqual(synthetic.count("if: inputs.mode == 'synthetic-probe'"), 2)
        self.assertIn("needs: synthetic-candidate", synthetic)
        self.assertEqual(synthetic.count("persist-credentials: false"), 2)
        self.assertIn("synthetic-candidate-${{ github.run_id }}-${{ github.run_attempt }}", synthetic)
        self.assertNotIn("secrets.", synthetic)
        self.assertNotIn(": write", synthetic)
        self.assertNotIn("environment:", synthetic)
        self.assertNotIn("GH_TOKEN", synthetic)
        self.assertNotIn("docker login", synthetic)
        self.assertIn('"$docker_bin" --config "$docker_config" pull "$SANDBOX_IMAGE"', synthetic)
        self.assertIn('env -i PATH=/usr/bin:/bin HOME="$docker_config"', synthetic)
        self.assertIn('"RepoDigests"', synthetic)
        self.assertIn("--pull never --network none --read-only", synthetic)
        self.assertIn("--cap-drop ALL --security-opt no-new-privileges --user 65534:65534", synthetic)
        self.assertIn("not live publication authority", synthetic)
        gate = step_script("Verify synthetic owner and immutable base")
        for env, expected in ((dispatch_env(), 0), (dispatch_env(GITHUB_ACTOR="outsider"), 1)):
            self.assertEqual(subprocess.run(["bash", "-c", gate], env=env, capture_output=True).returncode, expected)

    def test_synthetic_bundle_roundtrip_rejects_digest_and_parent_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, verifier = root / "source", root / "verifier"
            runner = root / "runner"
            runner.mkdir()
            source.mkdir()
            (source / "frontend/src").mkdir(parents=True)
            (source / "frontend/src/base.txt").write_text("base\n", encoding="utf-8")

            def git(cwd, *args):
                return subprocess.check_output(
                    ["git", "-C", str(cwd), *args], stderr=subprocess.DEVNULL, text=True
                ).strip()

            git(source, "init", "-q")
            git(source, "add", ".")
            git(source, "-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
            base = git(source, "rev-parse", "HEAD")
            git(root, "clone", "-q", str(source), str(verifier))
            output = runner / "outputs"
            env = dispatch_env(GITHUB_SHA=base, RUNNER_TEMP=str(runner), GITHUB_OUTPUT=str(output))
            build = subprocess.run(
                ["bash", "-c", step_script("Create exact-parent synthetic bundle")],
                cwd=source,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(build.returncode, 0, build.stderr)
            values = dict(line.split("=", 1) for line in output.read_text().splitlines())
            inputs = runner / "synthetic-input"
            inputs.mkdir()
            (runner / "synthetic-candidate.bundle").rename(inputs / "synthetic-candidate.bundle")
            verify = step_script("Verify exact synthetic bundle without executing candidate on host")
            valid = dict(env, CANDIDATE=values["revision"], BUNDLE_DIGEST=values["bundle_digest"])
            for invalid in (dict(valid, BUNDLE_DIGEST="0" * 64), dict(valid, CANDIDATE=base)):
                result = subprocess.run(["bash", "-c", verify], cwd=verifier, env=invalid, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
            result = subprocess.run(["bash", "-c", verify], cwd=verifier, env=valid, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((runner / "synthetic-exact/fixture.py").read_text(), "print(6 * 7)\n")
            self.assertEqual(git(verifier, "rev-parse", "HEAD"), base)

    def test_synthetic_oracle_unavailable_image_is_not_measured_and_fails(self):
        gate = step_script("Execute independent synthetic acceptance oracle")
        result = subprocess.run(
            ["bash", "-c", gate],
            env=dispatch_env(SANDBOX_IMAGE="unapproved"),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("NOT_MEASURED", result.stdout)

    def run_synthetic_oracle(self, *, pull_ok=True, overrides=None, negative_output="41"):
        """Exercise shell orchestration using a recording Docker double; not runtime isolation proof."""
        digest = "ghcr.io/madhurprayag1-cpu/qa-intelligence-hub-autosdlc-sandbox@sha256:" + "a" * 64
        image = {
            "RepoDigests": [digest],
            "Os": "linux",
            "Architecture": "amd64",
            "Config": {
                "Volumes": None,
                "User": "65534:65534",
                "Entrypoint": ["python"],
                "Env": ["PATH=/usr/bin:/bin", "LANG=C.UTF-8"],
                "Labels": {
                    "org.opencontainers.image.source": "https://github.com/madhurprayag1-cpu/qa-intelligence-hub",
                    "org.opencontainers.image.revision": SHA,
                },
            },
        }
        if overrides:
            for key, value in overrides.items():
                if key in image["Config"]:
                    image["Config"][key] = value
                else:
                    image[key] = value
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "synthetic-exact").mkdir()
            (root / "synthetic-exact/fixture.py").write_text("print(6 * 7)\n")
            bin_dir = root / "bin"
            bin_dir.mkdir()
            log = root / "docker-log.jsonl"
            executable = bin_dir / "docker"
            executable.write_text(
                "#!/usr/bin/python3\n"
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "argv = sys.argv[1:]\n"
                "assert argv[0] == '--config'\n"
                "config = Path(argv[1])\n"
                "assert json.loads((config / 'config.json').read_text()) == {'auths': {'ghcr.io': {}}}\n"
                "assert os.environ['HOME'] == os.environ['DOCKER_CONFIG'] == str(config)\n"
                "assert 'GH_TOKEN' not in os.environ and 'DOCKER_AUTH_CONFIG' not in os.environ\n"
                f"with open({str(log)!r}, 'a') as f: f.write(json.dumps(argv[2:]) + '\\n')\n"
                "args = argv[2:]\n"
                f"if args[0] == 'pull': sys.exit({0 if pull_ok else 1})\n"
                f"if args[:2] == ['image', 'inspect']: print({json.dumps([image])!r}); sys.exit(0)\n"
                "if args[0] == 'run':\n"
                "    assert '--pull' in args and args[args.index('--pull') + 1] == 'never'\n"
                "    assert '--network' in args and args[args.index('--network') + 1] == 'none'\n"
                "    mount = args[args.index('--mount') + 1]\n"
                "    source = Path(mount.split(',')[1].removeprefix('src=')) / 'fixture.py'\n"
                "    if 'synthetic-incorrect' in mount:\n"
                "        assert source.read_text() == 'print(6 * 7 - 1)\\n'\n"
                f"        print({negative_output!r})\n"
                "    else:\n"
                "        assert source.read_text() == 'print(6 * 7)\\n'\n"
                "        print('42')\n"
                "    sys.exit(0)\n"
                "if args[0] == 'rm': sys.exit(0)\n"
                "sys.exit(2)\n"
            )
            executable.chmod(0o755)
            summary = root / "summary"
            env = dispatch_env(
                PATH=str(bin_dir) + ":" + os.environ.get("PATH", "/usr/bin:/bin"),
                SANDBOX_IMAGE=digest,
                RUNNER_TEMP=temp,
                GITHUB_RUN_ID="123",
                GITHUB_RUN_ATTEMPT="1",
                GITHUB_STEP_SUMMARY=str(summary),
                CANDIDATE="b" * 40,
                BUNDLE_DIGEST="c" * 64,
                GH_TOKEN="SYNTHETIC_NOT_A_TOKEN",
                DOCKER_AUTH_CONFIG="SYNTHETIC_NO_AUTH",
            )
            result = subprocess.run(
                ["bash", "-c", step_script("Execute independent synthetic acceptance oracle")],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            return result, calls, summary.read_text() if summary.exists() else ""

    def test_synthetic_anonymous_pull_and_actual_negative_oracle_flow(self):
        result, calls, summary = self.run_synthetic_oracle()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([call[0] for call in calls], ["pull", "image", "run", "run", "rm"])
        self.assertIn("not live publication authority", summary)
        self.assertIn("actual incorrect execution rejected", summary)
        incorrect, calls, summary = self.run_synthetic_oracle(negative_output="42")
        self.assertNotEqual(incorrect.returncode, 0)
        self.assertEqual([call[0] for call in calls].count("run"), 2)
        self.assertEqual(summary, "")

    def test_synthetic_pull_and_invalid_image_configuration_fail_before_running_candidate(self):
        for kwargs in (
            {"pull_ok": False},
            {"overrides": {"RepoDigests": ["other@sha256:" + "a" * 64]}},
            {"overrides": {"Volumes": {"/unsafe": {}}}},
            {"overrides": {"User": "root"}},
            {"overrides": {"Env": ["UNAPPROVED_VARIABLE=synthetic"]}},
        ):
            with self.subTest(kwargs=kwargs):
                result, calls, summary = self.run_synthetic_oracle(**kwargs)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("NOT_MEASURED", result.stdout)
                self.assertNotIn("run", [call[0] for call in calls])
                self.assertEqual(summary, "")
