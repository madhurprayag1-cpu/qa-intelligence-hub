"""Sandbox contract tests: real temporary Git objects, simulated Docker boundary."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from delivery.intake import Requirement
from delivery.orchestrator import ExecutionBudget
from delivery.runner import FileChange, PatchProposal, evaluate_junit
from delivery.sandbox import DockerCandidateSandbox

IMAGE = "ghcr.io/madhurprayag1-cpu/qa-intelligence-hub-autosdlc-sandbox@sha256:" + "a" * 64
TEST = "tests/unit/test_example.py"
REPORT = b'<testsuite tests="1"><testcase classname="tests.unit.test_example" name="test_example"/></testsuite>'


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()
        self.git("init", "-q")
        (self.source / TEST).parent.mkdir(parents=True)
        (self.source / TEST).write_text("def test_example():\n    assert True\n")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.req = Requirement(
            "madhurprayag1-cpu/qa-intelligence-hub", 1, self.base, (TEST,), "p", "b", ("test",), "none", "b" * 64
        )
        self.proposal = PatchProposal((FileChange(TEST, "def test_example():\n    assert 1 == 1\n"),))
        self.commands = []
        self.report = REPORT
        self.exit_code = 0
        self.timeout = False
        self.cleanup_failure = False
        self.state_mismatch = False
        self.image_config = {"Env": ["PATH=/usr/local/bin:/usr/bin:/bin"], "Volumes": None}
        self.real_run = subprocess.run

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.source), *args], text=True)

    def docker(self, args, **kwargs):
        if Path(args[0]).name != "docker":
            return self.real_run(args, **kwargs)
        self.commands.append((args, kwargs))
        if args[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(
                args, 0, stdout=json.dumps([{"Config": self.image_config, "RepoDigests": [IMAGE]}]).encode()
            )
        if args[1] == "create":
            for value in args:
                if value.startswith("type=bind,src=") and "dst=/report.xml" in value:
                    self.report_path = Path(value.split(",")[1][4:])
            return subprocess.CompletedProcess(args, 0, stdout=b"container")
        if args[1] == "start":
            if self.timeout:
                raise subprocess.TimeoutExpired(args, 1)
            self.report_path.write_bytes(self.report)
            return subprocess.CompletedProcess(args, self.exit_code)
        if args[1] == "inspect":
            return subprocess.CompletedProcess(
                args,
                0,
                stdout=json.dumps(
                    [
                        {
                            "State": {
                                "Running": self.state_mismatch,
                                "ExitCode": self.exit_code,
                                "OOMKilled": False,
                                "Status": "exited",
                            }
                        }
                    ]
                ).encode(),
            )
        return subprocess.CompletedProcess(args, 1 if self.cleanup_failure else 0, stdout=b"")

    def invoke(self, *, image=IMAGE, tests=(TEST,)):
        with patch("delivery.sandbox.subprocess.run", side_effect=self.docker):
            return DockerCandidateSandbox(
                source_repo=self.source, scratch_root=self.scratch, image=image, test_paths=tests
            )(self.req, self.proposal, budget=ExecutionBudget())

    def test_exact_candidate_bundle_and_restricted_docker(self):
        result = self.invoke()
        self.assertNotEqual(result.revision, self.base)
        self.assertEqual(result.changed_paths, (TEST,))
        self.assertTrue(
            evaluate_junit(
                result.test_result.junit, revision=result.revision, run_id=result.test_result.run_id, exit_code=0
            ).passed
        )
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), self.base)
        self.assertEqual(self.git("status", "--porcelain"), "")
        bundle = self.scratch / (result.revision + ".bundle")
        self.assertEqual(
            self.git("bundle", "list-heads", str(bundle)).strip(), result.revision + " refs/heads/candidate"
        )
        create, options = next((a, k) for a, k in self.commands if a[1] == "create")
        for flag in (
            "--read-only",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pull=never",
            "--user=65534:65534",
            "--log-driver=none",
        ):
            self.assertIn(flag, create)
        self.assertNotIn("GH_TOKEN", options["env"])
        self.assertNotIn("OPENAI_API_KEY", options["env"])
        self.assertIn("readonly", " ".join(create))
        self.assertEqual(self.commands[-1][0][1:3], ["rm", "-f"])

    def test_unpinned_image_rejected_before_docker(self):
        with self.assertRaises(ValueError):
            self.invoke(image="python:latest")
        self.assertFalse(self.commands)

    def test_image_environment_and_volume_rejected(self):
        for config in (
            {"Env": ["OPENAI_API_KEY=not-a-real-key"]},
            {"Volumes": {"/host": {}}},
            {"Env": ["PATH=/bin"], "Volumes": {"x": {}}},
        ):
            with self.subTest(config=config):
                self.image_config = config
                with self.assertRaises(ValueError):
                    self.invoke()
        self.assertFalse(any(a[1] == "create" for a, _ in self.commands))

    def test_unapproved_tests_rejected(self):
        with self.assertRaises(ValueError):
            self.invoke(tests=("tests/unit/test_other.py",))

    def test_timeout_fails_closed_and_removes_container(self):
        self.timeout = True
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertEqual(self.commands[-1][0][1:3], ["rm", "-f"])
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_failed_empty_or_fabricated_report_fails_closed(self):
        for report, exit_code in (
            (b"", 0),
            (b"<testsuite />", 0),
            (REPORT, 1),
            (b'<testsuite><testcase name="other"/></testsuite>', 0),
        ):
            with self.subTest(report=report, exit_code=exit_code):
                self.report, self.exit_code = report, exit_code
                with self.assertRaises(ValueError):
                    self.invoke()
                self.assertEqual(list(self.scratch.iterdir()), [])

    def test_failed_cleanup_never_returns_evidence(self):
        self.cleanup_failure = True
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_shallow_trusted_checkout_can_bundle_only_candidate(self):
        shallow = self.root / "shallow"
        subprocess.run(["git", "clone", "--depth=1", "--no-local", "-q", str(self.source), str(shallow)], check=True)
        self.source = shallow
        result = self.invoke()
        self.assertEqual(
            self.git("bundle", "list-heads", str(self.scratch / (result.revision + ".bundle"))).strip(),
            result.revision + " refs/heads/candidate",
        )

    def test_container_state_must_confirm_process_has_exited(self):
        self.state_mismatch = True
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertEqual(list(self.scratch.iterdir()), [])


def native_isolation_probe() -> int:
    """Explicit opt-in probe, not a normal CI test or independent release evidence.

    Run PYTHONPATH=qa-engine AUTOSDLC_TEST_SANDBOX_IMAGE=<approved digest>
        python tests/unit/test_delivery_sandbox.py
    on a dedicated Linux runner where the image already exists locally.
    """
    import os
    import shutil
    import time

    image = os.environ.get("AUTOSDLC_TEST_SANDBOX_IMAGE", "")
    if not image or not shutil.which("docker"):
        print("NOT_MEASURED: approved local sandbox image or Docker unavailable")
        return 3
    with tempfile.TemporaryDirectory() as temp:
        docker_env = {"PATH": "/usr/bin:/bin", "HOME": temp, "DOCKER_CONFIG": temp}
        available = subprocess.run(
            ["docker", "image", "inspect", image], env=docker_env, capture_output=True, timeout=30, check=False
        )
        if available.returncode:
            print("NOT_MEASURED: approved sandbox image not locally available")
            return 3

    # These test bodies are independent, fixed synthetic fixtures, not provider output.
    proof = """
