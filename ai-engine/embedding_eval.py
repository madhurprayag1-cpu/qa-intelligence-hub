"""Embeddings for the live LLM evaluation: real Gemini embeddings with a safe mock fallback.

Gap review M12: the live run used to retrieve with the hashed-term mock embedder, so
real retrieval was never measured. ``EmbeddingRun`` gives the run one embedder for the
whole evaluation:

* With a real provider (``GeminiEmbeddingProvider``), every text retrieval needs (the
  corpus chunks, ``RETRIEVAL_DOCUMENT``; the case questions, ``RETRIEVAL_QUERY``) and
  the reference answers (``SEMANTIC_SIMILARITY``) are embedded up front in batched
  calls, so the corpus is embedded once per run and no embedding call happens while
  the model answers. After the cases, the answers (``SEMANTIC_SIMILARITY``) and their
  claims (``FACT_VERIFICATION``) are embedded in one more batched step for the
  embedding metrics.
* Any failure (HTTP 429, 503, a timeout, any other provider error) falls back to
  ``MockEmbeddingProvider`` for everything that has not been scored yet and records
  the reason. Vectors from the two embedders are never mixed in one comparison. A
  fallback never fails the run.

The embedding metrics (``reference_similarity``, ``embedding_groundedness``) are
reported, not gated.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx
from app.core.ai_provider import EmbeddingProvider, MockEmbeddingProvider
from evaluation import Evaluation, embedding_claims, embedding_groundedness, reference_similarity
from rag import RAGPipeline, VectorIndex
from run_rag_benchmark import RETRIEVAL_MIN_SCORE

logger = logging.getLogger("qahub.llm_eval.embeddings")

MOCK_EMBEDDING_NAME = "mock_hashed_terms"
TASK_DOCUMENT = "RETRIEVAL_DOCUMENT"
TASK_QUERY = "RETRIEVAL_QUERY"
TASK_SIMILARITY = "SEMANTIC_SIMILARITY"
TASK_FACT = "FACT_VERIFICATION"
# Retrieval similarity floor per embedder. The mock's value is the benchmark's own
# (run_rag_benchmark.RETRIEVAL_MIN_SCORE). Real embeddings score unrelated texts far higher than
# the hashed-term mock does, so they need a higher floor; 0.6 is an uncalibrated start:
# each case report records ``top_similarity`` so the owner can tune it
# (LIVE_LLM_EVAL_EMBEDDING_MIN_SCORE) from real runs.
MOCK_RETRIEVAL_MIN_SCORE = RETRIEVAL_MIN_SCORE
REAL_RETRIEVAL_MIN_SCORE = 0.6
STAGE_RETRIEVAL = "retrieval"
STAGE_METRICS = "metrics"
# Errors an embedding provider can raise; ProviderUnavailableError is an httpx.HTTPError.
_PROVIDER_ERRORS = (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, OSError)
_MAX_REASON_CHARS = 200


def _reason(err: BaseException) -> str:
    """Short, secret-free reason: ProviderUnavailableError's message, else the error type."""
    if isinstance(err, httpx.HTTPError) and hasattr(err, "reason"):
        text = str(err)
    else:
        text = type(err).__name__
    return " ".join(text.split())[:_MAX_REASON_CHARS]


class _RecordingEmbedder(MockEmbeddingProvider):
    """Mock embedder that remembers every text it was asked for (to learn the corpus chunks)."""

    def __init__(self) -> None:
        super().__init__()
        self.texts: List[str] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.texts.extend(texts)
        return super().embed(texts)


class _CachedEmbedder(EmbeddingProvider):
    """Serves vectors embedded up front; the pipeline asks with the current ``task_type``.

    A text it does not hold is embedded with the real provider (and cached), so a
    question outside the prepared set still works; that call is counted too.
    """

    def __init__(self, run: "EmbeddingRun", task_type: str) -> None:
        self.run = run
        self.task_type = task_type

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.run.prefetch([(self.task_type, text) for text in texts])
        return [self.run.cache[(self.task_type, text)] for text in texts]


