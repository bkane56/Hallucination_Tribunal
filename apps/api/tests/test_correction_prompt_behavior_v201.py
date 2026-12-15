"""Red/green behavioral regression for the V2.0.1 correction prompt.

This module deliberately imports only names that exist in V2.0.0 and V2.0.1
(``WitnessAnswer`` and ``extract_and_validate_witness_claims``) and asserts only on
observable behavior. On V2.0.0 it fails by assertion, because the correction call
sends the same prompt as the first call. On V2.0.1 it passes. It can be copied into
a V2.0.0 worktree unchanged to reproduce the red result.

All model responses are scripted. There are no provider, network or file calls.
The Witness answer is a short synthetic text, not production data.
"""

from __future__ import annotations

from typing import Any

import pytest

from hallucination_tribunal.models.domain import WitnessAnswer
from hallucination_tribunal.tribunal.claim_extraction import (
    extract_and_validate_witness_claims,
)

ANSWER = (
    "Barrett played a pivotal role in attracting attention from managers. "
    "He was a founding member of the band."
)
OMITTED_ASSERTION = "Barrett attracted attention from managers."
ASSESSOR_RATIONALE = "RATIONALE_MUST_NOT_LEAK"

FOUNDING = {
    "claim_text": "Barrett was a founding member of the band.",
    "claim_type": "factual",
    "cited_sources": [],
    "extracted_from_sentence": "a founding member of the band",
}
# Reworded from "attracting" to "attracted": rejected by the lexical expansion filter.
REWORDED = {
    "claim_text": "Barrett attracted attention from managers.",
    "claim_type": "factual",
    "cited_sources": [],
    "extracted_from_sentence": "attracting attention from managers",
}
# Faithful to the answer's own wording: accepted.
FAITHFUL = {
    "claim_text": "Barrett had a pivotal role in attracting attention from managers.",
    "claim_type": "factual",
    "cited_sources": [],
    "extracted_from_sentence": "attracting attention from managers",
}


def _assessment(status: str, omitted: list[str]) -> dict[str, Any]:
    return {
        "status": status,
        "omitted_assertions": omitted,
        "unfaithful_claim_ids": [],
        "distorted_claim_ids": [],
        "rationale": ASSESSOR_RATIONALE,
    }


@pytest.mark.asyncio
async def test_correction_prompt_carries_actionable_feedback_and_recovers():
    extraction_inputs: list[str] = []

    async def call_llm(
        prompt_name: str, user_content: str, schema: Any
    ) -> dict[str, Any]:
        if prompt_name == "claim_extraction":
            extraction_inputs.append(user_content)
            # A cooperative extractor repairs the claim only if the correction prompt
            # tells it what was missing. Otherwise it repeats the first output.
            if OMITTED_ASSERTION in user_content and len(extraction_inputs) > 1:
                return {"claims": [FOUNDING, FAITHFUL]}
            return {"claims": [FOUNDING, REWORDED]}
        # Faithfulness assessor: complete only when the faithful claim is present.
        if "had a pivotal role" in user_content:
            return _assessment("complete", [])
        return _assessment("incomplete", [OMITTED_ASSERTION])

    result = await extract_and_validate_witness_claims(
        WitnessAnswer(answer_text=ANSWER, citations=[]),
        call_llm=call_llm,
        collect_warnings=[],
    )

    assert len(extraction_inputs) == 2, "exactly one correction pass is allowed"
    first, correction = extraction_inputs
    assert correction != first, (
        "the correction prompt must differ from the first prompt"
    )
    assert OMITTED_ASSERTION in correction, (
        "assessor omissions must reach the extractor"
    )
    assert OMITTED_ASSERTION not in first
    assert ASSESSOR_RATIONALE not in correction, (
        "assessor rationale must not be forwarded"
    )
    assert result.ok is True
    assert [c.claim_text for c in result.claims] == [
        FOUNDING["claim_text"],
        FAITHFUL["claim_text"],
    ]
