"""Conservative recognition of pure Witness abstention.

Matching is exact against a closed set of whole-answer forms. Substring
matching is intentionally not used, so factual content that accompanies an
abstention is not discarded.
"""

from __future__ import annotations

import re

from hallucination_tribunal.models.domain import Claim
from hallucination_tribunal.tribunal.revision import INSUFFICIENT_EVIDENCE_ANSWER

_WHITESPACE_RE = re.compile(r"\s+")

# Application-generated canonical abstention for an empty authorized evidence pool.
APPLICATION_CANONICAL_ABSTENTION = INSUFFICIENT_EVIDENCE_ANSWER

# Closed whole-answer forms. A pure abstention must match one of these exactly
# after normalization. Additional sentences or factual clauses do not match.
_PURE_ABSTENTION_FORMS = frozenset(
    {
        "the provided documents do not contain enough evidence",
        "the provided documents do not contain enough evidence to answer",
        "the provided documents do not contain enough evidence to answer this question",
        "the documents do not contain enough evidence",
        "the documents do not contain enough evidence to answer this question",
        "insufficient evidence to answer this question",
    }
)


def normalize_abstention_text(text: str) -> str:
    """Normalize a whole answer for exact abstention comparison."""
    collapsed = _WHITESPACE_RE.sub(" ", (text or "").strip().lower())
    return collapsed.rstrip(".!?").strip()


def is_application_canonical_abstention(text: str) -> bool:
    """True only for the application-generated canonical abstention sentence."""
    return normalize_abstention_text(text) == normalize_abstention_text(
        APPLICATION_CANONICAL_ABSTENTION
    )


def is_pure_abstention(text: str) -> bool:
    """True when the entire answer is a recognized pure abstention form."""
    normalized = normalize_abstention_text(text)
    if not normalized:
        return False
    return normalized in _PURE_ABSTENTION_FORMS


def is_abstention_claim_text(text: str) -> bool:
    """True when a claim's own text is itself a pure abstention form."""
    return is_pure_abstention(text)


def drop_abstention_claims(claims: list[Claim]) -> list[Claim]:
    """Remove claims that are themselves pure abstention sentences.

    Factual, negative, uncertain, and document-content claims are retained.
    """
    return [claim for claim in claims if not is_abstention_claim_text(claim.claim_text)]
