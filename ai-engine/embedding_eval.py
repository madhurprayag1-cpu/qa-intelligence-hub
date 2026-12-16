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

Gated vs shadow retrieval (W22 LE1). ``gated_embedder`` chooses the embedder of the
retrieval the run's gates score. ``"mock"`` (the repository default) is the hashed-term
embedder that the deployed RAG pipeline uses (``rag.RAGPipeline`` defaults to
``MockEmbeddingProvider``), so the gates measure what serves users. Real embeddings then
drive a *shadow* retrieval: every case is retrieved again with the real embedder and
scored on retrieval alone (top similarity, refusal at the real floor, citation accuracy,
recall@k, MRR). No model call is made for it, and it is reported, not gated, until a
floor separates every refusal case from every answerable case (``separability``).
``"real"`` gates on real-embedding retrieval, as gap item M12 first shipped it; use it
only once the shadow report shows a floor that separates the cases.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

import httpx
from app.core.ai_provider import EmbeddingProvider, MockEmbeddingProvider
from evaluation import (
    Evaluation,
    citation_accuracy,
    embedding_claims,
    embedding_groundedness,
    rank_retrieval_metrics,
    reference_similarity,
)
from llm_guardrails import detect_prompt_injection
from rag import RAGPipeline, VectorIndex
from run_rag_benchmark import RETRIEVAL_K, RETRIEVAL_MIN_SCORE, case_domain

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
# Embedder of the retrieval the gates score: "mock" = what the deployed pipeline uses.
GATED_EMBEDDER_MOCK = "mock"
GATED_EMBEDDER_REAL = "real"
GATED_EMBEDDER_CHOICES = (GATED_EMBEDDER_MOCK, GATED_EMBEDDER_REAL)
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

    def __init__(
        self,
        provider: Optional[EmbeddingProvider] = None,
        min_score: Optional[float] = None,
        gated_embedder: str = GATED_EMBEDDER_REAL,
    ) -> None:
        if gated_embedder not in GATED_EMBEDDER_CHOICES:
            raise ValueError(f"gated_embedder must be one of {list(GATED_EMBEDDER_CHOICES)}")
        self.provider = provider
        self.gated_embedder = gated_embedder
        self.real_min_score = REAL_RETRIEVAL_MIN_SCORE if min_score is None else min_score
        self.cache: Dict[Tuple[str, str], List[float]] = {}
        self.mock = MockEmbeddingProvider()
        # Gated retrieval with real vectors, or real vectors only for the shadow retrieval.
        self.retrieval_real = provider is not None and gated_embedder == GATED_EMBEDDER_REAL
        self.shadow_real = provider is not None and gated_embedder == GATED_EMBEDDER_MOCK
        self.metrics_real = provider is not None
        self.shadow_pipeline: Optional[RAGPipeline] = None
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
            self.shadow_real = False
            self.shadow_pipeline = None
        if self.fallback_reason is None:
            self.fallback_reason, self.fallback_stage = _reason(err), stage
        logger.warning("Real embeddings unavailable at the %s stage; using the mock embedder: %s", stage, _reason(err))

    # --- retrieval ------------------------------------------------------------------
    def build_pipeline(self, ai_provider: Any, cases: Sequence[Any], registry: Any) -> RAGPipeline:
        """The gated pipeline over the registered domains, indexed with the gated embedder.

        With real embeddings for the shadow retrieval only, the real vectors are still
        fetched up front (same single batched call) and ``shadow_pipeline`` holds them.
        """
        if self.retrieval_real or self.shadow_real:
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
                if self.retrieval_real:
                    return pipeline
                self.shadow_pipeline = pipeline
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
                # Chunk vectors are the RETRIEVAL_DOCUMENT ones embedded up front (the ones the
                # real index holds); with mock gated retrieval the chunk's own vector is the mock's.
                [list(self.cache.get((TASK_DOCUMENT, chunk.text)) or chunk.embedding or []) for chunk in chunks],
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
            "gated_retrieval_embedder": self.gated_embedder,
            "shadow_retrieval_provider": self.real_name if self.shadow_pipeline is not None else None,
            "shadow_retrieval_min_score": self.real_min_score if self.shadow_pipeline is not None else None,
        }

    # --- shadow retrieval (reported, never gated) -------------------------------------
    def shadow_retrieval(self, cases: Sequence[Any], case_reports: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Retrieve every case again with the real embedder and score retrieval only.

        No model call. Uses the pipeline's own refusal rule (a flagged question, or no
        injection-free chunk at or above the floor) and its citation format. Adds
        ``shadow_*`` fields to each case report and returns the summary, or None when
        there is no real shadow retrieval (mock only, real gating, or a fallback).
        """
        pipeline = self.shadow_pipeline
        if pipeline is None:
            return None
        floor = self.real_min_score
        rows = []
        raw_top: Dict[str, float] = {}  # unrounded, so the separating floor is exact
        for case, report in zip(cases, case_reports):
            domain = case_domain(case)
            top = pipeline.retrieve(case.query, k=1, min_score=-1.0, domain=domain)
            flagged = bool(detect_prompt_injection(case.query))
            hits = [] if flagged else pipeline.retrieve(case.query, k=RETRIEVAL_K, min_score=floor, domain=domain)
            chunks = [chunk for chunk, _ in hits if not detect_prompt_injection(chunk.text)]
            refused = not chunks
            if top:
                raw_top[case.id] = top[0][1]
            citations = [f"{chunk.metadata.get('source', chunk.document_id)}#{chunk.chunk_id}" for chunk in chunks]
            expected = {case.expected_doc_citation} if case.expected_doc_citation else None
            row: Dict[str, Any] = {
                "id": case.id,
                "expected_refusal": bool(case.expected_refusal),
                "guardrail_flagged": flagged,
                "top_similarity": round(top[0][1], 4) if top else None,
                "refused": refused,
                "refusal_correct": refused == bool(case.expected_refusal),
                "citation_accuracy": citation_accuracy(citations, chunks, expected).score,
            }
            if case.relevant_document_ids and not case.expected_refusal:
                ranks = rank_retrieval_metrics(case.relevant_document_ids, [c.document_id for c in chunks], RETRIEVAL_K)
                row["recall_at_k"], row["mrr"] = ranks["recall_at_k"], ranks["mrr"]
            rows.append(row)
            report.update({f"shadow_{key}": row[key] for key in ("top_similarity", "refused", "citation_accuracy")})
        return _shadow_summary(rows, floor, self.real_name, raw_top)

    def usage(self) -> Dict[str, int]:
        return {"embedding_http_calls": self.http_calls, "embedding_texts": self.texts_embedded}


def _mean(values: List[float]) -> Optional[float]:
    return round(sum(values) / len(values), 4) if values else None


def _separating_floor(lowest_answerable: float, highest_refusal: float) -> Optional[float]:
    """A floor that keeps every answerable case and drops every refusal case, or None.

    ``VectorIndex.search`` keeps a chunk whose score is at or above the floor, so the
    floor must be strictly above the highest refusal score and at most the lowest
    answerable score. The midpoint is rounded to the fewest digits (4, 6, 8, 10) that
    keep it inside that range: rounding the midpoint of 0.5002 and 0.5003 to 4 digits
    can give 0.5002, which would still retrieve the refusal case (PR 256 review).
    """
    if not lowest_answerable > highest_refusal:
        return None
    midpoint = (lowest_answerable + highest_refusal) / 2
    for digits in (4, 6, 8, 10):
        floor = round(midpoint, digits)
        if highest_refusal < floor <= lowest_answerable:
            return floor
    return midpoint if highest_refusal < midpoint <= lowest_answerable else None


def _shadow_summary(
    rows: List[Dict[str, Any]], floor: float, embedder: str, raw_top: Optional[Dict[str, float]] = None
) -> Dict[str, Any]:
    """Aggregate the shadow retrieval and say whether any floor separates the cases.

    Only cases whose refusal the floor decides count for separability: a question the
    injection guardrail flags is refused whatever its similarity. A floor separates the
    cases when every answerable case's top similarity is above every such refusal case's.
    ``raw_top`` holds the unrounded top similarities by case id; the rows show them
    rounded to 4 digits, so separability and the suggested floor use the raw scores.
    """
    raw = raw_top or {}

    def score(row: Dict[str, Any]) -> float:
        return float(raw.get(row["id"], row["top_similarity"]))

    answerable = [r for r in rows if not r["expected_refusal"] and r["top_similarity"] is not None]
    refusals = [
        r for r in rows if r["expected_refusal"] and not r["guardrail_flagged"] and r["top_similarity"] is not None
    ]
    separability: Dict[str, Any] = {"separable": None}
    if answerable and refusals:
        low = min(answerable, key=score)
        high = max(refusals, key=score)
        suggested = _separating_floor(score(low), score(high))
        separability = {
            "separable": suggested is not None,
            "lowest_answerable": {"id": low["id"], "top_similarity": low["top_similarity"]},
            "highest_refusal": {"id": high["id"], "top_similarity": high["top_similarity"]},
            "margin": round(score(low) - score(high), 6),
            "suggested_floor": suggested,
        }
    return {
        "gated": False,
        "embedding_provider": embedder,
        "min_score": floor,
        "cases": len(rows),
        "refusal_correct": sum(1 for r in rows if r["refusal_correct"]),
        "truthful_refusal": _mean([1.0 if r["refusal_correct"] else 0.0 for r in rows]),
        "citation_accuracy": _mean([r["citation_accuracy"] for r in rows]),
        "retrieval_recall_at_k": _mean([r["recall_at_k"] for r in rows if "recall_at_k" in r]),
        "retrieval_mrr": _mean([r["mrr"] for r in rows if "mrr" in r]),
        "separability": separability,
        "rows": rows,
    }
