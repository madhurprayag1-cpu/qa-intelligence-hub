"""QA and quality-gate router hardening (roadmap P1-9, P2-12, P1-1, P2-9).

Business rules pinned here:
- P1-9: the test runner is a simulation. Its response says so (mode "simulated",
  persisted false, no history run ID) and it never touches the database, so
  quality-gate history holds only real evaluations.
- P2-12: a request never builds the capability catalog (no pytest, no file
  writes). Without the prebuilt catalog the catalog routes answer 503, and the
  catalog file is read once and cached until it changes.
- P1-1: a quality-gate history DB failure answers 503 and is logged with the
  request ID, instead of a success with a run ID that was never saved, an empty
  list, or a 404.
- P2-9: list sizes have an upper bound and free-text inputs a maximum length.
"""

import json
import logging
import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import catalog_manager
from app.db.database import Base, get_db
from app.main import app
from app.models.quality_gate_run import QualityGateRunModel
from app.routers import qa as qa_router
from app.routers.qa import _common as qa_common
from app.routers.qa import catalog as qa_catalog
from tests.helpers.sessions import _qa_staff_session  # noqa: F401  (autouse fixture: QA staff session)


@pytest.fixture
def override_db():
    """Swap get_db for one test and restore whatever override was active before."""
    had_previous = get_db in app.dependency_overrides
    previous = app.dependency_overrides.get(get_db)

    def install(dependency):
        app.dependency_overrides[get_db] = dependency

    yield install
    if had_previous:
        app.dependency_overrides[get_db] = previous
    else:
        app.dependency_overrides.pop(get_db, None)


class _BrokenSession:
    """A session whose every database call fails like an unreachable Postgres."""

    def __init__(self):
        self.rolled_back = False

    def _fail(self, *args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("database unavailable"))

    add = lambda self, *args, **kwargs: None  # noqa: E731 - adding to a session does not hit the DB
    commit = _fail
    execute = _fail

    def rollback(self):
        self.rolled_back = True


# ---------------------------------------------------------------------------
# P1-9: simulated test runner
# ---------------------------------------------------------------------------


