"""Python and Node versions must agree across CI, Render, Docker and Vercel.

CI (.github/workflows/ci.yml) is the source of truth. Gap review S21.
"""
import json
import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


def _read(rel):
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def _major_minor(version):
    match = re.match(r"\s*(\d+)\.(\d+)", str(version))
    assert match, f"not a Python version: {version!r}"
    return f"{match.group(1)}.{match.group(2)}"


def _node_major(version):
    match = re.search(r"(\d+)", str(version))
    assert match, f"not a Node version: {version!r}"
    return match.group(1)


def _ci_setup_values(action, key):
    workflow = yaml.safe_load(_read(".github/workflows/ci.yml"))
    values = set()
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            if str(step.get("uses", "")).startswith(f"actions/{action}@"):
                values.add(str(step.get("with", {}).get(key)))
    return values


@pytest.fixture(scope="module")
def ci_python():
    values = {_major_minor(v) for v in _ci_setup_values("setup-python", "python-version")}
    assert len(values) == 1, f"ci.yml uses more than one Python version: {values}"
    return values.pop()


@pytest.fixture(scope="module")
def ci_node():
    values = {_node_major(v) for v in _ci_setup_values("setup-node", "node-version")}
    assert len(values) == 1, f"ci.yml uses more than one Node version: {values}"
    return values.pop()


def test_python_version_file_matches_ci(ci_python):
    assert _major_minor(_read(".python-version")) == ci_python


def test_nvmrc_matches_ci(ci_node):
    assert _node_major(_read(".nvmrc")) == ci_node


def test_frontend_dockerfile_node_matches_ci(ci_node):
    images = re.findall(r"^FROM\s+node:(\S+)", _read("docker/frontend.Dockerfile"), re.M)
    assert images, "docker/frontend.Dockerfile has no node base image"
    assert {_node_major(tag) for tag in images} == {ci_node}


def test_backend_dockerfile_python_matches_ci(ci_python):
    images = re.findall(r"^FROM\s+python:(\S+)", _read("docker/backend.Dockerfile"), re.M)
    assert images, "docker/backend.Dockerfile has no python base image"
    assert {_major_minor(tag) for tag in images} == {ci_python}


def test_render_python_matches_ci(ci_python):
    """Render reads .python-version from rootDir unless PYTHON_VERSION overrides it."""
    for service in yaml.safe_load(_read("render.yaml"))["services"]:
        if service.get("runtime") != "python":
            continue
        root = REPO_ROOT / service.get("rootDir", ".")
        assert (root / ".python-version").is_file(), f"no .python-version in {root}"
        assert _major_minor((root / ".python-version").read_text()) == ci_python
        for env in service.get("envVars", []):
            if env.get("key") == "PYTHON_VERSION":
                assert _major_minor(env["value"]) == ci_python


@pytest.mark.parametrize("rel", ["package.json", "frontend/package.json"])
def test_package_json_engines_match_ci(rel, ci_node):
    engines = json.loads(_read(rel)).get("engines", {})
    if "node" not in engines:
        pytest.skip(f"{rel} sets no engines.node")
    assert _node_major(engines["node"]) == ci_node


@pytest.mark.parametrize("rel", ["vercel.json", "frontend/vercel.json"])
def test_vercel_node_runtimes_match_ci(rel, ci_node):
    """Vercel takes Python from .python-version; only a nodejsNN runtime can drift here."""
    path = REPO_ROOT / rel
    if not path.is_file():
        pytest.skip(f"{rel} not present")
    for name, fn in json.loads(path.read_text()).get("functions", {}).items():
        match = re.search(r"nodejs(\d+)", fn.get("runtime", ""))
        if match:
            assert match.group(1) == ci_node, name