import os
import resource
import socket
from pathlib import Path


def test_isolation():
    assert os.getuid() == os.getgid() == 65534
    assert "AUTOSDLC_SYNTHETIC_HOST_MARKER" not in os.environ
    assert "GH_TOKEN" not in os.environ and "OPENAI_API_KEY" not in os.environ
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    assert not Path("/var/run/docker.sock").exists()
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    assert int(status["CapEff"].strip(), 16) == 0
    assert status["NoNewPrivs"].strip() == "1"
    assert resource.getrlimit(resource.RLIMIT_FSIZE) == (20000000, 20000000)
    assert int(Path("/sys/fs/cgroup/memory.max").read_text()) <= 1073741824
    assert int(Path("/sys/fs/cgroup/pids.max").read_text()) <= 128
    quota, period = map(int, Path("/sys/fs/cgroup/cpu.max").read_text().split())
    assert quota <= period
    for target in (Path("/workspace/fail-write"), Path("/fail-write"), Path(__file__)):
        try:
            target.write_text("unexpected write")
        except OSError:
            continue
        raise AssertionError("read-only filesystem accepted a write")
"""
    with tempfile.TemporaryDirectory() as temp:
        fixture = SandboxTests()
        fixture.setUp()
        try:
            # Avoid leaking any caller credentials to our Docker bookkeeping commands.
            docker_env = {"PATH": "/usr/bin:/bin", "HOME": temp, "DOCKER_CONFIG": temp}

            def containers():
                output = subprocess.check_output(
                    ["docker", "ps", "-a", "--filter", "name=autosdlc-", "--format", "{{.ID}}"],
                    env=docker_env,
                    timeout=30,
                    text=True,
                )
                return set(output.splitlines())

            before = containers()
            with patch.dict(os.environ, {"AUTOSDLC_SYNTHETIC_HOST_MARKER": "synthetic-only"}):
                sandbox = DockerCandidateSandbox(
                    source_repo=fixture.source, scratch_root=fixture.scratch, image=image, test_paths=(TEST,)
                )
                result = sandbox(
                    fixture.req, PatchProposal((FileChange(TEST, proof),)), budget=ExecutionBudget(timeout_seconds=30)
                )
                assert evaluate_junit(
                    result.test_result.junit, revision=result.revision, run_id=result.test_result.run_id, exit_code=0
                ).passed
                assert containers() == before
                start = time.monotonic()
                try:
                    sandbox(
                        fixture.req,
                        PatchProposal((FileChange(TEST, "import time\ndef test_timeout():\n    time.sleep(60)\n"),)),
                        budget=ExecutionBudget(timeout_seconds=3),
                    )
                except ValueError as exc:
                    assert isinstance(exc.__cause__, subprocess.TimeoutExpired), "Not a measured runtime timeout"
                else:
                    raise AssertionError("Runtime timeout did not block")
                assert containers() == before, "Container remained after timeout"
                assert time.monotonic() - start < 60
            print("PASS: actual synthetic isolation, resource limits and timeout cleanup; advisory only")
            return 0
        finally:
            fixture.doCleanups()


if __name__ == "__main__":
    raise SystemExit(native_isolation_probe())
