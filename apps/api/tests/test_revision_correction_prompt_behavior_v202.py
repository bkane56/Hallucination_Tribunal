"""V2.0.2 behavioral red/green comparison for Final Revision correction feedback.

This module imports only interfaces that exist unchanged in both V2.0.1
(``bb61e21``) and V2.0.2: ``run_grounded_revision`` and the domain models. It must
FAIL by assertion on the V2.0.1 baseline and PASS on V2.0.2 without edits.

The scripted reviser behaves like a cooperative model with one limitation: it can
only act on a failing assertion that the correction prompt shows it. It splits the
compound assertion only when the assertion text appears in the correction prompt
outside the prior draft and the docket (V2.0.1 sends an unexplained error string
that cites an internal identifier and no assertion text).

All model responses are SYNTHETIC. The scenario reproduces the failure condition
of production incident a89eab62-b628-4363-9441-53f40227f190 (a revised assertion
with no single primary docket claim after a correction pass). It is not an exact
replay: the real drafts and assessor payloads were not recorded.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.revision import run_grounded_revision

CLAIM_TECHNIQUES = "Syd Barrett explored sound possibilities with unusual techniques."
CLAIM_BOOKINGS = "Syd Barrett helped the band secure performances at the Marquee Club."
COMPOUND = "Barrett's sound techniques led to early bookings at the Marquee Club."
SPLIT_DRAFT = f"{CLAIM_TECHNIQUES} {CLAIM_BOOKINGS}"
OUTSIDE_PROMPT_LABELS = (
    "prior_revised_answer",
    "claim_docket_with_verdicts",
    "authorized_evidence_texts",
    "authorized_evidence_chunk_ids",
    "original_user_question",
)

DOCKET = [("d1", CLAIM_TECHNIQUES), ("d2", CLAIM_BOOKINGS)]
CLAIMS = [Claim(claim_id=i, claim_text=t, extracted_from_sentence=t) for i, t in DOCKET]
VERDICTS = [
    JudgeVerdict(
        claim_id=i,
        verdict=Verdict.PARTIALLY_SUPPORTED,
        confidence=0.8,
        explanation="synthetic",
        supporting_sources=[f"chunk-{i}"],
    )
    for i, _ in DOCKET
]
SOURCES = [
    RetrievedSource(
        chunk_id=f"chunk-{i}",
        document_id="doc-1",
        filename="Pink_Floyd.pdf",
        page_number=1,
        text=t,
        similarity_score=0.9,
    )
    for i, t in DOCKET
]


def _fenced(content: str, label: str) -> str:
    match = re.search(
        rf"BEGIN_UNTRUSTED_DATA: {label} ===\ncontent_byte_length=\d+\n(.*?)\n=== END_UNTRUSTED_DATA: {label} ===",
        content,
        re.DOTALL,
    )
    assert match, label
    return match.group(1)


def _outside_docket_and_prior_draft(content: str) -> str:
    text = content
    for label in OUTSIDE_PROMPT_LABELS:
        text = re.sub(
            rf"=== BEGIN_UNTRUSTED_DATA: {label} ===\n.*?\n=== END_UNTRUSTED_DATA: {label} ===",
            "",
            text,
            flags=re.DOTALL,
        )
    return text


def _assess(row: dict[str, Any]) -> dict[str, Any]:
    by_text = {CLAIM_TECHNIQUES: "d1", CLAIM_BOOKINGS: "d2"}
    text = row["claim_text"]
    if text == COMPOUND:
        # The assessor sees the compound assertion spanning both docket claims.
        ids, chunks = ["d1", "d2"], ["chunk-d1", "chunk-d2"]
    elif text in by_text:
        ids, chunks = [by_text[text]], [f"chunk-{by_text[text]}"]
    else:
        return {
            "revised_claim_id": row["revised_claim_id"],
            "docket_claim_ids": [],
            "evidence_chunk_ids": [],
            "outcome": "newly_introduced_ungrounded",
            "rationale": "synthetic",
        }
    return {
        "revised_claim_id": row["revised_claim_id"],
        "docket_claim_ids": ids,
        "evidence_chunk_ids": chunks,
        "outcome": "supported_by_evidence",
        "rationale": "synthetic",
    }


class ScriptedModel:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, name: str, content: str, schema: Any) -> Any:
        self.calls.append((name, content))
        if name == "final_revision":
            return {"final_answer": COMPOUND, "citation_chunk_ids": ["chunk-d1"]}
        if name == "final_revision_correction":
            shown = _outside_docket_and_prior_draft(content)
            answer = SPLIT_DRAFT if COMPOUND in shown else COMPOUND
            return {"final_answer": answer, "citation_chunk_ids": ["chunk-d1"]}
        if name == "revision_claim_extraction":
            answer = _fenced(content, "revised_final_answer")
            sentences = [s.strip() for s in re.findall(r"[^.]+\.", answer)]
            return {
                "claims": [
                    {
                        "claim_text": s,
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": s,
                    }
                    for s in sentences
                ]
            }
        if name == "revision_semantic_assessment":
            rows = json.loads(_fenced(content, "revised_factual_claims_to_assess"))
            return {
                "extraction_coverage": {
                    "status": "complete",
                    "omitted_assertions": [],
                    "misclassified_claim_ids": [],
                    "rationale": "ok",
                },
                "assessments": [_assess(row) for row in rows],
            }
        raise AssertionError(name)


@pytest.mark.asyncio
async def test_correction_prompt_shows_the_failing_assertion_so_the_reviser_can_split_it():
    model = ScriptedModel()

    outcome = await run_grounded_revision(
        witness=WitnessAnswer(answer_text="synthetic witness answer", citations=[]),
        verdicts=VERDICTS,
        claims=CLAIMS,
        sources=SOURCES,
        question="According to Pink_Floyd.pdf, what role did Syd Barrett play?",
        call_llm=model,
    )

    correction_calls = [c for n, c in model.calls if n == "final_revision_correction"]
    assert len(correction_calls) == 1
    assert COMPOUND in _outside_docket_and_prior_draft(correction_calls[0]), (
        "the correction prompt does not tell the reviser which assertion failed"
    )
    assert outcome.used_fallback is False
    assert outcome.final_answer == SPLIT_DRAFT
    assert len(model.calls) == 6
