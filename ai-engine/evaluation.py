from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Sequence


@dataclass
class Evaluation:
    metric: str
    score: float
    passed: bool
    reason: str


@dataclass
class ClaimTally(Evaluation):
    """An Evaluation that also carries its claim counts, so a benchmark can pool them."""

    unsupported_claims: int = 0
    total_claims: int = 0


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
    "the",
    "a",
    "an",
    "is",
    "are",
    "was",
    "were",
    "and",
    "or",
    "in",
    "on",
    "at",
    "to",
    "for",
    "with",
    "by",
    "from",
    "of",
    "about",
    "it",
    "this",
    "that",
    "be",
    "been",
    "being",
    "but",
    "if",
    "then",
    "so",
    "as",
    "into",
    "onto",
    "out",
    "during",
    "per",
    "upon",
    "via",
    "while",
    "also",
    "just",
    "very",
    "such",
    # Auxiliary and modal verbs that carry no negation, permission or obligation.
    "do",
    "does",
    "did",
    "have",
    "has",
    "had",
    "having",
    "can",
    "could",
    "will",
    "would",
    "get",
    "gets",
    "got",
    # Pronouns, determiners and question words.
    "you",
    "your",
    "yours",
    "they",
    "them",
    "their",
    "theirs",
    "its",
    "our",
    "ours",
    "who",
    "whom",
    "whose",
    "which",
    "what",
    "when",
    "where",
    "why",
    "how",
    "these",
    "those",
    "there",
    "here",
    # Answer meta-language: talks about the source rather than claiming facts.
    "context",
    "contexts",
    "based",
    "provided",
    "according",
    "specify",
    "specifies",
    "specified",
    "mention",
    "mentions",
    "mentioned",
    "document",
    "documents",
    "documentation",
    "source",
    "sources",
    "information",
    "state",
    "states",
    "stated",
    "note",
    "notes",
    "noted",
    "noting",
    "say",
    "says",
    "said",
    "indicate",
    "indicates",
    "indicated",
    "list",
    "lists",
    "listed",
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
_QUALIFIER_WORDS = frozenset(
    {
        "no",
        "not",
        "nor",
        "never",
        "none",
        "neither",
        "either",
        "cannot",
        "doesn",
        "don",
        "didn",
        "isn",
        "aren",
        "won",
        "non",
        "only",
        "may",
        "might",
        "must",
        "shall",
        "should",
        "optional",
        "without",
        "except",
        "all",
        "any",
        "each",
        "both",
        "some",
        "other",
        "same",
        "more",
        "most",
        "less",
        "least",
        "than",
        "over",
        "under",
        "after",
        "before",
        "within",
        "until",
    }
)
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


# "only" that restricts what the source says ("the context only identifies Tier 3 as
# corporate", "noting only that ...") is answer meta-language like "states" or "notes",
# not a domain restriction. The restrictor and the meta verb next to it are not claim
# terms, but only when the subject is the source: a meta noun ("context", "document",
# ...) right before the pair, a pronoun ("it", "which") or a participle ("noting only")
# after a meta noun named earlier in the answer. A domain "only" ("only Tier 1 has a
# limit", "The plan only lists Basic.", "The policy only covers X") is still a claim term
# (W22 LE1 review: a meta verb alone does not make the restriction meta-language).
_META_RESTRICTORS = frozenset({"only", "merely", "solely"})
_META_VERB_RE = re.compile(
    r"identif(?:y|ies|ied|ying)|describ(?:e|es|ed|ing)|outlin(?:e|es|ed|ing)|not(?:e|es|ed|ing)"
    r"|stat(?:e|es|ed|ing)|mention(?:s|ed|ing)?|list(?:s|ed|ing)?|specif(?:y|ies|ied|ying)"
    r"|indicat(?:e|es|ed|ing)|say(?:s|ing)?|said"
)
# Pronouns that stand for a source named earlier ("The context ... . It only lists ...").
_META_PRONOUNS = frozenset({"it", "which"})
# How many tokens before the pair may hold the meta noun ("the provided context only ...").
_META_SUBJECT_WINDOW = 3
# Punctuation that ends the subject search: a meta noun in another clause is not the subject.
_SUBJECT_BOUNDARY_RE = re.compile(r"[.,;:!?()\n]")


def _is_meta_noun(token: str) -> bool:
    return _META_NOUN_RE.fullmatch(token) is not None


