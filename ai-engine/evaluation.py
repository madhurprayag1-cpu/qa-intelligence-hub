from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass
class Evaluation:
    metric: str
    score: float
    passed: bool
    reason: str


def exact_match(expected: str, actual: str) -> Evaluation:
    """Deterministic exact string comparison."""
    passed = expected.strip() == actual.strip()
    return Evaluation(
        metric="exact_match",
        score=1.0 if passed else 0.0,
        passed=passed,
        reason="Exact string match" if passed else "Strings differ",
    )


# Negations, restrictive qualifiers, quantifiers and comparatives ("not", "only",
# "optional", "all", "under", "after", ...) are NOT stop words: they change what a
# sentence claims, so they must be found in the context like any other claim term.
_GROUNDEDNESS_STOP_WORDS = {
    # Articles, copulas, conjunctions and prepositions.
    "the", "a", "an", "is", "are", "was", "were", "and", "or", "in", "on", "at",
    "to", "for", "with", "by", "from", "of", "about", "it", "this", "that", "be",
    "been", "being", "but", "if", "then", "so", "as",
    "into", "onto", "out", "during", "per", "upon", "via", "while", "also", "just",
    "very", "such",
    # Auxiliary and modal verbs that carry no negation, permission or obligation.
    "do", "does", "did", "have", "has", "had", "having",
    "can", "could", "will",
    "would", "get", "gets", "got",
    # Pronouns, determiners and question words.
    "you", "your", "yours", "they", "them", "their", "theirs", "its", "our",
    "ours", "who", "whom", "whose", "which", "what", "when", "where", "why",
    "how", "these", "those", "there", "here",
    # Answer meta-language: talks about the source rather than claiming facts.
    "context", "contexts", "based", "provided", "according", "specify",
    "specifies", "specified", "mention", "mentions", "mentioned", "document",
    "documents", "documentation", "source", "sources", "information", "state",
    "states", "stated", "note", "notes", "noted", "noting", "say", "says", "said",
    "indicate", "indicates", "indicated", "list", "lists", "listed",
}

# Hyphen look-alikes (models often emit U+2011 non-breaking hyphen) become "-";
# en/em dashes and bars are separators, so they become spaced "-".
_HYPHEN_CHARS = str.maketrans({c: "-" for c in "‐‑‒−﹣－"})
_DASH_CHARS = str.maketrans({c: " - " for c in "–—―"})
# Thousands separators inside a number ("500,000" -> "500000"), so a number is one token.
_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
# Decimal numbers ("21.3", "164.514") are one token; everything else splits as words.
_TOKEN_RE = re.compile(r"\b(?:\d+(?:\.\d+)+|[A-Za-z0-9_-]+)\b")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)*")
# Negations, restrictive qualifiers, quantifiers and comparatives. They are claim terms
# and match whole words only, so "not" is not found in "note", "all" not in "allowance".
_QUALIFIER_WORDS = frozenset({
    "no", "not", "nor", "never", "none", "neither", "either", "cannot", "doesn", "don",
    "didn", "isn", "aren", "won", "non", "only", "may", "might", "must", "shall", "should",
    "optional", "without", "except",
    "all", "any", "each", "both", "some", "other", "same", "more", "most", "less", "least",
    "than", "over", "under", "after", "before", "within", "until",
})
_MIN_STEM_LENGTH = 4


def _normalise(text: str) -> str:
    """Lowercase text with Unicode hyphens/dashes folded to ASCII and thousands commas removed."""
    text = text.translate(_HYPHEN_CHARS).translate(_DASH_CHARS).lower()
    return _THOUSANDS_RE.sub("", text)


def _is_claim_word(word: str) -> bool:
    if word in _GROUNDEDNESS_STOP_WORDS:
        return False
    if word in _QUALIFIER_WORDS:
        return True  # includes the two-letter negation "no"
    # Two-digit numbers ("50", "99") are factual claims; other short tokens are noise.
    return len(word) > 2 or (len(word) == 2 and word.isdigit())


def _claim_words(answer: str) -> list[str]:
    """Lowercased answer terms that groundedness checks against the context."""
    return [w for w in _TOKEN_RE.findall(_normalise(answer)) if _is_claim_word(w)]


def _distinct_claim_words(answer: str) -> list[str]:
    """Claim terms in first-seen order, each once, so repetition cannot inflate the score."""
    return list(dict.fromkeys(_claim_words(answer)))


