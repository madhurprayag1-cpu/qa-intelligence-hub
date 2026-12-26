"""Python and Node versions must agree across CI, Render, Docker, Vercel and the docs.

CI (.github/workflows/ci.yml) is the source of truth. Gap review S21.
"""

import json
import re
from pathlib import Path

import pytest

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
    """Values of `key` in ci.yml (regex, so the test needs no PyYAML in CI)."""
    text = _read(".github/workflows/ci.yml")
    assert f"actions/{action}@" in text, f"ci.yml does not use actions/{action}"
    return {m.strip().strip("'\"") for m in re.findall(rf"^\s*{re.escape(key)}:\s*(\S+)", text, re.M)}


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
    text = _read("render.yaml")
    assert re.search(r"^\s*runtime:\s*python\s*$", text, re.M), "render.yaml has no python service"
    roots = re.findall(r"^\s*rootDir:\s*(\S+)", text, re.M) or ["."]
    for root in roots:
        path = REPO_ROOT / root.strip("'\"") / ".python-version"
        assert path.is_file(), f"no .python-version at {path}"
        assert _major_minor(path.read_text()) == ci_python
    for value in re.findall(r"key:\s*PYTHON_VERSION\s*\n\s*value:\s*(\S+)", text):
        assert _major_minor(value.strip("'\"")) == ci_python


@pytest.mark.parametrize("rel", ["package.json", "frontend/package.json"])
def test_package_json_engines_match_ci(rel, ci_node):
    engines = json.loads(_read(rel)).get("engines", {})
    # No engines.node pin is allowed; a pin must match CI. (No skip: the release
    # gate counts skipped tests as not passed.)
    if "node" in engines:
        assert _node_major(engines["node"]) == ci_node


@pytest.mark.parametrize("rel", ["vercel.json", "frontend/vercel.json"])
def test_vercel_node_runtimes_match_ci(rel, ci_node):
    """Vercel takes Python from .python-version; only a nodejsNN runtime can drift here."""
    path = REPO_ROOT / rel
    if not path.is_file():
        return  # no file, nothing can drift (a skip would count against the release gate)
    for name, fn in json.loads(path.read_text()).get("functions", {}).items():
        match = re.search(r"nodejs(\d+)", fn.get("runtime", ""))
        if match:
            assert match.group(1) == ci_node, name


@pytest.mark.parametrize("rel", ["docs/ARCHITECTURE.md", "docs/ROADMAP.md"])
def test_docs_python_version_matches_python_version_file(rel):
    documented = set(re.findall(r"\bPython (\d+\.\d+)", _read(rel)))
    assert documented == {_major_minor(_read(".python-version"))}


def test_architecture_postgres_versions_match_ci_and_compose():
    ci = set(re.findall(r"^\s*image:\s*postgres:(\d+)", _read(".github/workflows/ci.yml"), re.M))
    compose = set(re.findall(r"^\s*image:\s*postgres:(\d+)", _read("docker/compose.portfolio.yaml"), re.M))
    assert len(ci) == len(compose) == 1
    text = _read("docs/ARCHITECTURE.md")
    assert set(re.findall(r"PostgreSQL (\d+) in CI", text)) == ci
    assert set(re.findall(r"PostgreSQL (\d+) in Docker Compose", text)) == compose