def _source_is_subject(text: str, spans: list[re.Match[str]], start: int, meta_antecedent: bool) -> bool:
    """True when the source ("the context", "it" after "the context") is the subject at ``start``."""
    tokens = [m.group() for m in spans]
    for j in range(start - 1, max(start - 1 - _META_SUBJECT_WINDOW, -1), -1):
        if _SUBJECT_BOUNDARY_RE.search(text, spans[j].end(), spans[j + 1].start()):
            break
        if _is_meta_noun(tokens[j]):
            return True
    named_before = meta_antecedent or any(_is_meta_noun(t) for t in tokens[:start])
    if not named_before:
        return False
    adjacent = start > 0 and not _SUBJECT_BOUNDARY_RE.search(text, spans[start - 1].end(), spans[start].start())
    if adjacent and tokens[start - 1] in _META_PRONOUNS:
        return True  # "it only identifies", "which only lists"
    return tokens[start].endswith("ing")  # participle: "..., noting only that"


def _claim_words(answer: str, meta_antecedent: bool = False) -> list[str]:
    """Lowercased answer terms that groundedness checks against the context.

    ``meta_antecedent``: a meta noun ("the context") was named in an earlier sentence
    of the same answer, so "It only identifies ..." can refer to the source.
    """
    text = _normalise(answer)
    spans = list(_TOKEN_RE.finditer(text))
    tokens = [m.group() for m in spans]
    meta = set()
    for i, token in enumerate(tokens[:-1]):
        nxt = tokens[i + 1]
        restrictor_first = token in _META_RESTRICTORS and _META_VERB_RE.fullmatch(nxt)  # "only identifies"
        verb_first = _META_VERB_RE.fullmatch(token) and nxt in _META_RESTRICTORS  # "noting only"
        if (restrictor_first or verb_first) and _source_is_subject(text, spans, i, meta_antecedent):
            meta.update((i, i + 1))
    return [w for i, w in enumerate(tokens) if i not in meta and _is_claim_word(w)]


def _distinct_claim_words(answer: str, meta_antecedent: bool = False) -> list[str]:
    """Claim terms in first-seen order, each once, so repetition cannot inflate the score."""
    return list(dict.fromkeys(_claim_words(answer, meta_antecedent)))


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
    missing = [w for w in _term_claim_words(answer, context_norm) if not _is_supported(w, context_norm)]
    return missing[:limit]


def _term_claim_words(answer: str, context_norm: str) -> list[str]:
    """Distinct claim terms of the answer, leaving out abstentions.

    An abstention only says the source is silent ("The context does not specify a Tier 3
    limit"); the claim-level check (``check_claims``) already leaves such sentences
    unscored. Term-level scoring used to count their "not" as an unsupported claim
    term, so the most truthful answer to a question the context cannot fully answer
    failed (W22 LE1, RAG-DOM-FT-01). The same rule decides what is an abstention, and
    only the abstention itself is left out:

    - clauses are split at contrast words ("but", "whereas"), so a claim joined by
      "but" is scored;
    - an abstention clause is split again at commas and "and", so a claim joined by
      "and" or a comma ("... does not specify a Tier 3 limit and Tier 3 offers
      unlimited overdraft") is scored; a part that repeats the abstention without its
      meta noun ("and does not list fees") is still an abstention;
    - a part that states a number the context does not contain is never an abstention.
    """
    words: list[str] = []
    meta_named = False
    for sentence in _SENTENCE_SPLIT_RE.split(answer.translate(_HYPHEN_CHARS)):
        for clause in _CLAUSE_SPLIT_RE.split(_normalise(sentence)):
            if not clause.strip():
                continue
            parts = [clause]
            if _is_abstention(clause, context_norm):
                parts = _ABSTENTION_PART_SPLIT_RE.split(clause)
            clause_meta = False
            for part in parts:
                clause_meta = clause_meta or _META_NOUN_RE.search(part) is not None
                if part.strip() and not _is_abstention(part, context_norm, meta_in_scope=clause_meta):
                    words.extend(_claim_words(part, meta_antecedent=meta_named or clause_meta))
            meta_named = meta_named or clause_meta
    return list(dict.fromkeys(words))


def term_groundedness(answer: str, context: str, threshold: float = 0.75) -> Evaluation:
    """
    Share of distinct answer claim terms found in the retrieved context (word overlap).

    This was ``groundedness`` before the claim-level check below replaced it. It is
    kept, under the metric name ``term_groundedness``, as a secondary signal: it
    rewards a long answer whose many supported terms hide one invented sentence,
    which the claim-level ``groundedness`` does not.

    Lexical check over distinct claim terms: function words and answer meta-language
    are ignored, Unicode hyphens are normalised, simple inflections ("defined"/"defines")
    match, numbers ("5,000", "21.3") match only as whole numbers, and negations or
    qualifiers ("not", "only", "optional") count as claims.
    """
    if not answer.strip():
        return Evaluation("term_groundedness", 0.0, False, "Answer is empty")
    if not context.strip():
        return Evaluation("term_groundedness", 0.0, False, "Context is empty")

    context_norm = _normalise(context)
    answer_words = _term_claim_words(answer, context_norm)
    if not answer_words:
        return Evaluation("term_groundedness", 1.0, True, "No claim keywords to evaluate")

    supported_count = sum(1 for w in answer_words if _is_supported(w, context_norm))
    score = round(supported_count / len(answer_words), 4)
    passed = score >= threshold

    reason = (
        f"Grounded: {supported_count}/{len(answer_words)} claim terms verified in context"
        if passed
        else f"Hallucination warning: only {supported_count}/{len(answer_words)} terms found in context"
    )
    return Evaluation("term_groundedness", score, passed, reason)


