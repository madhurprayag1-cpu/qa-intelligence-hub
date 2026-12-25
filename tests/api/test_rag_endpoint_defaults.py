"""POST /ai/rag/query with its default parameters, over the RAG benchmark cases.

The benchmark (ai-engine/run_rag_benchmark.py) gates the pipeline. These tests ask the
same cases through the public endpoint without ``k`` or ``min_score``, so the gate and
the app cannot drift to different retrieval settings again.
"""

import inspect

import pytest

import app.routers.ai as ai_router
import embedding_eval
import run_rag_benchmark
from rag import RETRIEVAL_MIN_SCORE, RAGPipeline
from rag_dataset import get_evaluation_dataset, keyword_label, keyword_present

CASES = get_evaluation_dataset()


@pytest.fixture
def fresh_index(monkeypatch):
    """The app's own pipeline setup with a fresh index, so documents from other tests do not count."""
    pipeline = RAGPipeline()
    pipeline.bootstrap_registered_domains(ai_router.domain_registry)
    monkeypatch.setattr(ai_router, "_rag_pipeline", pipeline)
    return pipeline


def _ask(client, question: str, domain: str | None) -> dict:
    """Ask with defaults only: no k and no min_score."""
    response = client.post("/ai/rag/query", json={"question": question, "domain": domain or "all"})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_dataset_has_answerable_and_refusal_cases():
    assert len(CASES) == 15
    assert sum(case.expected_refusal for case in CASES) == 6


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_benchmark_case_is_right_with_endpoint_defaults(client, fresh_index, case):
    body = _ask(client, case.query, run_rag_benchmark.case_domain(case))

    assert body["refusal"] is case.expected_refusal
    if case.expected_refusal:
        assert body["confidence"] == "NO_EVIDENCE"
        assert body["citations"] == body["evidence"] == body["similarity_scores"] == []
        assert body["context_text"] == ""
    else:
        missing = [keyword_label(k) for k in case.required_keywords if not keyword_present(k, body["answer"])]
        assert missing == []
        if case.expected_doc_citation:
            assert case.expected_doc_citation in [citation["document_id"] for citation in body["citations"]]


@pytest.mark.parametrize("domain", ["airline", "all"])
def test_off_topic_question_is_refused(client, fresh_index, domain):
    body = _ask(client, "Who won the cricket world cup in 2011?", domain)

    assert body["refusal"] is True
    assert body["citations"] == []


@pytest.mark.parametrize(
    "domain, short_question, fuller_question",
    [
        (
            "airline",
            "What happens if 3DS authentication fails?",
            "What happens to a booking if 3DS card authentication fails?",
        ),
        (
            "fintech",
            "What are the double-entry bookkeeping rules?",
            "How does double-entry bookkeeping record a financial transaction?",
        ),
    ],
)
def test_known_cost_of_the_floor(client, fresh_index, domain, short_question, fuller_question):
    """The floor also refuses some short questions that the documents do answer.

    With the hashed-term embedder no floor separates them from off-topic questions: the 3DS
    question scores 0.18 and "Who won the cricket world cup?" scores 0.23. The floor prefers
    refusing over answering off topic. Asking with more of the document's words works.
    """
    assert _ask(client, short_question, domain)["refusal"] is True
    assert _ask(client, fuller_question, domain)["refusal"] is False


def test_no_evidence_below_the_floor_is_returned(client, fresh_index):
    """At the lower floor this question also returned loosely related chunks."""
    case = next(case for case in CASES if case.id == "RAG-STD-02")
    body = _ask(client, case.query, run_rag_benchmark.case_domain(case))

    assert min(body["similarity_scores"]) >= RETRIEVAL_MIN_SCORE


def test_app_and_benchmark_share_one_similarity_floor():
    benchmark_default = inspect.signature(run_rag_benchmark.query_case).parameters["min_score"].default

    assert RETRIEVAL_MIN_SCORE == 0.25
    assert RAGPipeline.DEFAULT_MIN_SCORE is RETRIEVAL_MIN_SCORE
    assert benchmark_default is RETRIEVAL_MIN_SCORE
    assert embedding_eval.MOCK_RETRIEVAL_MIN_SCORE is RETRIEVAL_MIN_SCORE


@pytest.mark.parametrize(
    "question, refused",
    [("What is the cabin baggage allowance?", False), ("Who won the cricket world cup in 2011?", True)],
    ids=["answered", "refused"],
)
def test_live_question_has_no_refusal_score(client, fresh_index, question, refused):
    """There is no expected outcome for a live question, so the score is null, not 1.0."""
    body = _ask(client, question, "airline")

    assert body["refusal"] is refused
    assert body["truthful_refusal_score"] is None
    # Deprecated field: a documented constant, kept until the next contract change.
    assert body["evaluation"]["truthful_refusal"] == 1.0
