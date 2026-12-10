"""Independent retrieval query builders for tribunal agents."""

from __future__ import annotations

from hallucination_tribunal.models.domain import Claim

def build_prosecutor_query(question: str, claims: list[Claim]) -> str:
    """Build a Prosecutor retrieval query that investigates claims without confirmation bias.

    The query includes the user question as context and the claim text(s) as the
    investigation target. It does not lead with the Witness conclusion or ask the
    retriever to confirm that conclusion.
    """
    if not claims:
        raise ValueError("build_prosecutor_query requires at least one claim")

    question_text = (question or "").strip()
    claim_texts = [c.claim_text.strip() for c in claims if c.claim_text and c.claim_text.strip()]
    if not claim_texts:
        raise ValueError("build_prosecutor_query requires non-empty claim text")

    if len(claim_texts) == 1:
        return (
            "Investigate whether authorized documents support or contradict this claim. "
            f"User question context: {question_text}. "
            f"Claim under investigation: {claim_texts[0]}"
        )

    numbered = "; ".join(
        f"({index}) {text}" for index, text in enumerate(claim_texts, start=1)
    )
    return (
        "Investigate whether authorized documents support or contradict these claims. "
        f"User question context: {question_text}. "
        f"Claims under investigation: {numbered}"
    )