# --- Claim-level groundedness ---------------------------------------------------

# Sentence (claim) boundaries: ". ", "! ", "? " before the next sentence, ";", and line
# breaks (bullets). A dot inside a number ("21.3", "164.514") or an abbreviation
# ("e.g.", "i.e.") is not a boundary.
_SENTENCE_SPLIT_RE = re.compile(r"(?<![Ee]\.g\.)(?<![Ii]\.e\.)(?<=[.!?])\s+(?=[\"'(\[*A-Z0-9-])|;\s*|\n+")
# Small whole numbers that answers and documents write either way ("4 hours" vs "four hours").
_NUMBER_WORDS = {
    "zero": "0",
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
    "thirteen": "13",
    "fourteen": "14",
    "fifteen": "15",
    "sixteen": "16",
    "seventeen": "17",
    "eighteen": "18",
    "nineteen": "19",
    "twenty": "20",
}
_DIGITS_TO_WORD = {digits: word for word, digits in _NUMBER_WORDS.items()}
# Negations flip what a sentence claims, so like numbers they must be found in the
# context; one missing negation makes the sentence unsupported whatever its coverage.
# "not", "no", "non", "never", "nor", "cannot" and the "n't" contractions (tokenised as
# "isn", "won", ...) are one group: any of them in the context supports any other, so
# "isn't returnable" is supported by "non-returnable". The rest must match exactly.
_NEGATION_GROUP = frozenset(
    {
        "no",
        "not",
        "non",
        "never",
        "nor",
        "cannot",
        "isn",
        "aren",
        "wasn",
        "weren",
        "doesn",
        "don",
        "didn",
        "won",
        "wouldn",
        "shouldn",
        "couldn",
        "hasn",
        "haven",
        "hadn",
        "mustn",
        "needn",
    }
)
_NEGATION_WORDS = _NEGATION_GROUP | {"none", "neither", "without"}
_NEGATION_GROUP_RE = re.compile(r"(?<![a-z0-9_])(?:no|not|non|never|nor|cannot)(?![a-z0-9_])|n['\u2019]t(?![a-z0-9_])")
# A leading "Yes," / "No." answers the question's polarity; it is not a claim about the context.
_LEADING_POLARITY_RE = re.compile(r"^(?:yes|no)\s*[,.!:;]\s*", re.IGNORECASE)
# An abstention sentence says the source is silent ("The context does not specify a Tier 3
# limit."). It makes no claim about the domain, so it is neither supported nor unsupported.
# Both a meta noun and a "does not say" phrase are required, so a domain negation such as
# "NDC 21.3 does not define ancillaries" is still checked as a claim.
_META_NOUN_RE = re.compile(
    r"\b(?:context|contexts|documents?|documentation|sources?|information|excerpts?|passages?|text)\b"
)
_ABSTENTION_RE = re.compile(
    r"\b(?:does not|doesn['\u2019]t|do not|don['\u2019]t|did not|didn['\u2019]t)\s+(?:explicitly\s+|directly\s+|clearly\s+)?"
    r"(?:specify|mention|state|say|list|include|provide|contain|cover|give|detail|address|indicate|define|describe)\b"
    r"|\bnot\s+(?:explicitly\s+)?(?:specified|mentioned|stated|provided|listed|included|covered|given|detailed|indicated|defined|described)\b"
    r"|\b(?:states|gives|lists|provides|mentions|specifies|includes|contains)\s+no\b"
    r"|\bno\s+(?:information|details?|mention|data)\b"
)
# Any negation word (the group plus "none", "neither", "without"): sets a clause's polarity.
_ANY_NEGATION_RE = re.compile(_NEGATION_GROUP_RE.pattern + r"|(?<![a-z0-9_])(?:none|neither|without)(?![a-z0-9_])")
# Clause boundaries inside a context sentence: a contrast word joins two claims of
# opposite polarity ("X is included, but Y is not"), so each side is its own clause.
_CLAUSE_SPLIT_RE = re.compile(r",?\s+(?:but|whereas|while|although|though)\s+|,\s*(?:however|yet)\s+")
# Inside an abstention clause, "and" and commas can join a claim to the abstention
# ("The context does not specify a Tier 3 limit and Tier 3 offers ..."): term-level
# scoring splits the clause there so only the abstention part is left out.
_ABSTENTION_PART_SPLIT_RE = re.compile(r",\s*(?:and\s+)?|\s+and\s+")
# A context clause must support at least this many of an answer sentence's terms
# before its polarity is compared with the sentence's.
_POLARITY_MIN_SHARED_TERMS = 2


