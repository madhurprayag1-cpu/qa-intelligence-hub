"""Acceptance tests for the synthetic TELECOM-VOICEMAIL-01 knowledge document.

Each test maps to one acceptance criterion (AC1 to AC4) of the requirement.
"""

from collections import Counter

from domains.telecom.knowledge import TELECOM_KNOWLEDGE_DOCS, get_telecom_rag_docs

VOICEMAIL_ID = "TELECOM-VOICEMAIL-01"


def _get_voicemail_doc():
    matches = [d for d in get_telecom_rag_docs() if d.get("document_id") == VOICEMAIL_ID]
    assert len(matches) == 1, f"expected exactly one {VOICEMAIL_ID} document, found {len(matches)}"
    return matches[0]


def test_ac1_voicemail_document_is_listed():
    doc = _get_voicemail_doc()
    assert doc["domain"] == "telecom"


def test_ac2_voicemail_metadata_limits():
    metadata = _get_voicemail_doc()["metadata"]
    assert metadata["max_messages"] == 20
    assert metadata["retention_days"] == 14


def test_ac3_voicemail_text_mentions_greeting_limit_and_synthetic():
    text = _get_voicemail_doc()["text"].lower()
    assert "30 second" in text or "30-second" in text
    assert "synthetic" in text


def test_ac4_document_ids_are_unique():
    ids = [d["document_id"] for d in TELECOM_KNOWLEDGE_DOCS]
    duplicates = [i for i, n in Counter(ids).items() if n > 1]
    assert not duplicates, f"duplicate document ids: {duplicates}"
