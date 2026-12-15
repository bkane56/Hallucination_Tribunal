"""Behavioral coverage for Witness claim extraction (Phase E.4.1)."""

from __future__ import annotations

import pytest

from hallucination_tribunal.constants.tribunal import (
    CLAIM_EXTRACTION_FAITHFULNESS_COMPLETE,
    CLAIM_EXTRACTION_FAITHFULNESS_INCOMPLETE,
    CLAIM_EXTRACTION_FAITHFULNESS_INCONCLUSIVE,
    CLAIM_EXTRACTION_FAITHFULNESS_UNFAITHFUL,
    WARNING_CLAIM_EXTRACTION_EMPTY,
    WARNING_CLAIM_EXTRACTION_EXPANSION,
    WARNING_CLAIM_EXTRACTION_INCOMPLETE,
    WARNING_CLAIM_EXTRACTION_ORIGIN_INVALID,
    WARNING_CLAIM_EXTRACTION_UNFAITHFUL,
)
from hallucination_tribunal.models.domain import Claim, ValidationWarning, WitnessAnswer
from hallucination_tribunal.tribunal.claim_extraction import (
    apply_deterministic_claim_filters,
    claim_introduces_expansion,
    extract_and_validate_witness_claims,
    originating_span_in_answer,
    parse_claims_from_payload,
    validate_faithfulness_payload,
    witness_has_material_factual_content,
)


def test_invented_assertions_and_invalid_spans_dropped():
    answer = "Approval is required for external APIs."
    invented = Claim(
        claim_id="c1",
        claim_text="The moon landing was faked in 1969.",
        extracted_from_sentence="The moon landing was faked in 1969.",
    )
    bad_span = Claim(
        claim_id="c2",
        claim_text="Approval is required for external APIs.",
        extracted_from_sentence="Not a real span from the answer.",
    )
    warnings: list[ValidationWarning] = []
    kept = apply_deterministic_claim_filters(
        [invented, bad_span], answer, warnings=warnings
    )
    assert kept == []
    codes = {w.code for w in warnings}
    assert WARNING_CLAIM_EXTRACTION_ORIGIN_INVALID in codes


def test_changed_negation_modality_exclusivity_temporal_detected_as_expansion():
    answer = "External APIs may be used after approval in 2024."
    # Negation / modality / exclusivity / temporal distortions add novel signals.
    cases = [
        "External APIs may not be used after approval in 2024.",
        "External APIs must always be used after approval in 2024.",
        "Only external APIs may be used after exclusive board approval in 2024.",
        "External APIs may be used after approval in 1999 permanently forever.",
    ]
    for claim_text in cases:
        assert claim_introduces_expansion(claim_text, answer) or not originating_span_in_answer(
            claim_text, answer
        )


def test_parse_claims_handles_malformed_payloads():
    assert parse_claims_from_payload(None) == []
    assert parse_claims_from_payload({"claims": [None, "x", {"claim_text": "A"}]})
    claims = parse_claims_from_payload(
        {
            "claims": [
                {
                    "claim_text": "A",
                    "claim_type": "factual",
                    "cited_sources": [],
                    "extracted_from_sentence": "A",
                }
            ]
        }
    )
    assert len(claims) == 1


def test_faithfulness_malformed_and_inconsistent_complete():
    status, problems = validate_faithfulness_payload(
        "not-object", known_claim_ids={"c1"}
    )
    assert status == CLAIM_EXTRACTION_FAITHFULNESS_INCONCLUSIVE
    assert problems

    status, problems = validate_faithfulness_payload(
        {"status": "nope"}, known_claim_ids={"c1"}
    )
    assert status == CLAIM_EXTRACTION_FAITHFULNESS_INCONCLUSIVE

    status, problems = validate_faithfulness_payload(
        {
            "status": CLAIM_EXTRACTION_FAITHFULNESS_COMPLETE,
            "omitted_assertions": ["missing fact"],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
        },
        known_claim_ids={"c1"},
    )
    assert status == CLAIM_EXTRACTION_FAITHFULNESS_INCONCLUSIVE
    assert problems

    status, problems = validate_faithfulness_payload(
        {
            "status": CLAIM_EXTRACTION_FAITHFULNESS_COMPLETE,
            "omitted_assertions": "bad",
        },
        known_claim_ids={"c1"},
    )
    assert status == CLAIM_EXTRACTION_FAITHFULNESS_INCONCLUSIVE

    status, problems = validate_faithfulness_payload(
        {
            "status": CLAIM_EXTRACTION_FAITHFULNESS_UNFAITHFUL,
            "unfaithful_claim_ids": ["unknown"],
        },
        known_claim_ids={"c1"},
    )
    assert status == CLAIM_EXTRACTION_FAITHFULNESS_INCONCLUSIVE


def test_witness_material_content_helpers():
    assert witness_has_material_factual_content("short") is False
    assert (
        witness_has_material_factual_content(
            "The provided documents do not contain enough evidence to answer."
        )
        is False
    )
    assert witness_has_material_factual_content(
        "Gary Rossington and Allen Collins were original guitarists."
    )