@dataclass
class ClaimCheck:
    """Outcome for one answer sentence; holds counts only, never the answer text."""

    terms: int
    supported_terms: int
    unsupported_numbers: list[str]
    unsupported_negations: list[str]
    abstention: bool
    supported: bool
    negation_flipped: bool = False


def split_claims(answer: str) -> list[str]:
    """Split an answer into sentence-level claims (non-empty, stripped)."""
    text = answer.translate(_HYPHEN_CHARS)
    claims = []
    for part in _SENTENCE_SPLIT_RE.split(text):
        part = _LEADING_POLARITY_RE.sub("", part.strip(" -*\t"))
        if part:
            claims.append(part)
    return claims


def _numbers_in(word: str) -> list[str]:
    return _NUMBER_RE.findall(word) if any(ch.isdigit() for ch in word) else []


def _number_supported(number: str, context_norm: str) -> bool:
    """Whole-number match, also accepting the English word for 0-20 ("4" vs "four")."""
    if _is_supported(number, context_norm):
        return True
    word = _DIGITS_TO_WORD.get(number)
    return word is not None and re.search(rf"(?<![a-z0-9]){word}(?![a-z0-9])", context_norm) is not None


def _negation_supported(word: str, context_norm: str) -> bool:
    """A negation is supported by any negation of its group anywhere in the context."""
    if word in _NEGATION_GROUP:
        return _NEGATION_GROUP_RE.search(context_norm) is not None
    return _is_supported(word, context_norm)


def _context_clauses(context: str) -> list[str]:
    """Normalised context clauses: sentences, split again at contrast words ("but", "whereas")."""
    clauses = []
    for sentence in split_claims(context):
        for clause in _CLAUSE_SPLIT_RE.split(_normalise(sentence)):
            if clause.strip():
                clauses.append(clause)
    return clauses


def _negation_flipped(sentence_norm: str, clauses: list[str]) -> bool:
    """True when any clause of the answer sentence has a flipped polarity (see ``_clause_flipped``)."""
    return any(
        _clause_flipped(part, _distinct_claim_words(part), clauses)
        for part in _CLAUSE_SPLIT_RE.split(sentence_norm)
        if part.strip()
    )


def _clause_flipped(sentence_norm: str, words: list[str], clauses: list[str]) -> bool:
    """True when the context clauses that best support the clause all have the opposite polarity.

    The best clauses are those supporting the most of the sentence's non-negation claim
    terms (at least ``_POLARITY_MIN_SHARED_TERMS``). "Basic Economy fares are refundable"
    is flipped against "Basic Economy fares are non-refundable"; "Roaming data is
    included" against "Roaming data is not included"; and "SSNs must never be masked"
    against "SSNs must be masked", even when another context sentence holds a "not".
    A tie between a negated and a plain clause is not flagged.
    """
    terms = [w for w in words if w not in _NEGATION_WORDS]
    if not terms or not clauses:
        return False
    shared = [sum(1 for w in terms if _claim_term_supported(w, clause)) for clause in clauses]
    best = max(shared)
    if best < _POLARITY_MIN_SHARED_TERMS:
        return False
    sentence_negated = _ANY_NEGATION_RE.search(sentence_norm) is not None
    return all(
        (_ANY_NEGATION_RE.search(clause) is not None) != sentence_negated
        for clause, count in zip(clauses, shared)
        if count == best
    )


def _claim_term_supported(word: str, context_norm: str) -> bool:
    if word in _NEGATION_WORDS:
        return _negation_supported(word, context_norm)
    if word in _NUMBER_WORDS:
        return _is_supported(word, context_norm) or _number_supported(_NUMBER_WORDS[word], context_norm)
    return _is_supported(word, context_norm)


def _is_abstention(text: str, context_norm: str, meta_in_scope: bool = False) -> bool:
    """True when ``text`` only says the source is silent and states no number the context lacks.

    Needs both a "does not say" phrase and a meta noun ("context", "document", ...), so a
    domain negation such as "NDC 21.3 does not define ancillaries" is still a claim.
    ``meta_in_scope``: the meta noun was named earlier in the same clause ("The context
    does not specify a limit and does not list fees").
    """
    text_norm = _normalise(text)
    if not (_ABSTENTION_RE.search(text_norm) and (meta_in_scope or _META_NOUN_RE.search(text_norm))):
        return False
    numbers = {n for w in _claim_words(text_norm) for n in _numbers_in(w)}
    return all(_number_supported(n, context_norm) for n in numbers)


