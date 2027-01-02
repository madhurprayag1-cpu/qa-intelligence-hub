"""A domain query sees its own knowledge or explicitly shared knowledge, nothing untagged."""

import json

from mcp_server import call_tool, handle_jsonrpc
from rag import RAGPipeline


def _pipeline() -> RAGPipeline:
    p = RAGPipeline()
    p.ingest_document("air", "Checked baggage allowance is 23kg for airline passengers.", domain="airline")
    p.ingest_document("bank", "Checked baggage allowance is 99kg for fintech vaults.", domain="fintech")
    p.ingest_document("untagged", "Checked baggage allowance is 77kg from an untagged source.")
    p.ingest_document("shared", "Checked baggage allowance policy is shared.", metadata={"shared": True})
    return p


def _docs(p, domain):
    return {
        c.metadata.get("domain") or c.document_id
        for c, _ in p.retrieve("checked baggage allowance", k=10, domain=domain)
    }


def test_untagged_chunk_is_not_returned_for_a_domain_query():
    ids = {c.document_id for c, _ in _pipeline().retrieve("checked baggage allowance", k=10, domain="airline")}
    assert "untagged" not in ids


def test_other_domain_chunk_is_not_returned():
    ids = {c.document_id for c, _ in _pipeline().retrieve("checked baggage allowance", k=10, domain="airline")}
    assert "bank" not in ids and "air" in ids


def test_explicitly_shared_chunk_is_returned():
    ids = {c.document_id for c, _ in _pipeline().retrieve("checked baggage allowance", k=10, domain="airline")}
    assert "shared" in ids


def test_query_without_domain_keeps_searching_everything():
    ids = {c.document_id for c, _ in _pipeline().retrieve("checked baggage allowance", k=10)}
    assert {"air", "bank", "untagged", "shared"} <= ids


def test_shared_flag_must_be_exactly_true():
    p = RAGPipeline()
    p.ingest_document("x", "Checked baggage allowance text.", metadata={"shared": "yes"})
    assert p.retrieve("checked baggage allowance", k=5, domain="airline") == []


def test_mcp_rag_tool_uses_registered_domain_knowledge():
    res = call_tool("query_rag_knowledge", {"query": "What is the checked baggage allowance?", "domain": "airline"})
    assert res["status"] == "success"
    assert res["result"]["retrieved_count"] >= 1


def test_mcp_rag_tool_does_not_answer_airline_question_from_another_domain():
    res = call_tool("query_rag_knowledge", {"query": "What is the checked baggage allowance?", "domain": "fintech"})
    assert all("airline" not in str(c).lower() for c in res["result"]["citations"])


def test_mcp_rag_tool_rejects_unknown_domain():
    response = handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "query_rag_knowledge", "arguments": {"query": "baggage", "domain": "nope"}},
        }
    )
    assert response["result"]["isError"] is True
    assert "Unknown domain" in response["result"]["content"][0]["text"]
    json.dumps(response)