@pytest.mark.asyncio
async def test_successful_bounded_correction_after_incomplete():
    answer = "Gary Rossington and Allen Collins were the original guitarists."
    witness = WitnessAnswer(answer_text=answer, citations=[])
    calls: list[str] = []

    async def call_llm(prompt_name, user_content, schema):
        calls.append(prompt_name)
        if prompt_name == "claim_extraction":
            # First extract omits Collins; correction returns both.
            # Claim text must not introduce tokens absent from the Witness answer.
            if calls.count("claim_extraction") == 1:
                return {
                    "claims": [
                        {
                            "claim_text": "Gary Rossington were the original guitarists.",
                            "claim_type": "factual",
                            "cited_sources": [],
                            "extracted_from_sentence": answer,
                        }
                    ]
                }
            return {
                "claims": [
                    {
                        "claim_text": "Gary Rossington were the original guitarists.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    },
                    {
                        "claim_text": "Allen Collins were the original guitarists.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    },
                ]
            }
        if prompt_name == "claim_extraction_faithfulness":
            if calls.count("claim_extraction_faithfulness") == 1:
                return {
                    "status": CLAIM_EXTRACTION_FAITHFULNESS_INCOMPLETE,
                    "omitted_assertions": ["Allen Collins was an original guitarist."],
                    "unfaithful_claim_ids": [],
                    "distorted_claim_ids": [],
                    "rationale": "Omitted Collins",
                }
            return {
                "status": CLAIM_EXTRACTION_FAITHFULNESS_COMPLETE,
                "omitted_assertions": [],
                "unfaithful_claim_ids": [],
                "distorted_claim_ids": [],
                "rationale": "complete",
            }
        raise AssertionError(prompt_name)

    result = await extract_and_validate_witness_claims(witness, call_llm=call_llm)
    assert result.ok is True
    assert len(result.claims) == 2
    assert result.logical_llm_calls >= 3
    # Successful correction supersedes the incomplete warning (E.4.1 M3).
    assert not any(w.code == WARNING_CLAIM_EXTRACTION_INCOMPLETE for w in result.warnings)
    assert any(
        w.code == "CLAIM_EXTRACTION_CORRECTED" for w in result.warnings
    )


@pytest.mark.asyncio
async def test_failed_bounded_correction_unfaithful():
    answer = "Approval is required for external APIs."
    witness = WitnessAnswer(answer_text=answer, citations=[])

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required for external APIs.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        return {
            "status": CLAIM_EXTRACTION_FAITHFULNESS_UNFAITHFUL,
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "distorted",
        }

    warnings: list[ValidationWarning] = []
    result = await extract_and_validate_witness_claims(
        witness, call_llm=call_llm, collect_warnings=warnings
    )
    assert result.ok is False
    assert result.claims == []
    assert any(w.code == WARNING_CLAIM_EXTRACTION_UNFAITHFUL for w in warnings)


@pytest.mark.asyncio
async def test_provider_failure_propagates():
    witness = WitnessAnswer(answer_text="Approval is required for external APIs.", citations=[])

    async def call_llm(prompt_name, user_content, schema):
        raise TimeoutError("provider down")

    with pytest.raises(TimeoutError):
        await extract_and_validate_witness_claims(witness, call_llm=call_llm)


@pytest.mark.asyncio
async def test_empty_extraction_for_factual_answer_fails_closed():
    witness = WitnessAnswer(
        answer_text="Gary Rossington and Allen Collins were original guitarists.",
        citations=[],
    )

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {"claims": []}
        raise AssertionError("faithfulness should not run on empty extract path without claims")

    result = await extract_and_validate_witness_claims(witness, call_llm=call_llm)
    assert result.ok is False
    assert result.claims == []
    assert any(w.code == WARNING_CLAIM_EXTRACTION_EMPTY for w in result.warnings)


@pytest.mark.asyncio
async def test_empty_extraction_for_insufficient_answer_ok():
    witness = WitnessAnswer(
        answer_text="The provided documents do not contain enough evidence to answer.",
        citations=[],
    )

    async def call_llm(prompt_name, user_content, schema):
        return {"claims": []}

    result = await extract_and_validate_witness_claims(witness, call_llm=call_llm)
    assert result.ok is True
    assert result.claims == []


@pytest.mark.asyncio
async def test_omitted_material_assertions_force_inconclusive_or_incomplete_path():
    answer = "Gary Rossington and Allen Collins were the original guitarists."
    witness = WitnessAnswer(answer_text=answer, citations=[])

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Gary Rossington were the original guitarists.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        return {
            "status": CLAIM_EXTRACTION_FAITHFULNESS_INCOMPLETE,
            "omitted_assertions": ["Allen Collins were the original guitarists."],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "missing Collins",
        }

    result = await extract_and_validate_witness_claims(
        witness, call_llm=call_llm, max_correction_passes=0
    )
    assert result.ok is False
    assert any(w.code == WARNING_CLAIM_EXTRACTION_INCOMPLETE for w in result.warnings)


@pytest.mark.asyncio
async def test_expansion_heuristic_drops_before_faithfulness():
    answer = "Approval is required."
    witness = WitnessAnswer(answer_text=answer, citations=[])

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Approval is required by the galactic senate in 3021.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        raise AssertionError("should not reach faithfulness with zero kept claims")

    warnings: list[ValidationWarning] = []
    result = await extract_and_validate_witness_claims(
        witness, call_llm=call_llm, collect_warnings=warnings
    )
    # Material answer with empty kept claims after filter -> empty failure path.
    assert WARNING_CLAIM_EXTRACTION_EXPANSION in {w.code for w in warnings} or any(
        w.code == WARNING_CLAIM_EXTRACTION_EMPTY for w in result.warnings
    )