def check_claims(answer: str, context: str, sentence_threshold: float = 0.75) -> list[ClaimCheck]:
    """Check each answer sentence against the context.

    A sentence is supported when at least ``sentence_threshold`` of its distinct claim
    terms are found in the context (same matching rules as ``term_groundedness``), every
    number in it matches a number in the context exactly, and every negation in it
    is found in the context. A leading "Yes,"/"No." is the answer's polarity, not a
    claim. Sentences with no claim terms are skipped.

    Negations: "not", "no", "non", "never", "nor", "cannot" and the "n't" contractions
    are one group, so "isn't returnable" is supported by "non-returnable"; "none",
    "neither" and "without" must match exactly. A negation is checked against the
    whole context, not against the context sentence that supports the rest of the
    claim. Limitation: "SSNs must never be masked" is supported by a context that says
    "SSNs must be masked" when any other context sentence contains "not", "no", ...

    Abstentions: a sentence that only says the context is silent ("The context does
    not specify the Tier 3 limit.") is marked and not scored, unless it states a
    number the context does not contain ("... but it is $100,000 daily."); that
    sentence makes a claim and is scored normally.
    """
    context_norm = _normalise(context)
    clauses = _context_clauses(context)
    checks: list[ClaimCheck] = []
    meta_named = False  # a meta noun named in an earlier sentence ("The context ... . It only lists ...")
    for sentence in split_claims(answer):
        words = _distinct_claim_words(sentence, meta_antecedent=meta_named)
        meta_named = meta_named or _META_NOUN_RE.search(_normalise(sentence)) is not None
        if not words:
            continue
        sentence_norm = _normalise(sentence)
        numbers = list(dict.fromkeys(n for w in words for n in _numbers_in(w)))
        bad_numbers = [n for n in numbers if not _number_supported(n, context_norm)]
        if _is_abstention(sentence_norm, context_norm):
            checks.append(ClaimCheck(len(words), 0, [], [], True, False))
            continue
        supported_terms = sum(1 for w in words if _claim_term_supported(w, context_norm))
        bad_negations = [w for w in words if w in _NEGATION_WORDS and not _negation_supported(w, context_norm)]
        flipped = not bad_negations and _negation_flipped(sentence_norm, clauses)
        coverage = supported_terms / len(words)
        checks.append(
            ClaimCheck(
                terms=len(words),
                supported_terms=supported_terms,
                unsupported_numbers=bad_numbers,
                unsupported_negations=bad_negations,
                abstention=False,
                supported=coverage >= sentence_threshold and not bad_numbers and not bad_negations and not flipped,
                negation_flipped=flipped,
            )
        )
    return checks


def groundedness(
    answer: str,
    context: str,
    threshold: float = 0.75,
    sentence_threshold: float = 0.75,
) -> Evaluation:
    """
    Claim-level groundedness: share of answer sentences supported by the retrieved context.

    Deterministic (no LLM judge). Each sentence is one claim; it is supported when at
    least ``sentence_threshold`` of its claim terms appear in the context and every
    number and negation in it is found in the context, and its polarity matches the
    context clauses that best support it (see ``check_claims``). Sentences that
    only say the context is silent, and state no number missing from it, are not scored. One invented sentence lowers the score by a whole
    claim, however many supported terms the rest of the answer repeats.
    """
    if not answer.strip():
        return Evaluation("groundedness", 0.0, False, "Answer is empty")
    if not context.strip():
        return Evaluation("groundedness", 0.0, False, "Context is empty")

    checks = check_claims(answer, context, sentence_threshold)
    scored = [c for c in checks if not c.abstention]
    abstained = len(checks) - len(scored)
    if not scored:
        note = f" ({abstained} abstention sentences)" if abstained else ""
        return Evaluation("groundedness", 1.0, True, f"No factual claims to evaluate{note}")

    supported = sum(1 for c in scored if c.supported)
    score = round(supported / len(scored), 4)
    passed = score >= threshold
    numbers = sorted({n for c in scored for n in c.unsupported_numbers})
    negations = sorted({w for c in scored for w in c.unsupported_negations})
    detail = f"; numbers not in context: {', '.join(numbers)}" if numbers else ""
    if negations:
        detail += f"; negations not in context: {', '.join(negations)}"
    flipped = sum(1 for c in scored if c.negation_flipped)
    if flipped:
        detail += f"; {flipped} claims with negation flipped against the context"
    if abstained:
        detail += f"; {abstained} abstention sentences not scored"
    reason = (
        f"Grounded: {supported}/{len(scored)} claims supported by context{detail}"
        if passed
        else f"Hallucination warning: only {supported}/{len(scored)} claims supported by context{detail}"
    )
    return Evaluation("groundedness", score, passed, reason)