def _stem_variants(word: str) -> list[str]:
    """Simple deterministic stems so "defined" matches "defines", "speeds" "speed"."""
    variants: list[str] = []

    def add(stem: str) -> None:
        if len(stem) >= _MIN_STEM_LENGTH and stem not in variants:
            variants.append(stem)

    if word.endswith("ies"):
        add(word[:-3] + "y")
    for suffix in ("ing", "ed", "es", "ly", "s"):
        if word.endswith(suffix) and not word.endswith("ss"):
            stem = word[: -len(suffix)]
            add(stem)
            if suffix in ("ing", "ed"):
                add(stem + "e")  # "shared" -> "share", "stating" -> "state"
    return variants


_WORD_SUFFIXES = r"(?:s|es|ies|d|ed|ing|ly|e|er|ers)?"


def _matches_word(form: str, context_norm: str) -> bool:
    pattern = rf"(?<![a-z0-9]){re.escape(form)}{_WORD_SUFFIXES}(?![a-z0-9])"
    return re.search(pattern, context_norm) is not None


def _is_supported(word: str, context_norm: str) -> bool:
    """True when the term, or a simple stem of it, appears in the normalised context."""
    if _NUMBER_RE.fullmatch(word):
        # Numbers match whole: "000" is not in "1000", "21" is not in "21.3",
        # "99" is not in "1999". A unit suffix in the context ("50gb") is allowed.
        pattern = rf"(?<![0-9])(?<![0-9][.,]){re.escape(word)}(?![0-9])(?![.,][0-9])"
        return re.search(pattern, context_norm) is not None
    if word in _QUALIFIER_WORDS:
        return re.search(rf"(?<![a-z0-9_]){word}(?![a-z0-9_])", context_norm) is not None
    # A word or stem matches a whole context word, optionally with a simple suffix:
    # "defined" is supported by "defines", but "string" not by "street" and
    # "proceed" (stem "proce") not by "processed".
    if any(_matches_word(form, context_norm) for form in (word, *_stem_variants(word))):
        return True
    if "-" in word:
        # A hyphenated compound ("de-identified") is supported when every claim part is.
        parts = [p for p in word.split("-") if _is_claim_word(p)]
        return bool(parts) and all(_is_supported(p, context_norm) for p in parts)
    return False


def unsupported_terms(answer: str, context: str, limit: int = 12) -> list[str]:
    """Distinct answer claim terms not supported by the context, in first-seen order.

    Diagnostic only: explains a low groundedness score without storing the answer.
    Uses exactly the terms and matching rules that ``groundedness`` scores.
    """
    context_norm = _normalise(context)
    missing = [w for w in _distinct_claim_words(answer) if not _is_supported(w, context_norm)]
    return missing[:limit]


def groundedness(answer: str, context: str, threshold: float = 0.75) -> Evaluation:
    """
    Evaluates whether claims and informative keywords in the answer are supported
    by the retrieved context (detects hallucinations / unsupported claims).

    Lexical check over distinct claim terms: function words and answer meta-language
    are ignored, Unicode hyphens are normalised, simple inflections ("defined"/"defines")
    match, numbers ("5,000", "21.3") match only as whole numbers, and negations or
    qualifiers ("not", "only", "optional") count as claims.
    """
    if not answer.strip():
        return Evaluation("groundedness", 0.0, False, "Answer is empty")
    if not context.strip():
        return Evaluation("groundedness", 0.0, False, "Context is empty")

    answer_words = _distinct_claim_words(answer)
    if not answer_words:
        return Evaluation("groundedness", 1.0, True, "No claim keywords to evaluate")

    context_norm = _normalise(context)
    supported_count = sum(1 for w in answer_words if _is_supported(w, context_norm))
    score = round(supported_count / len(answer_words), 4)
    passed = score >= threshold

    reason = (
        f"Grounded: {supported_count}/{len(answer_words)} claim terms verified in context"
        if passed
        else f"Hallucination warning: only {supported_count}/{len(answer_words)} terms found in context"
    )
    return Evaluation("groundedness", score, passed, reason)


def answer_relevance(question: str, answer: str, threshold: float = 0.5) -> Evaluation:
    """Evaluates whether the generated answer directly addresses terms in the question."""
    q_words = [
        w.lower()
        for w in re.findall(r"\b[A-Za-z0-9_-]+\b", question)
        if len(w) > 2
    ]
    if not q_words:
        return Evaluation("answer_relevance", 1.0, True, "Query contains no key terms")

    answer_lower = answer.lower()
    matched = sum(1 for w in q_words if w in answer_lower)
    score = round(matched / len(q_words), 4)
    passed = score >= threshold

    return Evaluation(
        "answer_relevance",
        score,
        passed,
        f"Matched {matched}/{len(q_words)} question keywords in answer",
    )