def test_simulated_runner_is_labelled_and_never_opens_a_db_session(client: TestClient, override_db):
    opened = []

    def recording_db():
        opened.append(True)
        yield _BrokenSession()

    override_db(recording_db)
    resp = client.post(
        "/qa/test-runner/execute",
        json={"layer": "database", "evaluate_quality_gate": True, "policy_name": "PRODUCTION_STRICT"},
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["mode"] == "simulated"
    assert data["persisted"] is False
    assert data["quality_gate"]["run_id"] is None
    assert data["quality_gate"]["simulated"] is True
    assert opened == []


def test_simulated_runner_adds_nothing_to_quality_gate_history(client: TestClient, override_db):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    def sqlite_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    override_db(sqlite_db)
    resp = client.post("/qa/test-runner/execute", json={"layer": "all", "evaluate_quality_gate": True})
    assert resp.status_code == 200

    with Session() as db:
        assert db.scalar(select(func.count()).select_from(QualityGateRunModel)) == 0
    assert client.get("/quality-gate/runs").json() == []


# ---------------------------------------------------------------------------
# P2-12: no pytest or file writes inside a request
# ---------------------------------------------------------------------------


@pytest.fixture
def missing_catalog(monkeypatch, tmp_path):
    """Point the router at a catalog that is not deployed and fail loudly if a request tries to build one."""

    def must_not_build(*args, **kwargs):
        raise AssertionError("a request tried to build the capability catalog")

    monkeypatch.setattr(catalog_manager, "collect_all_capabilities", must_not_build)
    monkeypatch.setattr(catalog_manager, "generate_and_save_catalogs", must_not_build)
    # The catalog loader and its cache live in app.routers.qa.catalog (gap review S22).
    monkeypatch.setattr(qa_common, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(qa_catalog, "_MASTER_CATALOG_PATH", tmp_path / "missing.json")
    return tmp_path


@pytest.mark.parametrize("path", ["/qa/catalog", "/qa/catalog/summary", "/qa/capabilities"])
def test_missing_catalog_is_503_without_building_it(client: TestClient, missing_catalog, path):
    resp = client.get(path)

    assert resp.status_code == 503
    assert resp.json()["detail"].startswith("Capability catalog unavailable")
    assert list(missing_catalog.iterdir()) == []


def test_layers_view_falls_back_without_building_catalog(client: TestClient, missing_catalog):
    resp = client.get("/qa/layers?include_all=true")

    assert resp.status_code == 200
    data = resp.json()
    assert data["total_layers"] == len(data["layers"]) == 12
    assert {layer["test_count"] for layer in data["layers"]} == {0}, "a count without a catalog is a typed number"
    assert data["total_tests"] == 0
    assert "total_capabilities" not in data
    assert list(missing_catalog.iterdir()) == []


@pytest.mark.parametrize("summary", [{}, {"by_layer": None}, {"by_layer": {"UNIT": 3}}], ids=["none", "null", "one"])
def test_layer_without_a_catalog_count_is_zero(client: TestClient, missing_catalog, summary):
    (missing_catalog / "missing.json").write_text(json.dumps({"summary": summary, "capabilities": []}))

    data = client.get("/qa/layers?include_all=true").json()

    counts = {layer["id"]: layer["test_count"] for layer in data["layers"] if layer["test_count"]}
    assert counts == ({"unit": 3} if summary.get("by_layer") else {})
    assert data["total_capabilities"] == sum(counts.values())


def test_catalog_is_read_once_and_reloaded_when_it_changes(monkeypatch, tmp_path):
    cat = tmp_path / "master_catalog.json"
    cat.write_text(json.dumps({"summary": {"total_capabilities": 1}, "capabilities": [{"id": "A"}]}))
    monkeypatch.setattr(qa_catalog, "_MASTER_CATALOG_PATH", cat)
    monkeypatch.setattr(qa_catalog, "_catalog_cache", None)

    first = qa_catalog._load_master_catalog()
    assert qa_router._catalog_cache[1] is first, "the package exposes the live cache"
    assert first["capabilities"] == [{"id": "A"}]

    def must_not_reread(*args, **kwargs):
        raise AssertionError("unchanged catalog was read again")

    with monkeypatch.context() as m:
        m.setattr(qa_catalog.json, "load", must_not_reread)
        assert qa_catalog._load_master_catalog() is first

    cat.write_text(json.dumps({"summary": {}, "capabilities": [{"id": "B"}]}))
    stat = cat.stat()
    os.utime(cat, (stat.st_atime, stat.st_mtime + 10))
    assert qa_catalog._load_master_catalog()["capabilities"] == [{"id": "B"}]


def test_unreadable_catalog_is_503(client: TestClient, missing_catalog):
    (missing_catalog / "missing.json").write_text("{not json")

    resp = client.get("/qa/catalog")

    assert resp.status_code == 503


# ---------------------------------------------------------------------------
# P1-1: quality-gate history DB errors
# ---------------------------------------------------------------------------

EVALUATE_PAYLOAD = {"policy_name": "PRODUCTION_STRICT", "total_tests": 10, "passed_tests": 10, "failed_tests": 0}


def test_evaluate_db_failure_is_503_rolled_back_and_logged(client: TestClient, override_db, caplog):
    session = _BrokenSession()

    def broken_db():
        yield session

    override_db(broken_db)
    with caplog.at_level(logging.ERROR, logger="qahub.quality_gate"):
        resp = client.post(
            "/quality-gate/evaluate", json=EVALUATE_PAYLOAD, headers={"X-Request-ID": "req-p1-1-evaluate"}
        )

    assert resp.status_code == 503
    assert "run_id" not in resp.json()
    assert session.rolled_back is True
    assert any("req-p1-1-evaluate" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("path", ["/quality-gate/runs", "/quality-gate/runs/QG-RUN-ANY"])
def test_history_read_db_failure_is_503(client: TestClient, override_db, path):
    def broken_db():
        yield _BrokenSession()

    override_db(broken_db)
    resp = client.get(path)

    assert resp.status_code == 503
    assert resp.json()["detail"] == "Quality gate history is temporarily unavailable"


# ---------------------------------------------------------------------------
# P2-9: list bounds and input caps
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/quality-gate/runs?limit=201",
        "/quality-gate/runs?limit=0",
        "/qa/catalog?limit=201",
        "/qa/capabilities?limit=201",
        "/qa/tests?limit=201",
        "/qa/runs?limit=101",
        "/qa/runs/ANY/tests?limit=201",
        "/qa/evidence/latest?limit=501",
        "/qa/production/incidents?limit=201",
        "/qa/catalog?search=" + "x" * 201,
        "/quality-gate/runs?policy=" + "x" * 101,
    ],
)
def test_list_params_have_upper_bounds(client: TestClient, path):
    assert client.get(path).status_code == 422


def test_max_page_size_is_still_accepted(client: TestClient):
    assert client.get("/quality-gate/runs?limit=200").status_code == 200
    resp = client.get("/qa/catalog?limit=200")
    assert resp.status_code == 200
    assert resp.json()["limit"] == 200


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/quality-gate/evaluate", {**EVALUATE_PAYLOAD, "policy_name": "x" * 101}),
        ("/qa/test-runner/execute", {"layer": "database", "tag": "x" * 101}),
        ("/qa/test-runner/execute", {"layer": "database", "files": ["a.py"] * 201}),
        ("/qa/regression/impact", {"changed_files": ["x" * 501]}),
        ("/qa/reporting/release-report", {"violations": ["x" * 5001]}),
        ("/qa/requirements/analyze", {"requirement": "x" * 5001}),
        ("/qa/production/observations", {"signal": "probe", "status": "OK", "summary": "x" * 5001}),
        ("/qa/self-heal/selector", {"broken_selector": "x" * 2001, "dom_snippet": "<div></div>"}),
    ],
)
def test_free_text_inputs_have_max_length(client: TestClient, path, payload):
    assert client.post(path, json=payload).status_code == 422