def unsupported_claim_count(answer: str, context: str, sentence_threshold: float = 0.75) -> int:
    """Number of scored answer sentences that the context does not support (diagnostic)."""
    return sum(1 for c in check_claims(answer, context, sentence_threshold) if not c.abstention and not c.supported)


def hallucination_rate(
    answer: str,
    context: str,
    is_refusal: bool = False,
    max_rate: float = 0.25,
    sentence_threshold: float = 0.75,
) -> ClaimTally:
    """Hallucination rate: claims not supported by the retrieved context / total claims.

    Uses the claim-level groundedness rules (``check_claims``): each answer sentence is
    one claim; it is unsupported when too few of its terms, or any of its numbers or
    negations, are missing from the context. Abstention sentences are not claims. A
    refusal makes no claims (0 of 0, rate 0.0). With an empty context every claim is
    unsupported. Lower is better; ``passed`` means the rate is at most ``max_rate``.
    The claim counts are kept so ``aggregate_rag_benchmark`` can pool them across cases
    (total unsupported claims / total claims) instead of averaging per-case rates.
    """
    if is_refusal or not answer.strip():
        return ClaimTally("hallucination_rate", 0.0, True, "No factual claims made (refusal or empty answer)", 0, 0)

    scored = [c for c in check_claims(answer, context, sentence_threshold) if not c.abstention]
    total = len(scored)
    unsupported = sum(1 for c in scored if not c.supported)
    rate = round(unsupported / total, 4) if total else 0.0
    return ClaimTally(
        "hallucination_rate",
        rate,
        rate <= max_rate,
        f"{unsupported}/{total} claims not supported by the retrieved context",
        unsupported,
        total,
    )


# --- Reference-based correctness ------------------------------------------------


def fact_recall(answer: str, expected_facts: Sequence[Any], threshold: float = 0.5) -> Evaluation:
    """Share of a case's reference facts that the answer states.

    Each fact is a required-keyword value (one string, or a sequence of equivalent
    forms) matched with ``rag_dataset.keyword_present``, the same rules the required
    keywords use: numbers match whole, a trailing "*" is a word stem, Unicode hyphens
    are normalised. With no reference facts the score is 1.0 (nothing to recall).
    """
    from rag_dataset import keyword_present  # local import: rag_dataset is the fact format's owner

    facts = list(expected_facts)
    if not facts:
        return Evaluation("fact_recall", 1.0, True, "No reference facts for this case")
    found = sum(1 for fact in facts if keyword_present(fact, answer))
    score = round(found / len(facts), 4)
    return Evaluation(
        "fact_recall",
        score,
        score >= threshold,
        f"Answer states {found}/{len(facts)} reference facts",
    )


def missing_facts(answer: str, expected_facts: Sequence[Any]) -> list[str]:
    """Canonical labels of the reference facts the answer does not state (diagnostic)."""
    from rag_dataset import keyword_label, keyword_present

    return [keyword_label(f) for f in expected_facts if not keyword_present(f, answer)]


# --- Embedding-based signals (gap review M12) ---------------------------------------
# Reported, not gated. They take vectors, not an embedder, so the caller decides which
# embedder (real Gemini embeddings in the live run, the hashed-term mock otherwise) and
# how to batch the calls. Their scores are only comparable between runs that used the
# same embedder (the live report records it).


def cosine_similarity(v1: Sequence[float], v2: Sequence[float]) -> float:
    """Cosine of two vectors; 0.0 when either is empty, all zeros or the sizes differ."""
    if not v1 or len(v1) != len(v2):
        return 0.0
    dot = sum(a * b for a, b in zip(v1, v2))
    norm1 = sum(a * a for a in v1) ** 0.5
    norm2 = sum(b * b for b in v2) ** 0.5
    if norm1 == 0 or norm2 == 0:
        return 0.0
    return dot / (norm1 * norm2)


def embedding_claims(answer: str) -> list[str]:
    """The answer sentences the claim-level groundedness scores.

    Same split as ``check_claims``: sentences with no claim terms are dropped, and so
    are abstentions ("The context does not specify ...") that state no number.
    """
    claims = []
    meta_named = False
    for sentence in split_claims(answer):
        words = _distinct_claim_words(sentence, meta_antecedent=meta_named)
        meta_named = meta_named or _META_NOUN_RE.search(_normalise(sentence)) is not None
        if not words:
            continue
        sentence_norm = _normalise(sentence)
        has_number = any(_numbers_in(w) for w in words)
        if not has_number and _ABSTENTION_RE.search(sentence_norm) and _META_NOUN_RE.search(sentence_norm):
            continue
        claims.append(sentence)
    return claims


