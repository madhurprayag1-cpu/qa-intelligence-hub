"""Review-only native transport/identity refusal controls."""

import base64
import hashlib
import io
import json
import sys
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
