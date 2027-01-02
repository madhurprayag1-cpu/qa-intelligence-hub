"""The decoded evidence run is reused while its files are unchanged (real CI runs hold thousands of records)."""

import json
import os

from app.core import evidence_explorer


def _write(path, run_id):
    path.write_text(json.dumps({"run_id": run_id, "records": [{"test_id": "t1"}]}), encoding="utf-8")


def test_unchanged_file_is_decoded_once_and_a_changed_file_is_decoded_again(tmp_path, monkeypatch):
    evidence_explorer._LOAD_CACHE.clear()
    calls = []
    real = evidence_explorer._load_evidence_file_uncached

    def counting(path):
        calls.append(path)
        return real(path)

    monkeypatch.setattr(evidence_explorer, "_load_evidence_file_uncached", counting)
    target = tmp_path / "RUN-CI-1-AAAAAAAA.json"
    _write(target, "RUN-CI-1-AAAAAAAA")

    first = evidence_explorer._load_evidence_file(target)
    second = evidence_explorer._load_evidence_file(target)
    assert first is second
    assert len(calls) == 1

    _write(target, "RUN-CI-2-BBBBBBBB")
    os.utime(target, ns=(1, 2_000_000_000))
    third = evidence_explorer._load_evidence_file(target)
    assert third["run_id"] == "RUN-CI-2-BBBBBBBB"
    assert len(calls) == 2


def test_an_unreadable_file_is_not_cached_and_returns_none(tmp_path):
    evidence_explorer._LOAD_CACHE.clear()
    target = tmp_path / "RUN-CI-3-CCCCCCCC.json"
    target.write_text("not json", encoding="utf-8")
    assert evidence_explorer._load_evidence_file(target) is None
    assert not evidence_explorer._LOAD_CACHE