def reference_similarity(
    answer_vector: Sequence[float],
    reference_vector: Sequence[float],
    threshold: float = 0.7,
    is_refusal: bool = False,
    should_refuse: bool = False,
) -> Evaluation:
    """Embedding similarity of the answer to the case's reference answer (reported, not gated).

    Complements ``fact_recall`` (exact reference facts): it rewards an answer that says
    the same thing in other words. A refusal case's reference states the expected
    behaviour ("Refuse: ..."), so a truthful refusal scores 1.0 and an answer given
    instead is compared with that reference. ``threshold`` only sets the informational
    pass flag.
    """
    if is_refusal and should_refuse:
        return Evaluation("reference_similarity", 1.0, True, "Refused, as the reference answer says")
    score = round(max(0.0, cosine_similarity(answer_vector, reference_vector)), 4)
    return Evaluation(
        "reference_similarity",
        score,
        score >= threshold,
        f"Embedding similarity to the reference answer: {score}",
    )


def embedding_groundedness(
    claim_vectors: Sequence[Sequence[float]],
    context_vectors: Sequence[Sequence[float]],
    threshold: float = 0.6,
    is_refusal: bool = False,
    should_refuse: bool = False,
) -> Evaluation:
    """Embedding signal next to the word-based groundedness (reported, not gated).

    For each answer claim (``embedding_claims``), the highest cosine similarity to any
    retrieved chunk; the score is the mean over the claims. Unlike the word-overlap
    checks it does not need the answer to reuse the context's words, but it cannot see
    a changed number or a flipped negation, so it is a second signal, not a replacement.
    ``threshold`` only sets the informational pass flag.
    """
    name = "embedding_groundedness"
    if is_refusal and should_refuse:
        return Evaluation(name, 1.0, True, "Truthful refusal contains no unsupported claims")
    if not context_vectors:
        return Evaluation(name, 0.0, False, "Context is empty")
    if not claim_vectors:
        return Evaluation(name, 1.0, True, "No factual claims to evaluate")
    best = [max(cosine_similarity(claim, chunk) for chunk in context_vectors) for claim in claim_vectors]
    score = round(max(0.0, sum(best) / len(best)), 4)
    weakest = round(min(best), 4)
    return Evaluation(
        name,
        score,
        score >= threshold,
        f"Mean best-chunk similarity of {len(best)} claims: {score} (weakest claim {weakest})",
    )


# --- Rank-aware retrieval ---------------------------------------------------------


def rank_retrieval_metrics(
    relevant_document_ids: Sequence[str],
    retrieved_document_ids: Sequence[str],
    k: int,
) -> dict[str, float]:
    """Document-level recall@k and MRR (reciprocal rank of the first relevant document).

    ``retrieved_document_ids`` is in rank order and may repeat a document (several chunks
    of one document); only its first position counts. Deterministic and offline, so it
    measures whatever embedder the pipeline was built with.
    """
    if k < 1:
        raise ValueError("k must be at least 1")
    relevant = set(relevant_document_ids)
    if not relevant:
        raise ValueError("rank_retrieval_metrics needs at least one relevant document id")
    ranked = list(dict.fromkeys(retrieved_document_ids))[:k]
    hits = [doc for doc in ranked if doc in relevant]
    first = next((i for i, doc in enumerate(ranked, start=1) if doc in relevant), None)
    return {
        "recall_at_k": round(len(hits) / len(relevant), 4),
        "mrr": round(1.0 / first, 4) if first else 0.0,
    }


def answer_relevance(question: str, answer: str, threshold: float = 0.5) -> Evaluation:
    """Evaluates whether the generated answer directly addresses terms in the question."""
    q_words = [w.lower() for w in re.findall(r"\b[A-Za-z0-9_-]+\b", question) if len(w) > 2]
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