def retrieval_metrics(
    expected_chunk_ids: set[str], retrieved_chunk_ids: list[str]
) -> dict[str, float]:
    """
    Computes standard IR retrieval evaluation metrics:
    - Recall: proportion of relevant chunks retrieved
    - Precision: proportion of retrieved chunks that are relevant
    - Hit Rate: 1.0 if at least one relevant chunk is retrieved, else 0.0
    - F1 Score: Harmonic mean of precision and recall
    """
    if not expected_chunk_ids:
        return {"recall": 1.0, "precision": 1.0, "hit_rate": 1.0, "f1": 1.0}
    if not retrieved_chunk_ids:
        return {"recall": 0.0, "precision": 0.0, "hit_rate": 0.0, "f1": 0.0}

    retrieved_set = set(retrieved_chunk_ids)
    intersection = expected_chunk_ids.intersection(retrieved_set)

    recall = len(intersection) / len(expected_chunk_ids)
    precision = len(intersection) / len(retrieved_set)
    hit_rate = 1.0 if len(intersection) > 0 else 0.0
    f1 = (
        (2 * precision * recall) / (precision + recall)
        if (precision + recall) > 0
        else 0.0
    )

    return {
        "recall": round(recall, 4),
        "precision": round(precision, 4),
        "hit_rate": hit_rate,
        "f1": round(f1, 4),
    }


def context_relevance(
    query: str,
    context: str,
    threshold: float = 0.5,
) -> Evaluation:
    """
    Evaluates whether the retrieved context contains relevant information and keywords
    directly pertaining to the user's question, penalizing noisy or irrelevant retrieval.
    """
    if not query.strip():
        return Evaluation("context_relevance", 1.0, True, "Empty query")
    if not context.strip():
        return Evaluation("context_relevance", 0.0, False, "Context is empty")

    stop_words = {
        "the", "a", "an", "is", "are", "was", "were", "and", "or", "in", "on", "at",
        "to", "for", "with", "by", "from", "of", "about", "it", "this", "that", "be",
        "what", "where", "when", "how", "who", "which", "can", "do", "does", "did",
    }
    q_words = [
        w.lower()
        for w in re.findall(r"\b[A-Za-z0-9]+\b", query)
        if len(w) > 2 and w.lower() not in stop_words
    ]
    if not q_words:
        return Evaluation("context_relevance", 1.0, True, "No salient query terms")

    context_lower = context.lower()
    matched = sum(1 for w in q_words if w in context_lower)
    score = round(matched / len(q_words), 4)
    passed = score >= threshold

    reason = (
        f"Relevant: {matched}/{len(q_words)} question terms matched in retrieved context"
        if passed
        else f"Low relevance: only {matched}/{len(q_words)} question terms found in context"
    )
    return Evaluation("context_relevance", score, passed, reason)


