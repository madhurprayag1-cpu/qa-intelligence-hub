"""Review-only native transport/identity refusal controls."""

import base64
import hashlib
import io
import json
import sys
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import native_family_diagnostic as diag
import check_semantic_release as release

SHA = "a" * 40


def fake_archive():
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("pytest-report.xml", b"xml")
        archive.writestr("pytest-case-evidence.jsonl", b"events")
        archive.writestr("case-evidence-manifest.json", json.dumps({"passed": 1}))
    return raw.getvalue()


def setup_native(monkeypatch):
    monkeypatch.setattr(diag, "exact_ci_attempt", lambda sha: (33, 1))
    monkeypatch.setattr(release, "artifact", lambda *args: fake_archive())
    monkeypatch.setattr(release, "make_manifest", lambda *args, **kw: {"passed": 1})


def test_exact_api_blob_ref_and_bytes(monkeypatch):
    raw = b"reviewed"
    blob = hashlib.sha1(b"blob 8\0" + raw).hexdigest()
    monkeypatch.setattr(
        release,
        "gh_json",
        lambda endpoint: {
            "type": "file",
            "path": "x.py",
            "encoding": "base64",
            "sha": blob,
            "size": len(raw),
            "content": base64.b64encode(raw).decode(),
        },
    )
    assert diag.source_blob(SHA, "x.py") == blob
    monkeypatch.setattr(
        release,
        "gh_json",
        lambda endpoint: {
            "type": "file",
            "path": "x.py",
            "encoding": "base64",
            "sha": "f" * 40,
            "size": len(raw),
            "content": base64.b64encode(raw).decode(),
        },
    )
    with pytest.raises(release.Blocked):
        diag.source_blob(SHA, "x.py")


def test_actual_archive_binding_and_no_release_claim(monkeypatch):
    setup_native(monkeypatch)
    monkeypatch.setattr(diag, "source_blob", lambda *args: "f" * 40)
    result = diag.diagnostic(SHA)
    assert result["review_only"] is True
    assert result["release_authorized"] is False
    assert result["backend"]["run_id"] == 33
    assert result["backend"]["report_sha256"] == hashlib.sha256(b"xml").hexdigest()
    assert result["families"]["threshold"]["status"] == "unavailable"
    assert result["families"]["db_seats"]["status"] == "unavailable"
    assert result["families"]["authz"]["status"] == "unavailable"


def test_stale_manifest_blocks(monkeypatch):
    setup_native(monkeypatch)
    monkeypatch.setattr(release, "make_manifest", lambda *args, **kw: {"passed": 2})
    with pytest.raises(release.Blocked):
        diag.diagnostic(SHA)


def test_wrong_sha_rejected():
    with pytest.raises(release.Blocked):
        diag.diagnostic("main")


def test_db_missing_duplicate_and_unrelated_property():
    # A foreign property must not count as proof.
    xml = b'<testsuite><testcase classname="other" name="test"><properties><property name="qa_db_seat_boundary_v1" value="{}"/></properties></testcase></testsuite>'
    result = diag.db_family(xml)
    assert result["status"] == "blocked"
    assert result["conformant"] == 0


def test_malformed_family_sources_and_raw_gate_block(monkeypatch):
    setup_native(monkeypatch)
    monkeypatch.setattr(
        diag, "source_blob", lambda _, path: (diag.GATE_SOURCE_FILES | diag.DB_SOURCE_FILES).get(path, "f" * 40)
    )
    result = diag.diagnostic(SHA)
    assert result["families"]["threshold"]["status"] == "blocked"
    assert result["families"]["db_seats"]["status"] == "blocked"
    assert result["release_authorized"] is False


def test_ambiguous_archive_member_blocks(monkeypatch):
    setup_native(monkeypatch)
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as archive:
        archive.writestr("pytest-report.xml", b"xml")
        archive.writestr("test-results/pytest-report.xml", b"xml")
    monkeypatch.setattr(release, "artifact", lambda *args: raw.getvalue())
    with pytest.raises(release.Blocked):
        diag.diagnostic(SHA)


@pytest.mark.parametrize("expected", [{"passed": True}, {"passed": 1.0}, {"passed": 1, "extra": {"a": 1}}])
def test_manifest_type_or_shape_substitution_blocks(monkeypatch, expected):
    setup_native(monkeypatch)
    monkeypatch.setattr(release, "make_manifest", lambda *args, **kw: expected)
    with pytest.raises(release.Blocked):
        diag.diagnostic(SHA)


@pytest.mark.parametrize(
    "error",
    [
        zipfile.BadZipFile("untrusted marker"),
        ET.ParseError("untrusted marker"),
        subprocess.TimeoutExpired("untrusted marker", 90),
        RecursionError("untrusted marker"),
    ],
)
def test_cli_normalizes_malformed_transport_and_parser_errors(monkeypatch, capsys, error):
    monkeypatch.setattr(sys, "argv", ["native_family_diagnostic", "--sha", SHA])

    def fail(_sha):
        raise error

    monkeypatch.setattr(diag, "diagnostic", fail)
    assert diag.main() == 1
    assert capsys.readouterr().out == "Native family review diagnostic BLOCKED\n"


def test_db_synthetic_four_case_junit_and_incomplete_or_duplicate():
    # Synthetic adapter control, not actual PostgreSQL native evidence.
    root = ET.Element("testsuite")
    for nodeid, (operation, seats) in diag.CASES.items():
        case = ET.SubElement(
            root, "testcase", classname="tests.database.test_check_constraints", name=nodeid.split("::")[1]
        )
        props = ET.SubElement(case, "properties")
        accepted = 0 <= seats <= 10
        observation = {
            "version": 1,
            "dialect": "postgresql",
            "operation": operation,
            "available_seats": seats,
            "total_seats": 10,
            "accepted": accepted,
            "sqlstate": None if accepted else "23514",
            "constraint": None if accepted else "ck_flights_available_seats_within_capacity",
        }
        payload = {
            "nodeid": nodeid,
            "source": {"path": diag.SOURCE, "line": 334 if operation == "insert" else 354},
            "observation": observation,
        }
        ET.SubElement(props, "property", name=diag.PROPERTY, value=json.dumps(payload))
    assert diag.db_family(ET.tostring(root)) == {"status": "conformant_review_only", "required": 4, "conformant": 4}
    last = root[-1]
    root.remove(last)
    assert diag.db_family(ET.tostring(root))["status"] == "blocked"
    root.append(last)
    root.append(last)
    assert diag.db_family(ET.tostring(root))["status"] == "blocked"


def test_threshold_requires_both_exact_source_blobs(monkeypatch):
    setup_native(monkeypatch)
    # Exact instrumented test, changed helper must not invoke gate oracle.
    monkeypatch.setattr(
        diag, "source_blob", lambda _, path: diag.CAPTURE_SOURCE_BLOB if path == diag.GATE_SOURCE else "0" * 40
    )
    monkeypatch.setattr(diag, "evaluate_raw_family", lambda *args: pytest.fail("unreviewed source used"))
    assert diag.diagnostic(SHA)["families"]["threshold"]["status"] == "unavailable"


def test_nested_manifest_type_substitution_blocks(monkeypatch):
    setup_native(monkeypatch)
    original = release.document
    monkeypatch.setattr(
        release,
        "document",
        lambda data: {"passed": 1, "nested": {"count": True}} if data == b'{"passed": 1}' else original(data),
    )
    monkeypatch.setattr(release, "make_manifest", lambda *args, **kw: {"passed": 1, "nested": {"count": 1}})
    with pytest.raises(release.Blocked):
        diag.diagnostic(SHA)