class EmbeddingRun:
    """One evaluation run's embeddings: real when possible, the mock otherwise."""

    def __init__(self, provider: Optional[EmbeddingProvider] = None, min_score: Optional[float] = None) -> None:
        self.provider = provider
        self.real_min_score = REAL_RETRIEVAL_MIN_SCORE if min_score is None else min_score
        self.cache: Dict[Tuple[str, str], List[float]] = {}
        self.mock = MockEmbeddingProvider()
        self.retrieval_real = provider is not None
        self.metrics_real = provider is not None
        self.fallback_reason: Optional[str] = None
        self.fallback_stage: Optional[str] = None

    # --- names and settings ---------------------------------------------------------
    @property
    def real_name(self) -> str:
        model = getattr(self.provider, "model", "")
        return f"gemini:{model}" if model else type(self.provider).__name__

    @property
    def retrieval_provider(self) -> str:
        return self.real_name if self.retrieval_real else MOCK_EMBEDDING_NAME

    @property
    def metrics_provider(self) -> str:
        return self.real_name if self.metrics_real else MOCK_EMBEDDING_NAME

    @property
    def min_score(self) -> float:
        return self.real_min_score if self.retrieval_real else MOCK_RETRIEVAL_MIN_SCORE

    @property
    def http_calls(self) -> int:
        return int(getattr(self.provider, "http_calls", 0) or 0)

    @property
    def texts_embedded(self) -> int:
        return int(getattr(self.provider, "texts_embedded", 0) or 0)

    # --- real provider calls --------------------------------------------------------
    def prefetch(self, items: Sequence[Tuple[str, str]]) -> None:
        """Embed every (task type, text) not cached yet, in as few batched calls as possible."""
        missing = list(dict.fromkeys(item for item in items if item not in self.cache))
        if not missing:
            return
        provider = self.provider
        if provider is None:
            raise RuntimeError("no real embedding provider")
        embed_tasks = getattr(provider, "embed_tasks", None)
        if callable(embed_tasks):
            vectors = embed_tasks([(text, task) for task, text in missing])
        else:
            vectors = provider.embed([text for _, text in missing])
        if len(vectors) != len(missing):
            raise ValueError("embedding count does not match the request")
        self.cache.update(zip(missing, vectors))

    def _fall_back(self, stage: str, err: BaseException) -> None:
        self.metrics_real = False
        if stage == STAGE_RETRIEVAL:
            self.retrieval_real = False
        if self.fallback_reason is None:
            self.fallback_reason, self.fallback_stage = _reason(err), stage
        logger.warning("Real embeddings unavailable at the %s stage; using the mock embedder: %s", stage, _reason(err))

    # --- retrieval ------------------------------------------------------------------
    def build_pipeline(self, ai_provider: Any, cases: Sequence[Any], registry: Any) -> RAGPipeline:
        """A pipeline over the registered domains, indexed with the run's embedder."""
        if self.retrieval_real:
            recorder = _RecordingEmbedder()
            RAGPipeline(
                ai_provider=ai_provider, embedding_provider=recorder, index=VectorIndex()
            ).bootstrap_registered_domains(registry)
            items = [(TASK_DOCUMENT, text) for text in recorder.texts]
            items += [(TASK_QUERY, case.query) for case in cases]
            items += [(TASK_SIMILARITY, case.reference_answer) for case in cases if case.reference_answer]
            try:
                self.prefetch(items)
                cached = _CachedEmbedder(self, TASK_DOCUMENT)
                pipeline = RAGPipeline(ai_provider=ai_provider, embedding_provider=cached, index=VectorIndex())
                pipeline.bootstrap_registered_domains(registry)
                cached.task_type = TASK_QUERY
                return pipeline
            except _PROVIDER_ERRORS as err:
                self._fall_back(STAGE_RETRIEVAL, err)
        pipeline = RAGPipeline(ai_provider=ai_provider, embedding_provider=self.mock, index=VectorIndex())
        pipeline.bootstrap_registered_domains(registry)
        return pipeline

    # --- metrics --------------------------------------------------------------------
    def score(
        self,
        cases: Sequence[Any],
        results: Sequence[Any],
        refusals: Sequence[bool],
        evaluations: List[Dict[str, Evaluation]],
        case_reports: List[Dict[str, Any]],
    ) -> None:
        """Add reference_similarity and embedding_groundedness to each evaluated case."""
        # A truthful refusal scores 1.0 without its claims, so they are not embedded.
        claims = [
            [] if refused and case.expected_refusal else embedding_claims(result.answer)
            for case, result, refused in zip(cases, results, refusals)
        ]
        if self.metrics_real:
            items: List[Tuple[str, str]] = []
            for case, result, refused, case_claims in zip(cases, results, refusals, claims):
                if refused and case.expected_refusal:
                    continue  # a truthful refusal scores 1.0 on both metrics without vectors
                items.append((TASK_SIMILARITY, result.answer))
                if case.reference_answer:
                    items.append((TASK_SIMILARITY, case.reference_answer))
                items += [(TASK_FACT, claim) for claim in case_claims]
            try:
                self.prefetch(items)
            except _PROVIDER_ERRORS as err:
                self._fall_back(STAGE_METRICS, err)

        for case, result, refused, case_claims, evals, report in zip(
            cases, results, refusals, claims, evaluations, case_reports
        ):
            if refused and case.expected_refusal:
                answer_vec, reference_vec, claim_vecs, chunk_vecs = [], [], [], []
            else:
                answer_vec, reference_vec, claim_vecs, chunk_vecs = self._vectors(case, result, case_claims)
            new = {
                "reference_similarity": reference_similarity(
                    answer_vec, reference_vec, is_refusal=refused, should_refuse=case.expected_refusal
                ),
                "embedding_groundedness": embedding_groundedness(
                    claim_vecs, chunk_vecs, is_refusal=refused, should_refuse=case.expected_refusal
                ),
            }
            evals.update(new)
            report["scores"].update({name: evaluation.score for name, evaluation in new.items()})

    def _vectors(
        self, case: Any, result: Any, claims: List[str]
    ) -> Tuple[List[float], List[float], List[List[float]], List[List[float]]]:
        chunks = list(result.retrieved_chunks)
        if self.metrics_real:
            reference = self.cache.get((TASK_SIMILARITY, case.reference_answer), [])
            return (
                self.cache[(TASK_SIMILARITY, result.answer)],
                reference,
                [self.cache[(TASK_FACT, claim)] for claim in claims],
                # Chunk vectors are the RETRIEVAL_DOCUMENT ones the index already holds.
                [list(chunk.embedding or []) for chunk in chunks],
            )
        # Mock: embed everything locally, chunk texts included, so no real vector is mixed in.
        answer, reference = self.mock.embed([result.answer, case.reference_answer or ""])
        return answer, reference, self.mock.embed(claims), self.mock.embed([chunk.text for chunk in chunks])

    # --- report ---------------------------------------------------------------------
    def metadata(self) -> Dict[str, Any]:
        return {
            "embedding_provider": self.retrieval_provider,
            "embedding_metrics_provider": self.metrics_provider,
            "embedding_requested": self.real_name if self.provider is not None else MOCK_EMBEDDING_NAME,
            "embedding_fallback_reason": self.fallback_reason,
            "embedding_fallback_stage": self.fallback_stage,
            "retrieval_min_score": self.min_score,
        }

    def usage(self) -> Dict[str, int]:
        return {"embedding_http_calls": self.http_calls, "embedding_texts": self.texts_embedded}