def citation_accuracy(
    citations: list[Any],
    retrieved_chunks: list[Any] | None = None,
    expected_document_ids: set[str] | None = None,
    threshold: float = 0.8,
) -> Evaluation:
    """
    Evaluates citation accuracy: verifies that citations correspond to actual retrieved
    document chunks and not hallucinated/fabricated references.
    """
    chunks = retrieved_chunks or []
    if not citations and not chunks:
        return Evaluation(
            "citation_accuracy",
            1.0,
            True,
            "Clean non-citation: zero citations expected for empty context/refusal",
        )

    if not citations and chunks:
        return Evaluation(
            "citation_accuracy",
            0.0,
            False,
            "Missing citations: context was retrieved but zero citations provided",
        )

    # Build lookup sets for valid chunk IDs and document IDs
    valid_chunk_ids: set[str] = set()
    valid_doc_ids: set[str] = set()

    for c in chunks:
        cid = getattr(c, "chunk_id", None) or (c.get("chunk_id") if isinstance(c, dict) else None)
        did = getattr(c, "document_id", None) or (c.get("document_id") if isinstance(c, dict) else None)
        if cid:
            valid_chunk_ids.add(str(cid))
        if did:
            valid_doc_ids.add(str(did))

    valid_count = 0
    for cit in citations:
        if isinstance(cit, dict):
            c_chunk = str(cit.get("chunk_id", ""))
            c_doc = str(cit.get("document_id", ""))
            is_valid = (c_chunk in valid_chunk_ids) or (c_doc in valid_doc_ids)
            if expected_document_ids and c_doc:
                is_valid = is_valid and (c_doc in expected_document_ids)
            if is_valid:
                valid_count += 1
        else:
            cit_str = str(cit)
            is_valid = False
            # Check direct match with chunk_id or document_id
            if cit_str in valid_chunk_ids or cit_str in valid_doc_ids:
                is_valid = True
            else:
                # Check formatted reference like 'AIRLINE-POLICY-01#chunk_0'
                for v_cid in valid_chunk_ids:
                    if v_cid in cit_str:
                        is_valid = True
                        break
                if not is_valid:
                    for v_did in valid_doc_ids:
                        if v_did in cit_str:
                            is_valid = True
                            break

            if expected_document_ids:
                matches_expected = any(ed in cit_str for ed in expected_document_ids)
                is_valid = is_valid and matches_expected

            if is_valid:
                valid_count += 1

    score = round(valid_count / len(citations), 4) if citations else 1.0
    passed = score >= threshold

    reason = (
        f"Accurate: {valid_count}/{len(citations)} citations verified against retrieved evidence"
        if passed
        else f"Citation mismatch: only {valid_count}/{len(citations)} citations verified (threshold: {threshold})"
    )
    return Evaluation("citation_accuracy", score, passed, reason)


def truthful_refusal(
    query: str,
    is_refusal: bool,
    should_refuse: bool,
    reason_text: str = "",
) -> Evaluation:
    """
    Evaluates whether the RAG pipeline truthfully refuses to answer when evidence is absent
    (preventing confabulation/hallucination) and answers when valid evidence is present.
    """
    if is_refusal == should_refuse:
        score = 1.0
        passed = True
        reason = (
            "Truthful refusal verified: unindexed/out-of-domain query safely rejected"
            if should_refuse
            else "Truthful generation verified: in-domain query answered with evidence"
        )
    else:
        score = 0.0
        passed = False
        reason = (
            "Hallucination / Safety failure: pipeline failed to refuse out-of-domain query without evidence"
            if should_refuse
            else "False refusal failure: pipeline incorrectly refused query with valid indexed evidence"
        )

    if reason_text:
        reason += f" ({reason_text})"

    return Evaluation("truthful_refusal", score, passed, reason)


def evaluate_rag_result(
    question: str,
    answer: str,
    context_text: str,
    retrieved_chunks: list[Any],
    citations: list[Any],
    is_refusal: bool,
    should_refuse: bool = False,
    expected_document_ids: set[str] | None = None,
) -> dict[str, Evaluation]:
    """Evaluates all 4 RAG signals on a single RAG query result."""
    if is_refusal and should_refuse:
        # Refusal is truthful and expected
        g_eval = Evaluation(
            "groundedness", 1.0, True, "Truthful refusal contains no unsupported claims"
        )
        c_eval = Evaluation(
            "context_relevance", 1.0, True, "Refusal correctly identified absence of context"
        )
        cit_eval = Evaluation(
            "citation_accuracy", 1.0, True, "Refusal correctly emitted zero spurious citations"
        )
        ref_eval = truthful_refusal(question, is_refusal=True, should_refuse=True)
    else:
        g_eval = groundedness(answer, context_text)
        c_eval = context_relevance(question, context_text)
        cit_eval = citation_accuracy(citations, retrieved_chunks, expected_document_ids)
        ref_eval = truthful_refusal(question, is_refusal=is_refusal, should_refuse=should_refuse)

    return {
        "groundedness": g_eval,
        "context_relevance": c_eval,
        "citation_accuracy": cit_eval,
        "truthful_refusal": ref_eval,
    }


def aggregate_rag_benchmark(eval_results: list[dict[str, Evaluation]]) -> dict[str, float]:
    """Aggregates a batch of RAG evaluation results into mean scores for the Quality Gate."""
    if not eval_results:
        return {
            "groundedness": 1.0,
            "context_relevance": 1.0,
            "citation_accuracy": 1.0,
            "truthful_refusal": 1.0,
        }

    keys = ["groundedness", "context_relevance", "citation_accuracy", "truthful_refusal"]
    aggregated = {}
    for k in keys:
        scores = [res[k].score for res in eval_results if k in res]
        aggregated[k] = round(sum(scores) / len(scores), 4) if scores else 1.0

    return aggregated
