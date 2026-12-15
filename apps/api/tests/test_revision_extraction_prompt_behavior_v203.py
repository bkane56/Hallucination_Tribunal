"""V2.0.3 behavioral red/green for revision extractor correction feedback.

Imports only interfaces present in both V2.0.2 (``a6ef1f7``) and V2.0.3:
``run_grounded_revision`` and domain models. It must FAIL by assertion on the
V2.0.2 baseline and PASS on V2.0.3 without edits.

Docket claim texts, verdicts and evidence chunk IDs below are OBSERVED from
production result a1198e48 (see
``v2_0_2_revision_extraction_incident_observed_facts.json``). The revised draft
and every extraction/assessment payload are SYNTHETIC. Not an exact replay:
production revision drafts remain unavailable.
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

# OBSERVED claim texts (two claims from a1198e48).
CLAIM_NAMING = "Syd Barrett was responsible for naming the band Pink Floyd."
CLAIM_TEA = "The band was formerly known as the Tea Set."
CID_NAMING = "71b999df-8e51-4bf4-b0dc-d2fdf11f0fd6"
CID_TEA = "be856ce7-8322-4105-a3a2-590ef77e6c46"
CHUNK_NAMING = "bdca6ea0-c019-4e80-8406-2f079a5258b6"
CHUNK_TEA = "b9d711ba-5e65-404a-a58f-80b76c04378a"

# SYNTHETIC revised draft restating OBSERVED claims (production drafts unavailable).
DRAFT = f"{CLAIM_NAMING.rstrip('.')} and {CLAIM_TEA.rstrip('.')}."
BAD_SPAN = "Syd Barrett naming the band formerly known Tea Set"
GOOD_CLAIMS = [
    {
        "claim_text": CLAIM_NAMING.rstrip("."),
        "claim_type": "factual",
        "cited_sources": [],
        "extracted_from_sentence": DRAFT,
    },
    {
        "claim_text": CLAIM_TEA.rstrip("."),
        "claim_type": "factual",
        "cited_sources": [],
        "extracted_from_sentence": DRAFT,
    },
]
BAD_CLAIMS = [
    {
        "claim_text": CLAIM_NAMING.rstrip("."),
        "claim_type": "factual",
        "cited_sources": [],
        "extracted_from_sentence": BAD_SPAN,
    }
]
CLAIMS = [
    Claim(
        claim_id=CID_NAMING,
        claim_text=CLAIM_NAMING,
        extracted_from_sentence=CLAIM_NAMING,
    ),
    Claim(
        claim_id=CID_TEA,
        claim_text=CLAIM_TEA,
        extracted_from_sentence=CLAIM_TEA,
    ),
]
VERDICTS = [
    JudgeVerdict(
        claim_id=CID_NAMING,
        verdict=Verdict.PARTIALLY_SUPPORTED,
        confidence=0.75,
        explanation="observed production verdict (abbreviated in test harness)",
        supporting_sources=[CHUNK_NAMING],
    ),
    JudgeVerdict(
        claim_id=CID_TEA,
        verdict=Verdict.SUPPORTED,
        confidence=0.85,
        explanation="observed production verdict (abbreviated in test harness)",
        supporting_sources=[CHUNK_TEA],
    ),
]
SOURCES = [
    RetrievedSource(
        chunk_id=CHUNK_NAMING,
        document_id="d66d7c71-487a-4cd4-8815-371899c9dca3",
        filename="Pink_Floyd.pdf",
        page_number=3,
        text="OBSERVED chunk association only; body not required for this red/green path.",
        similarity_score=0.9,
    ),
    RetrievedSource(
        chunk_id=CHUNK_TEA,
        document_id="d66d7c71-487a-4cd4-8815-371899c9dca3",
        filename="Pink_Floyd.pdf",
        page_number=30,
        text="OBSERVED chunk association only; body not required for this red/green path.",
        similarity_score=0.9,
    ),
]
WITNESS = WitnessAnswer(
    answer_text=(
        "Syd Barrett played a key role in Pink Floyd's early history as a founding "
        "member and the creator of the band's name. He was responsible for naming "
        "the band, which was inspired by the names of two blues musicians, Pink "
        "Anderson and Floyd Council. This occurred while the band was formerly "
        "known as the Tea Set and had to rebrand due to another band using that "
        "name. By 1966, Barrett was also central to the band's sound, contributing "
        "significantly with his innovative guitar playing and experimentation with "
        "musical effects."
    ),
    citations=[],
)


def _fenced(content: str, label: str) -> str:
    match = re.search(
        rf"BEGIN_UNTRUSTED_DATA: {label} ===\ncontent_byte_length=\d+\n(.*?)\n=== END_UNTRUSTED_DATA: {label} ===",
        content,
        re.DOTALL,
    )
    assert match, label
    return match.group(1)


def _assess(row: dict[str, Any]) -> dict[str, Any]:
    text = row["claim_text"]
    if "Tea Set" in text:
        cid, chunk = CID_TEA, CHUNK_TEA
    else:
        cid, chunk = CID_NAMING, CHUNK_NAMING
    return {
        "revised_claim_id": row["revised_claim_id"],
        "docket_claim_ids": [cid],
        "evidence_chunk_ids": [chunk],
        "outcome": "supported_by_evidence",
        "rationale": "synthetic",
    }


class ScriptedModel:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.saw_extractor_feedback = False

    async def __call__(self, name: str, content: str, schema: Any) -> Any:
        self.calls.append((name, content))
        if name in ("final_revision", "final_revision_correction"):
            return {"final_answer": DRAFT, "citation_chunk_ids": [CHUNK_NAMING]}
        if name == "revision_claim_extraction":
            if "correction_feedback" in content and (
                "originating" in content.lower()
                or "contiguous span" in content.lower()
                or "dropped" in content.lower()
            ):
                self.saw_extractor_feedback = True
                return {"claims": GOOD_CLAIMS}
            return {"claims": BAD_CLAIMS}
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
async def test_extractor_receives_actionable_feedback_and_recovers_without_reviser_rewrite():
    model = ScriptedModel()

    outcome = await run_grounded_revision(
        witness=WITNESS,
        verdicts=VERDICTS,
        claims=CLAIMS,
        sources=SOURCES,
        question=(
            "According to Pink_Floyd.pdf, what role did Syd Barrett play in "
            "Pink Floyd's early history? Support your answer with citations "
            "from the document."
        ),
        call_llm=model,
    )

    assert model.saw_extractor_feedback, (
        "the revision extractor did not receive actionable rejection feedback"
    )
    assert outcome.used_fallback is False
    assert "final_revision_correction" not in [n for n, _ in model.calls]
    assert [n for n, _ in model.calls].count("revision_claim_extraction") == 2
