"""Restricted focused candidate executor. Its evidence is advisory, never release authority.

Requires a separately approved, locally available digest-pinned image, trusted
Docker daemon and dedicated Linux runner without production secrets. Does not
provide independent acceptance provenance. No host execution of candidate code.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import tarfile
import tempfile
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from delivery.intake import Requirement, normalize_paths, valid_sha
from delivery.runner import (
    CandidateResult,
    PatchProposal,
    SandboxTestResult,
    checked_path,
    evaluate_junit,
    validate_proposal,
)

if TYPE_CHECKING:
    from delivery.orchestrator import ExecutionBudget

_IMAGE = re.compile(r"ghcr\.io/madhurprayag1-cpu/qa-intelligence-hub-autosdlc-sandbox@sha256:[a-f0-9]{64}")
_TEST = re.compile(r"tests/unit/test_[A-Za-z0-9_]+\.py")
_MAX_REPORT = 20_000_000
_MAX_BUNDLE = 2_000_000
_SAFE_IMAGE_ENV = {
    "PATH",
    "LANG",
    "LC_ALL",
    "PYTHON_VERSION",
    "PYTHON_SHA256",
    "PYTHONUNBUFFERED",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONNOUSERSITE",
    "PYTHON_PIP_VERSION",
    "PIP_VERSION",
    "PYTHON_SETUPTOOLS_VERSION",
    "GPG_KEY",
    "HOME",
}


class DockerCandidateSandbox:
    """Create a single exact-parent commit and run fixed unit files in Docker."""

    def __init__(self, *, source_repo: Path, scratch_root: Path, image: str, test_paths: tuple[str, ...]):
        if not isinstance(image, str) or not _IMAGE.fullmatch(image):
            raise ValueError("Exact approved sandbox image digest required")
        self.test_paths = normalize_paths(test_paths)
        if any(not _TEST.fullmatch(path) for path in self.test_paths):
            raise ValueError("Explicit unit test paths required")
        if source_repo.is_symlink() or scratch_root.is_symlink():
            raise ValueError("Symlink roots forbidden")
        self.source_repo = source_repo.resolve(strict=True)
        self.scratch_root = scratch_root.resolve(strict=True)
        if (
            not self.source_repo.is_dir()
            or not self.scratch_root.is_dir()
            or self.scratch_root.is_relative_to(self.source_repo)
            or self.source_repo.is_relative_to(self.scratch_root)
            or "," in str(self.scratch_root)
            or "\n" in str(self.scratch_root)
        ):
            raise ValueError("Dedicated non-overlapping scratch root required")
        self.image = image

    def __call__(
        self, requirement: Requirement, proposal: PatchProposal, *, budget: ExecutionBudget
    ) -> CandidateResult:
        if (
            not valid_sha(requirement.base_sha)
            or requirement.repository != "madhurprayag1-cpu/qa-intelligence-hub"
            or requirement.risks.strip().rstrip(".").casefold() != "none"
            or set(self.test_paths) - set(requirement.approved_paths)
        ):
            raise ValueError("Unapproved requirement or focused tests")
        paths = validate_proposal(proposal, requirement.approved_paths, max_bytes=budget.max_patch_bytes)
        if any(not path.startswith(("frontend/src/", "tests/unit/")) for path in paths):
            raise ValueError("Candidate is outside initial pilot scope")
        if type(budget.timeout_seconds) is not int or not 1 <= budget.timeout_seconds <= 300:
            raise ValueError("Invalid execution timeout")

        with tempfile.TemporaryDirectory(prefix="candidate-", dir=self.scratch_root) as temporary:
            root = Path(temporary)
            home = root / "home"
            home.mkdir(mode=0o700)
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(home),
                "LANG": "C.UTF-8",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_TERMINAL_PROMPT": "0",
                "DOCKER_CONFIG": str(home),
            }

            def git(cwd: Path, *args: str) -> bytes:
                result = subprocess.run(
                    ["git", "-C", str(cwd), "-c", "core.hooksPath=/dev/null", *args],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    check=True,
                    timeout=60,
                )
                return result.stdout

            def docker(*args: str, timeout: int = 30, capture: bool = False) -> subprocess.CompletedProcess:
                return subprocess.run(
                    ["docker", *args],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    timeout=timeout,
                )

            try:
                if git(self.source_repo, "rev-parse", "HEAD").decode().strip() != requirement.base_sha:
                    raise ValueError("Trusted source revision changed")
                image = docker("image", "inspect", self.image, capture=True)
                if image.returncode:
                    raise ValueError("Approved sandbox image unavailable")
                self._check_image(image.stdout)
                clone = root / "repo"
                git(root, "clone", "-q", "--no-local", "--no-checkout", "--no-tags", str(self.source_repo), str(clone))
                git(clone, "checkout", "-q", "-b", "candidate", requirement.base_sha)
                for item in proposal.files:
                    path = checked_path(clone, item.path)
                    if path.exists() and (not path.is_file() or stat.S_IMODE(path.stat().st_mode) & 0o111):
                        raise ValueError("File type or mode change forbidden")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(item.content, encoding="utf-8")
                    path.chmod(0o644)
                git(clone, "add", "--", *paths)
                raw = git(clone, "diff", "--cached", "--raw", "--no-renames", "-z").decode().split("\0")
                actual = []
                if raw[-1] or len(raw) % 2 != 1:
                    raise ValueError("Unexpected Git change records")
                for metadata, name in zip(raw[0:-1:2], raw[1:-1:2]):
                    old, new, _, _, status = metadata.split()
                    if old not in (":000000", ":100644") or new != "100644" or status not in ("A", "M"):
                        raise ValueError("Unexpected file mode, type or status")
                    actual.append(name)
                if len(actual) != len(paths) or set(actual) != set(paths):
                    raise ValueError("Exact proposal changes required")
                git(
                    clone,
                    "-c",
                    "user.name=QA Hub Candidate",
                    "-c",
                    "user.email=candidate@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "-qm",
                    "Isolated delivery candidate",
                )
                revision = git(clone, "rev-parse", "HEAD").decode().strip()
                if not valid_sha(revision) or git(
                    clone, "rev-list", "--parents", "-n", "1", revision
                ).decode().split() != [revision, requirement.base_sha]:
                    raise ValueError("Candidate parent mismatch")
                bundle = root / "candidate.bundle"
                git(clone, "bundle", "create", str(bundle), "refs/heads/candidate", "^" + requirement.base_sha)
                if bundle.stat().st_size > _MAX_BUNDLE:
                    raise ValueError("Candidate-only bundle too large")

                # Export only tracked objects, never clone .git, source config,
                # ignored local files, or host environment into the container.
                archive = git(clone, "archive", "--format=tar", revision)
                tar_path = root / "snapshot.tar"
                tar_path.write_bytes(archive)
                workspace = root / "snapshot"
                workspace.mkdir(mode=0o755)
                with tarfile.open(tar_path, "r") as tree:
                    members = tree.getmembers()
                    if any(not (m.isfile() or m.isdir()) for m in members):
                        raise ValueError("Nonregular snapshot member")
                    tree.extractall(workspace, members=members, filter="data")
                for test in self.test_paths:
                    if not checked_path(workspace, test).is_file():
                        raise ValueError("Focused test missing in exact candidate")
                report = root / "report.xml"
                report.touch(mode=0o600)
                report.chmod(0o666)
                name = "autosdlc-" + uuid.uuid4().hex
                argv = [
                    "create",
                    "--name",
                    name,
                    "--pull=never",
                    "--network=none",
                    "--read-only",
                    "--user=65534:65534",
                    "--cap-drop=ALL",
                    "--security-opt=no-new-privileges",
                    "--ipc=none",
                    "--pids-limit=128",
                    "--memory=1g",
                    "--memory-swap=1g",
                    "--cpus=1",
                    "--log-driver=none",
                    "--ulimit",
                    "fsize=20000000:20000000",
                    "--no-healthcheck",
                    "--tmpfs",
                    "/tmp:rw,noexec,nosuid,nodev,size=128m,mode=1777",
                    "--mount",
                    f"type=bind,src={workspace},dst=/workspace,readonly",
                    "--mount",
                    f"type=bind,src={report},dst=/report.xml",
                    "--workdir",
                    "/workspace",
                    "--env",
                    "HOME=/tmp",
                    "--env",
                    "PYTHONDONTWRITEBYTECODE=1",
                    "--env",
                    "PYTHONNOUSERSITE=1",
                    "--env",
                    "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
                    "--entrypoint",
                    "python",
                    self.image,
                    "-m",
                    "pytest",
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    "--junitxml=/report.xml",
                    *self.test_paths,
                ]
                try:
                    if docker(*argv).returncode:
                        raise ValueError("Sandbox container creation failed")
                    result = docker("start", "--attach", name, timeout=budget.timeout_seconds)
                    state_result = docker("inspect", name, capture=True)
                    if state_result.returncode:
                        raise ValueError("Container state unavailable")
                    try:
                        state = json.loads(state_result.stdout)[0]["State"]
                        if (
                            state["Running"] is not False
                            or state["OOMKilled"] is not False
                            or state["Status"] != "exited"
                            or state["ExitCode"] != result.returncode
                        ):
                            raise ValueError("Container process did not exit as reported")
                    except (KeyError, TypeError, IndexError) as exc:
                        raise ValueError("Malformed container state") from exc
                finally:
                    # Detached work must not outlive a timeout or cancellation.
                    # Failure to confirm removal blocks all evidence/publication.
                    if docker("rm", "-f", name).returncode:
                        raise ValueError("Sandbox container removal failed")
                with os.fdopen(os.open(report, os.O_RDONLY | os.O_NOFOLLOW), "rb") as handle:
                    if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                        raise ValueError("JUnit is not a regular file")
                    raw_report = handle.read(_MAX_REPORT + 1)
                evidence = evaluate_junit(raw_report, revision=revision, run_id=name, exit_code=result.returncode)
                if not evidence.passed or not self._covers_tests(evidence.case_ids):
                    raise ValueError("Focused evidence failed or omitted declared test paths")
                final = self.scratch_root / (revision + ".bundle")
                # Exclusive creation, never clobber an existing attestation artifact.
                with final.open("xb") as destination:
                    destination.write(bundle.read_bytes())
                return CandidateResult(
                    revision, paths, SandboxTestResult(revision, name, raw_report, result.returncode)
                )
            except (subprocess.SubprocessError, OSError, tarfile.TarError) as exc:
                raise ValueError("Restricted candidate execution failed") from exc

    def _check_image(self, raw: bytes) -> None:
        try:
            images = json.loads(raw)
            if not isinstance(images, list) or len(images) != 1:
                raise ValueError("Expected exactly one local approved image")
            config = images[0]["Config"]
            if self.image not in images[0]["RepoDigests"] or config.get("Volumes"):
                raise ValueError("Image identity mismatch or implicit writable volume")
            names = [entry.split("=", 1)[0] for entry in config.get("Env", [])]
            if len(names) != len(set(names)) or set(names) - _SAFE_IMAGE_ENV:
                raise ValueError("Image environment contains unapproved variables")
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("Invalid local image configuration") from exc

    def _covers_tests(self, case_ids: tuple[tuple[str, str], ...]) -> bool:
        # pytest's junit family encodes the test module then optional class.
        modules = [path[:-3].replace("/", ".") for path in self.test_paths]
        return all(any(cls == module or cls.startswith(module + ".") for cls, _ in case_ids) for module in modules)