def retrieval_metrics(expected_chunk_ids: set[str], retrieved_chunk_ids: list[str]) -> dict[str, float]:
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
    f1 = (2 * precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0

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
        "the",
        "a",
        "an",
        "is",
        "are",
        "was",
        "were",
        "and",
        "or",
        "in",
        "on",
        "at",
        "to",
        "for",
        "with",
        "by",
        "from",
        "of",
        "about",
        "it",
        "this",
        "that",
        "be",
        "what",
        "where",
        "when",
        "how",
        "who",
        "which",
        "can",
        "do",
        "does",
        "did",
    }
    q_words = [w.lower() for w in re.findall(r"\b[A-Za-z0-9]+\b", query) if len(w) > 2 and w.lower() not in stop_words]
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
    expected_facts: Sequence[Any] | None = None,
    relevant_document_ids: Sequence[str] | None = None,
    retrieval_k: int = 3,
) -> dict[str, Evaluation]:
    """Evaluates the RAG signals on a single RAG query result.

    Always returns the four gated signals (groundedness, context_relevance,
    citation_accuracy, truthful_refusal) plus term_groundedness and
    hallucination_rate (claim counts kept for pooling). ``fact_recall`` is
    added when the case has reference facts, and ``retrieval_recall_at_k`` /
    ``retrieval_mrr`` when it names relevant documents; refusal cases have neither.
    """
    if is_refusal and should_refuse:
        # Refusal is truthful and expected
        g_eval = Evaluation("groundedness", 1.0, True, "Truthful refusal contains no unsupported claims")
        tg_eval = Evaluation("term_groundedness", 1.0, True, "Truthful refusal contains no unsupported claims")
        c_eval = Evaluation("context_relevance", 1.0, True, "Refusal correctly identified absence of context")
        cit_eval = Evaluation("citation_accuracy", 1.0, True, "Refusal correctly emitted zero spurious citations")
        ref_eval = truthful_refusal(question, is_refusal=True, should_refuse=True)
        h_eval = hallucination_rate(answer, context_text, is_refusal=True)
    else:
        g_eval = groundedness(answer, context_text)
        tg_eval = term_groundedness(answer, context_text)
        c_eval = context_relevance(question, context_text)
        cit_eval = citation_accuracy(citations, retrieved_chunks, expected_document_ids)
        ref_eval = truthful_refusal(question, is_refusal=is_refusal, should_refuse=should_refuse)
        h_eval = hallucination_rate(answer, context_text, is_refusal=is_refusal)

    results = {
        "groundedness": g_eval,
        "context_relevance": c_eval,
        "citation_accuracy": cit_eval,
        "truthful_refusal": ref_eval,
        "term_groundedness": tg_eval,
        "hallucination_rate": h_eval,
    }
    if expected_facts:
        results["fact_recall"] = fact_recall(answer, expected_facts)
    if relevant_document_ids:
        retrieved_docs = [
            str(getattr(c, "document_id", None) or (c.get("document_id") if isinstance(c, dict) else ""))
            for c in retrieved_chunks
        ]
        ranks = rank_retrieval_metrics(relevant_document_ids, retrieved_docs, retrieval_k)
        results["retrieval_recall_at_k"] = Evaluation(
            "retrieval_recall_at_k",
            ranks["recall_at_k"],
            ranks["recall_at_k"] == 1.0,
            f"{ranks['recall_at_k']:.0%} of relevant documents in the top {retrieval_k}",
        )
        results["retrieval_mrr"] = Evaluation(
            "retrieval_mrr",
            ranks["mrr"],
            ranks["mrr"] > 0.0,
            f"Reciprocal rank of the first relevant document: {ranks['mrr']}",
        )
    return results


# Gated signals: always aggregated (1.0 when there are no results, as before).
GATED_RAG_METRICS = ("groundedness", "context_relevance", "citation_accuracy", "truthful_refusal")
# Reported, not gated: aggregated over the cases that have them; absent when none do.
REPORTED_RAG_METRICS = (
    "term_groundedness",
    "fact_recall",
    "retrieval_recall_at_k",
    "retrieval_mrr",
    "reference_similarity",
    "embedding_groundedness",
)


def aggregate_rag_benchmark(eval_results: list[dict[str, Evaluation]]) -> dict[str, float]:
    """Aggregates a batch of RAG evaluation results into mean scores for the Quality Gate.

    The four gated signals keep their old behaviour. Reported signals are averaged only
    over the cases that carry them (fact_recall and retrieval metrics exist only for
    answerable cases) and are left out when no case carries them.

    ``hallucination_rate`` is pooled, not averaged: total unsupported claims divided by
    total claims over every case, reported with ``hallucinated_claims`` and
    ``total_claims``. Reported, not gated; absent when no case carries a claim tally.
    """
    if not eval_results:
        return {k: 1.0 for k in GATED_RAG_METRICS}

    aggregated = {}
    for k in GATED_RAG_METRICS:
        scores = [res[k].score for res in eval_results if k in res]
        aggregated[k] = round(sum(scores) / len(scores), 4) if scores else 1.0
    for k in REPORTED_RAG_METRICS:
        scores = [res[k].score for res in eval_results if k in res]
        if scores:
            aggregated[k] = round(sum(scores) / len(scores), 4)

    tallies = [
        res["hallucination_rate"] for res in eval_results if isinstance(res.get("hallucination_rate"), ClaimTally)
    ]
    if tallies:
        unsupported = sum(t.unsupported_claims for t in tallies)
        total = sum(t.total_claims for t in tallies)
        aggregated["hallucination_rate"] = round(unsupported / total, 4) if total else 0.0
        aggregated["hallucinated_claims"] = unsupported
        aggregated["total_claims"] = total

    return aggregated
