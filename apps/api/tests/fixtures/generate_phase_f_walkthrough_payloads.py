"""Generate deterministic API-shaped payloads for the Phase F synthetic walkthrough.

Run from apps/api:

    uv run python tests/fixtures/generate_phase_f_walkthrough_payloads.py

Payloads are produced by the production scoring and serialization code paths
(`summarize_claim_support`, `compute_reliability_score`, `_tribunal_ask_response`).
No model calls are made. Output is written to apps/web/e2e/fixtures/phase-f/.
"""

from __future__ import annotations

import json
from pathlib import Path

from hallucination_tribunal.api.routes import _tribunal_ask_response
from hallucination_tribunal.constants.tribunal import (
    FINAL_RULING_STATUS_VALIDATED,
    OVERALL_VERDICT_POLICY_VERSION,
    RELIABILITY_SCORING_VERSION,
)
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    RetrievedSource,
    TribunalResult,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.scoring import (
    compute_reliability_score,
    summarize_claim_support,
)

API_DIR = Path(__file__).resolve().parents[2]
FIXTURE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = API_DIR.parent / "web" / "e2e" / "fixtures" / "phase-f"
SOURCE_CHUNK_ID = "chunk-walkthrough-1"
CREATED_AT = "2026-12-13T12:00:00"


def _source() -> RetrievedSource:
    return RetrievedSource(
        chunk_id=SOURCE_CHUNK_ID,
        document_id="doc-walkthrough-1",
        filename="ai_usage_policy.md",
        page_number=1,
        section_title=None,
        text="External LLM APIs require AI Governance Committee approval.",
        similarity_score=0.9,
    )


def _claim(index: int, text: str) -> Claim:
    return Claim.model_validate(
        {
            "claim_id": f"claim-{index}",
            "claim_text": text,
            "claim_type": "factual",
            "cited_sources": [],
            "extracted_from_sentence": text,
        }
    )


def _verdict(index: int, verdict: str, explanation: str) -> JudgeVerdict:
    return JudgeVerdict.model_validate(
        {
            "claim_id": f"claim-{index}",
            "verdict": verdict,
            "confidence": 0.9,
            "explanation": explanation,
            "supporting_sources": [SOURCE_CHUNK_ID],
            "recommended_revision": None,
        }
    )


def _computed_result(
    result_id: str,
    question: str,
    claims: list[Claim],
    verdicts: list[JudgeVerdict],
    *,
    validation_status: str | None,
) -> TribunalResult:
    support = summarize_claim_support(claims, verdicts)
    return TribunalResult(
        tribunal_result_id=result_id,
        question=question,
        final_answer="Synthetic walkthrough final ruling.",
        overall_verdict=support.overall_verdict,
        reliability_score=compute_reliability_score(verdicts),
        retrieved_sources=[_source()],
        witness_answer=WitnessAnswer(answer_text="Synthetic witness answer.", citations=[]),
        claims=claims,
        judge_verdicts=verdicts,
        created_at=CREATED_AT,
        reliability_scoring_version=RELIABILITY_SCORING_VERSION,
        overall_verdict_policy_version=OVERALL_VERDICT_POLICY_VERSION,
        verdict_distribution=support.verdict_distribution,
        unverified_share=support.unverified_share,
        material_contradictions=support.material_contradictions,
        material_contradiction_count=support.material_contradiction_count,
        final_ruling_validation_status=validation_status,
    )


def build_payloads() -> dict[str, TribunalResult]:
    nine_claims = [_claim(i, f"Policy statement {i} is supported.") for i in range(1, 10)]
    nine_claims.append(_claim(10, "External LLM APIs are banned outright."))
    nine_verdicts = [
        _verdict(i, "Supported", "Supported by policy text.") for i in range(1, 10)
    ]
    nine_verdicts.append(
        _verdict(10, "Contradicted", "Policy permits external APIs after approval.")
    )

    mixed_claims = [
        _claim(1, "External LLM APIs require approval."),
        _claim(2, "Approvals are reviewed quarterly."),
    ]
    mixed_verdicts = [
        _verdict(1, "Supported", "Supported by policy text."),
        _verdict(2, "Not Enough Evidence", "The corpus does not state a review cadence."),
    ]

    historical_raw = json.loads(
        (FIXTURE_DIR / "pre_phase_f_v2_stamped_result.json").read_text()
    )

    return {
        "scenario-1-nine-supported-one-contradicted": _computed_result(
            "walkthrough-1",
            "Are external LLM APIs banned?",
            nine_claims,
            nine_verdicts,
            validation_status=FINAL_RULING_STATUS_VALIDATED,
        ),
        "scenario-2-one-supported-one-nee": _computed_result(
            "walkthrough-2",
            "How are external LLM API approvals handled?",
            mixed_claims,
            mixed_verdicts,
            validation_status=FINAL_RULING_STATUS_VALIDATED,
        ),
        "scenario-3-historical-premature-stamp": TribunalResult.model_validate(
            historical_raw
        ),
        "scenario-4-empty-distribution": _computed_result(
            "walkthrough-4",
            "Question whose answer yields no extractable claims?",
            [],
            [],
            validation_status=None,
        ),
    }


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, result in build_payloads().items():
        body = _tribunal_ask_response(result).model_dump(mode="json")
        (OUTPUT_DIR / f"{name}.json").write_text(
            json.dumps(body, indent=2, sort_keys=True) + "\n"
        )
        print(f"wrote {name}.json")


if __name__ == "__main__":
    main()
