"""Independent retrieval query builders for tribunal agents."""

from __future__ import annotations

from hallucination_tribunal.models.domain import Claim, ProsecutorObjection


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


def build_judge_query(
    question: str,
    claims: list[Claim],
    objections: list[ProsecutorObjection] | None = None,
) -> str:
    """Build a Judge retrieval query distinct from the Prosecutor query.

    Critically assesses claim(s) and treats objection themes as allegations to
    check against authorized documents, without copying Prosecutor query text.
    """
    if not claims:
        raise ValueError("build_judge_query requires at least one claim")

    question_text = (question or "").strip()
    claim_texts = [c.claim_text.strip() for c in claims if c.claim_text and c.claim_text.strip()]
    if not claim_texts:
        raise ValueError("build_judge_query requires non-empty claim text")

    objection_notes: list[str] = []
    if objections:
        for objection in objections:
            theme = (objection.explanation or objection.objection_type or "").strip()
            if theme:
                objection_notes.append(theme[:240])

    allegation_suffix = ""
    if objection_notes:
        joined = "; ".join(f"({index}) {note}" for index, note in enumerate(objection_notes[:4], start=1))
        allegation_suffix = (
            " Allegations to verify or refute against documents (not assumed true): "
            f"{joined}."
        )

    if len(claim_texts) == 1:
        return (
            "Evaluate evidentiary support, contradictions, and gaps for this claim "
            "using authorized documents only. "
            f"User question context: {question_text}. "
            f"Claim under adjudication: {claim_texts[0]}."
            f"{allegation_suffix}"
        )

    numbered = "; ".join(
        f"({index}) {text}" for index, text in enumerate(claim_texts, start=1)
    )
    return (
        "Evaluate evidentiary support, contradictions, and gaps for these claims "
        "using authorized documents only. "
        f"User question context: {question_text}. "
        f"Claims under adjudication: {numbered}."
        f"{allegation_suffix}"
    )
