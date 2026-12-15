"""Phase E.4.4 claim extraction integrity regressions."""

from __future__ import annotations

import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from hallucination_tribunal.constants.tribunal import (
    CLAIM_EXTRACTION_FAILURE_ANSWER,
    CLAIM_EXTRACTION_FAILURE_NOTICE,
    WARNING_CLAIM_EXTRACTION_CORRECTED,
    WARNING_CLAIM_EXTRACTION_EXPANSION,
    WARNING_CLAIM_EXTRACTION_INCOMPLETE,
    WARNING_CLAIM_EXTRACTION_ORIGIN_INVALID,
    WARNING_CLAIM_EXTRACTION_UNFAITHFUL,
)
from hallucination_tribunal.models.domain import (
    Claim,
    RetrievedSource,
    ValidationWarning,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.claim_extraction import (
    apply_deterministic_claim_filters,
    claim_introduces_expansion,
    extract_and_validate_witness_claims,
    originating_span_in_answer,
    run_faithfulness_assessment,
    validate_faithfulness_payload,
)
from hallucination_tribunal.tribunal.orchestrator import TribunalOrchestrator
from hallucination_tribunal.tribunal.prompts import load_prompt
from hallucination_tribunal.tribunal.revision import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    extract_claims_from_revised_answer,
)

LYNYRD_ANSWER = (
    "The guitarists for Lynyrd Skynyrd include:\n"
    "1. Gary Rossington\n"
    "2. Allen Collins\n"
    "3. Ed King (who was replaced by Steve Gaines in 1976)\n"
    "4. Steve Gaines"
)

BULLET_ANSWER = (
    "The guitarists for Lynyrd Skynyrd include:\n"
    "- Gary Rossington\n"
    "- Allen Collins\n"
    "- Ed King (who was replaced by Steve Gaines in 1976)\n"
    "- Steve Gaines"
)


def _claim(claim_id: str, text: str, span: str) -> Claim:
    return Claim(
        claim_id=claim_id,
        claim_text=text,
        extracted_from_sentence=span,
    )


def _kept_ids(claims: list[Claim], answer: str) -> list[str]:
    return [claim.claim_id for claim in apply_deterministic_claim_filters(claims, answer)]


def test_numbered_list_with_shared_introduction_keeps_reconstructed_claim():
    claims = [
        _claim(
            "c1",
            "Gary Rossington is one of the guitarists for Lynyrd Skynyrd.",
            "1. Gary Rossington",
        )
    ]
    assert _kept_ids(claims, LYNYRD_ANSWER) == ["c1"]


def test_bulleted_list_keeps_verbatim_item_span():
    assert originating_span_in_answer("- Allen Collins", BULLET_ANSWER)
    claims = [
        _claim(
            "c1",
            "Allen Collins is one of the guitarists for Lynyrd Skynyrd.",
            "- Allen Collins",
        )
    ]
    assert _kept_ids(claims, BULLET_ANSWER) == ["c1"]


def test_short_multiword_name_span_is_kept():
    assert originating_span_in_answer("Ed King", LYNYRD_ANSWER) is True
    assert originating_span_in_answer("not", "Another note cannot be nothing.") is False
    assert originating_span_in_answer("King", LYNYRD_ANSWER) is False
    assert originating_span_in_answer("...", LYNYRD_ANSWER) is False
    assert originating_span_in_answer("", LYNYRD_ANSWER) is False
    claims = [
        _claim("c1", "Ed King is one of the guitarists for Lynyrd Skynyrd.", "Ed King")
    ]
    assert _kept_ids(claims, LYNYRD_ANSWER) == ["c1"]


def test_parenthetical_qualification_and_date_are_kept():
    span = "Ed King (who was replaced by Steve Gaines in 1976)"
    assert originating_span_in_answer(span, LYNYRD_ANSWER)
    claims = [
        _claim(
            "c1",
            "Ed King was replaced by Steve Gaines in 1976.",
            span,
        )
    ]
    assert _kept_ids(claims, LYNYRD_ANSWER) == ["c1"]


def test_multiple_assertions_in_one_list_item_are_kept():
    span = "3. Ed King (who was replaced by Steve Gaines in 1976)"
    claims = [
        _claim("c1", "Ed King is one of the guitarists for Lynyrd Skynyrd.", span),
        _claim("c2", "Steve Gaines replaced Ed King in 1976.", span),
    ]
    assert _kept_ids(claims, LYNYRD_ANSWER) == ["c1", "c2"]


def test_faithful_standalone_and_plural_reconstruction_are_kept():
    answer = "The original guitarists were Brian May and Roger Taylor."
    claims = [
        _claim(
            "c1",
            "Brian May was an original guitarist.",
            "Brian May",
        )
    ]
    assert claim_introduces_expansion(claims[0].claim_text, answer) is False
    assert claim_introduces_expansion(
        "The original guitarist were Brian May and Roger Taylor.",
        answer,
    ) is False
    assert _kept_ids(claims, answer) == ["c1"]


def test_invented_originating_span_is_rejected():
    invented = "Steve Gaines replaced Ed King in 1976"
    assert originating_span_in_answer(invented, LYNYRD_ANSWER) is False
    warnings: list[ValidationWarning] = []
    kept = apply_deterministic_claim_filters(
        [_claim("c1", invented + ".", invented)],
        LYNYRD_ANSWER,
        warnings=warnings,
    )
    assert kept == []
    assert any(w.code == WARNING_CLAIM_EXTRACTION_ORIGIN_INVALID for w in warnings)


def test_introduced_entities_and_dates_are_rejected():
    answer = "The original guitarists were Brian May and Roger Taylor."
    warnings: list[ValidationWarning] = []
    kept = apply_deterministic_claim_filters(
        [
            _claim(
                "c1",
                "Brian May and Freddie Mercury were the original guitarists.",
                answer,
            ),
            _claim(
                "c2",
                "The original guitarists were Brian May and Roger Taylor in 1975.",
                answer,
            ),
        ],
        answer,
        warnings=warnings,
    )
    assert kept == []
    assert any(w.code == WARNING_CLAIM_EXTRACTION_EXPANSION for w in warnings)


def test_faithful_but_false_assertion_survives_deterministic_filters():
    claims = [
        _claim(
            "c1",
            "Ed King was replaced by Steve Gaines in 1976.",
            "Ed King (who was replaced by Steve Gaines in 1976)",
        )
    ]
    assert _kept_ids(claims, LYNYRD_ANSWER) == ["c1"]


def test_origin_span_edge_cases_and_grammatical_forms():
    assert originating_span_in_answer(" - ", "Ed King spoke.") is False
    assert originating_span_in_answer("1. Ed", "1. Ed King spoke.") is False
    assert originating_span_in_answer("not no", "not no later than noon.") is False
    assert originating_span_in_answer(
        "Ed King",
        "Ed Kingly arrived. Ed King spoke.",
    )
    assert originating_span_in_answer("never", "never approved the request.") is False
    assert claim_introduces_expansion("...", "Approval is required.") is False
    assert (
        claim_introduces_expansion(
            "The policy covers two boxes.",
            "The policy covers two box shipments.",
        )
        is False
    )
    assert (
        claim_introduces_expansion(
            "The policy lists company names.",
            "The policy lists company name records.",
        )
        is False
    )
    assert (
        claim_introduces_expansion(
            "The published policy is listed.",
            "The published policies are listed.",
        )
        is False
    )
    status, _problems = validate_faithfulness_payload(
        {
            "status": "complete",
            "omitted_assertions": None,
            "unfaithful_claim_ids": None,
            "distorted_claim_ids": None,
        },
        known_claim_ids={"c1"},
    )
    assert status == "complete"
    status, problems = validate_faithfulness_payload(
        {
            "status": "unfaithful",
            "omitted_assertions": None,
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": ["unknown"],
        },
        known_claim_ids={"c1"},
    )
    assert status == "inconclusive"
    assert problems


def test_faithfulness_rationale_stays_out_of_warnings_when_diagnostics_enabled(
    monkeypatch, tmp_path
):
    from hallucination_tribunal.core.config import get_settings
    from hallucination_tribunal.tribunal.claim_extraction import (
        _retain_rejected_semantic_claims,
    )
    from hallucination_tribunal.tribunal.validation_logging import (
        begin_execution_logging,
    )

    monkeypatch.setenv("TRIBUNAL_DEV_DIAGNOSTICS", "true")
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DIAGNOSTICS_DIRECTORY", str(tmp_path))
    get_settings.cache_clear()
    begin_execution_logging("11111111-1111-1111-1111-111111111111")
    claim = _claim("c1", "Ed King was replaced by Steve Gaines in 1976.", "Ed King")
    _retain_rejected_semantic_claims(
        [claim],
        status="unfaithful",
        payload={"rationale": "SECRET_MODEL_RATIONALE"},
        extraction_attempt="initial",
    )
    _retain_rejected_semantic_claims(
        [claim],
        status="unfaithful",
        payload={"rationale": "  "},
        extraction_attempt="initial",
    )
    _retain_rejected_semantic_claims(
        [claim],
        status="inconclusive",
        payload={"raw": {"rationale": "nested rationale"}},
        extraction_attempt="correction",
    )
    _retain_rejected_semantic_claims(
        [claim],
        status="unfaithful",
        payload={},
        extraction_attempt="initial",
    )
    written = list(tmp_path.glob("rejected_claim_*.json"))
    assert written
    assert all(
        "11111111-1111-1111-1111-111111111111" in path.read_text(encoding="utf-8")
        for path in written
    )
    get_settings.cache_clear()


def test_noncontiguous_span_is_not_accepted():
    joined = "The guitarists for Lynyrd Skynyrd include: Gary Rossington"
    assert originating_span_in_answer(joined, LYNYRD_ANSWER) is False


def test_prompt_contract_explains_span_roles_and_assessor_limits():
    extraction = load_prompt("claim_extraction")["system"]
    revision = load_prompt("revision_claim_extraction")["system"]
    faithfulness = load_prompt("claim_extraction_faithfulness")["system"]
    for text in (extraction, revision):
        assert "claim_text" in text
        assert "extracted_from_sentence" in text
        assert "standalone factual assertion" in text
        assert "verbatim contiguous span" in text
    assert "Shared introductory context" in extraction
    assert "List items" in extraction
    assert "Parenthetical qualifications" in extraction
    lowered = faithfulness.lower()
    assert "do not receive retrieved documents" in lowered
    assert "determine whether the witness is factually correct" in lowered
    assert "outside knowledge" in lowered
    assert "appears false" in lowered
    assert "prosecutor or judge" in lowered
    assert "omitted" in lowered
    assert "invented, altered, or distorted" in lowered


@pytest.mark.asyncio
async def test_pure_abstention_and_nonmaterial_empty_extraction_paths():
    warnings: list[ValidationWarning] = []
    abstained = await extract_and_validate_witness_claims(
        WitnessAnswer(
            answer_text="The provided documents do not contain enough evidence.",
            citations=[],
        ),
        call_llm=lambda *args, **kwargs: None,
        collect_warnings=warnings,
    )
    assert abstained.ok is True
    assert abstained.claims == []

    async def empty_llm(prompt_name, user_content, schema):
        return {"claims": []}

    short = await extract_and_validate_witness_claims(
        WitnessAnswer(answer_text="Noted.", citations=[]),
        call_llm=empty_llm,
    )
    assert short.ok is True
    assert short.claims == []

    async def correction_clears(prompt_name, user_content, schema):
        return {"claims": []}

    cleared = await extract_and_validate_witness_claims(
        WitnessAnswer(answer_text="Noted.", citations=[]),
        call_llm=correction_clears,
        collect_warnings=[],
    )
    assert cleared.claims == []

    answer = "Approval is required for external APIs."
    calls = {"n": 0}

    async def successful(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": answer,
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        calls["n"] += 1
        return {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "complete",
        }

    collected: list[ValidationWarning] = []
    ok = await extract_and_validate_witness_claims(
        WitnessAnswer(answer_text=answer, citations=[]),
        call_llm=successful,
        collect_warnings=collected,
    )
    assert ok.ok is True
    assert len(ok.claims) == 1


@pytest.mark.asyncio
async def test_faithfulness_input_is_document_free():
    captured: dict[str, str] = {}

    async def call_llm(prompt_name, user_content, schema):
        captured["prompt"] = prompt_name
        captured["content"] = user_content
        return {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "faithful",
        }

    claim = _claim(
        "c1",
        "Ed King was replaced by Steve Gaines in 1976.",
        "Ed King (who was replaced by Steve Gaines in 1976)",
    )
    status, _payload, calls = await run_faithfulness_assessment(
        witness_text=LYNYRD_ANSWER,
        claims=[claim],
        call_llm=call_llm,
    )
    assert status == "complete"
    assert calls == 1
    assert captured["prompt"] == "claim_extraction_faithfulness"
    assert "witness_answer" in captured["content"]
    assert "extracted_claims" in captured["content"]
    assert "BEGIN_UNTRUSTED_DATA:authorized_evidence" not in captured["content"]
    assert "evidence_block" not in captured["content"]
    assert "retrieved" not in captured["content"].lower()


@pytest.mark.asyncio
async def test_faithfully_extracted_false_assertion_remains_eligible():
    witness = WitnessAnswer(answer_text=LYNYRD_ANSWER, citations=[])

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Gary Rossington is one of the guitarists for Lynyrd Skynyrd.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "1. Gary Rossington",
                    },
                    {
                        "claim_text": "Allen Collins is one of the guitarists for Lynyrd Skynyrd.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "2. Allen Collins",
                    },
                    {
                        "claim_text": "Ed King was replaced by Steve Gaines in 1976.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": (
                            "Ed King (who was replaced by Steve Gaines in 1976)"
                        ),
                    },
                    {
                        "claim_text": "Steve Gaines is one of the guitarists for Lynyrd Skynyrd.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "4. Steve Gaines",
                    },
                ]
            }
        return {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "Claims restate the Witness answer.",
        }

    result = await extract_and_validate_witness_claims(witness, call_llm=call_llm)
    assert result.ok is True
    texts = [claim.claim_text for claim in result.claims]
    assert "Ed King was replaced by Steve Gaines in 1976." in texts
    assert len(result.claims) == 4


@pytest.mark.asyncio
async def test_altered_negation_fails_closed_on_unfaithful_assessment():
    answer = "Ed King was replaced by Steve Gaines in 1976."
    witness = WitnessAnswer(answer_text=answer, citations=[])
    seen_assessment = {"called": False}

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Ed King was not replaced by Steve Gaines in 1976.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        seen_assessment["called"] = True
        match = re.search(r"'claim_id': '([^']+)'", user_content)
        claim_id = match.group(1) if match else "missing"
        return {
            "status": "unfaithful",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [claim_id],
            "distorted_claim_ids": [claim_id],
            "rationale": "SECRET_MODEL_RATIONALE altered negation",
        }

    warnings: list[ValidationWarning] = []
    result = await extract_and_validate_witness_claims(
        witness,
        call_llm=call_llm,
        collect_warnings=warnings,
        max_correction_passes=0,
    )
    assert seen_assessment["called"] is True
    assert result.ok is False
    assert result.claims == []
    unfaithful = [w for w in warnings if w.code == WARNING_CLAIM_EXTRACTION_UNFAITHFUL]
    assert unfaithful
    assert "SECRET_MODEL_RATIONALE" not in unfaithful[0].message
    assert "altered" in unfaithful[0].message


def test_changed_role_token_is_rejected_by_expansion_filter():
    answer = "Ed King was replaced by Steve Gaines in 1976."
    claim_text = "Steve Gaines replaced Ed King as the drummer in 1976."
    assert claim_introduces_expansion(claim_text, answer) is True
    warnings: list[ValidationWarning] = []
    kept = apply_deterministic_claim_filters(
        [_claim("c-expand", claim_text, answer)],
        answer,
        warnings=warnings,
    )
    assert kept == []
    assert any(w.code == WARNING_CLAIM_EXTRACTION_EXPANSION for w in warnings)


@pytest.mark.asyncio
async def test_changed_meaning_fails_closed_on_unfaithful_assessment():
    answer = "Ed King was replaced by Steve Gaines in 1976."
    changed = "Steve Gaines was replaced by Ed King in 1976."
    witness = WitnessAnswer(answer_text=answer, citations=[])
    candidate = _claim("c-role", changed, answer)
    assert originating_span_in_answer(answer, answer) is True
    assert claim_introduces_expansion(changed, answer) is False
    assert [
        claim.claim_id
        for claim in apply_deterministic_claim_filters([candidate], answer)
    ] == ["c-role"]

    seen_assessment = {"called": False, "claim_text": None}

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": changed,
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": answer,
                    }
                ]
            }
        seen_assessment["called"] = True
        seen_assessment["claim_text"] = changed if changed in user_content else None
        match = re.search(r"'claim_id': '([^']+)'", user_content)
        claim_id = match.group(1) if match else "missing"
        return {
            "status": "unfaithful",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [claim_id],
            "distorted_claim_ids": [claim_id],
            "rationale": "roles reversed",
        }

    warnings: list[ValidationWarning] = []
    result = await extract_and_validate_witness_claims(
        witness,
        call_llm=call_llm,
        collect_warnings=warnings,
        max_correction_passes=0,
    )
    assert seen_assessment["called"] is True
    assert seen_assessment["claim_text"] == changed
    assert result.ok is False
    assert result.claims == []
    assert any(w.code == WARNING_CLAIM_EXTRACTION_UNFAITHFUL for w in warnings)
    assert not any(w.code == WARNING_CLAIM_EXTRACTION_EXPANSION for w in warnings)


@pytest.mark.asyncio
async def test_missing_material_list_items_remain_incomplete():
    witness = WitnessAnswer(answer_text=LYNYRD_ANSWER, citations=[])

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Gary Rossington is one of the guitarists for Lynyrd Skynyrd.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "1. Gary Rossington",
                    }
                ]
            }
        return {
            "status": "incomplete",
            "omitted_assertions": [
                "Allen Collins is one of the guitarists.",
                "Ed King was replaced by Steve Gaines in 1976.",
                "Steve Gaines is one of the guitarists.",
            ],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "SECRET_OMISSION_RATIONALE",
        }

    warnings: list[ValidationWarning] = []
    result = await extract_and_validate_witness_claims(
        witness,
        call_llm=call_llm,
        collect_warnings=warnings,
        max_correction_passes=0,
    )
    assert result.ok is False
    assert result.claims == []
    incomplete = [w for w in warnings if w.code == WARNING_CLAIM_EXTRACTION_INCOMPLETE]
    assert incomplete
    assert "SECRET_OMISSION_RATIONALE" not in incomplete[0].message
    assert "omitted_assertion_count=3" in incomplete[0].message
    status, problems = validate_faithfulness_payload(
        {
            "status": "incomplete",
            "omitted_assertions": ["Allen Collins is one of the guitarists."],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
        },
        known_claim_ids={"c1"},
    )
    assert status == "incomplete"
    assert problems == []


@pytest.mark.asyncio
async def test_inconsistent_complete_assessment_with_known_defects_fails_closed():
    witness = WitnessAnswer(answer_text=LYNYRD_ANSWER, citations=[])

    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Gary Rossington is one of the guitarists for Lynyrd Skynyrd.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "1. Gary Rossington",
                    }
                ]
            }
        match = re.search(r"'claim_id': '([^']+)'", user_content)
        claim_id = match.group(1) if match else "missing"
        return {
            "status": "complete",
            "omitted_assertions": ["Allen Collins is one of the guitarists."],
            "unfaithful_claim_ids": [claim_id],
            "distorted_claim_ids": [claim_id],
            "rationale": "contradictory complete",
        }

    result = await extract_and_validate_witness_claims(
        witness, call_llm=call_llm, max_correction_passes=0
    )
    assert result.ok is False
    assert result.claims == []
    assert any(w.code == WARNING_CLAIM_EXTRACTION_UNFAITHFUL for w in result.warnings)


@pytest.mark.asyncio
async def test_successful_bounded_correction_publishes_corrected_claims():
    witness = WitnessAnswer(answer_text=LYNYRD_ANSWER, citations=[])
    calls: list[str] = []

    async def call_llm(prompt_name, user_content, schema):
        calls.append(prompt_name)
        if prompt_name == "claim_extraction":
            if calls.count("claim_extraction") == 1:
                return {
                    "claims": [
                        {
                            "claim_text": (
                                "Gary Rossington is one of the guitarists "
                                "for Lynyrd Skynyrd."
                            ),
                            "claim_type": "factual",
                            "cited_sources": [],
                            "extracted_from_sentence": "1. Gary Rossington",
                        }
                    ]
                }
            return {
                "claims": [
                    {
                        "claim_text": (
                            "Gary Rossington is one of the guitarists "
                            "for Lynyrd Skynyrd."
                        ),
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "1. Gary Rossington",
                    },
                    {
                        "claim_text": (
                            "Allen Collins is one of the guitarists "
                            "for Lynyrd Skynyrd."
                        ),
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "Allen Collins",
                    },
                    {
                        "claim_text": "Ed King was replaced by Steve Gaines in 1976.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "Ed King",
                    },
                    {
                        "claim_text": (
                            "Steve Gaines is one of the guitarists "
                            "for Lynyrd Skynyrd."
                        ),
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": "Steve Gaines",
                    },
                ]
            }
        if calls.count("claim_extraction_faithfulness") == 1:
            return {
                "status": "incomplete",
                "omitted_assertions": ["Allen Collins is one of the guitarists."],
                "unfaithful_claim_ids": [],
                "distorted_claim_ids": [],
                "rationale": "missing list items",
            }
        return {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "complete",
        }

    result = await extract_and_validate_witness_claims(witness, call_llm=call_llm)
    assert calls.count("claim_extraction") == 2
    assert result.correction_attempts == 1
    assert result.ok is True
    assert len(result.claims) == 4
    assert any(claim.extracted_from_sentence == "Ed King" for claim in result.claims)
    assert any(w.code == WARNING_CLAIM_EXTRACTION_CORRECTED for w in result.warnings)


@pytest.mark.asyncio
async def test_revision_extraction_uses_same_origin_rules():
    async def call_llm(prompt_name, user_content, schema):
        return {
            "claims": [
                {
                    "claim_text": "Ed King is one of the guitarists for Lynyrd Skynyrd.",
                    "claim_type": "factual",
                    "cited_sources": [],
                    "extracted_from_sentence": "Ed King",
                },
                {
                    "claim_text": "Steve Gaines replaced Ed King in 1976.",
                    "claim_type": "factual",
                    "cited_sources": [],
                    "extracted_from_sentence": "Steve Gaines replaced Ed King in 1976",
                },
            ]
        }

    claims = (await extract_claims_from_revised_answer(
        LYNYRD_ANSWER,
        call_llm=call_llm,
    )).claims
    assert claims == []

    async def valid_short_name(prompt_name, user_content, schema):
        return {
            "claims": [
                {
                    "claim_text": "Ed King is one of the guitarists for Lynyrd Skynyrd.",
                    "claim_type": "factual",
                    "cited_sources": [],
                    "extracted_from_sentence": "Ed King",
                }
            ]
        }

    kept = (await extract_claims_from_revised_answer(
        LYNYRD_ANSWER,
        call_llm=valid_short_name,
    )).claims
    assert [claim.extracted_from_sentence for claim in kept] == ["Ed King"]


def _source() -> RetrievedSource:
    return RetrievedSource(
        chunk_id="c1",
        document_id="d1",
        filename="policy.md",
        text="Documentary note about the question.",
        similarity_score=0.9,
    )


async def _run_with_real_extraction(monkeypatch, witness_text: str, call_llm):
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    from hallucination_tribunal.core.config import get_settings
    from hallucination_tribunal.tribunal import orchestrator as orch
    from hallucination_tribunal.tribunal.agents import extract_claims

    get_settings.cache_clear()

    async def extraction_with_script(witness, sources=None, **kwargs):
        claims = await extract_claims(
            witness, sources, call_llm=call_llm, **kwargs
        )
        orch.extract_claims.last_telemetry = extract_claims.last_telemetry
        return claims

    with (
        patch(
            "hallucination_tribunal.tribunal.orchestrator.RetrievalService"
        ) as mock_retrieval_cls,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_witness_answer",
            new_callable=AsyncMock,
        ) as mock_witness,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.extract_claims",
            side_effect=extraction_with_script,
        ),
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_objections",
            new_callable=AsyncMock,
        ) as mock_objections,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_verdicts",
            new_callable=AsyncMock,
        ) as mock_verdicts,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            new_callable=AsyncMock,
        ) as mock_revise,
    ):
        mock_retrieval = MagicMock()
        mock_retrieval.retrieve = AsyncMock(return_value=[_source()])
        mock_retrieval_cls.return_value = mock_retrieval
        mock_witness.return_value = WitnessAnswer(
            answer_text=witness_text, citations=[]
        )
        mock_objections.return_value = []
        mock_verdicts.return_value = []
        mock_revise.return_value = INSUFFICIENT_EVIDENCE_ANSWER

        async def revise_with_notice(*args, **kwargs):
            warnings = kwargs.get("collect_warnings")
            if warnings is None and len(args) > 5:
                warnings = None
            collect = kwargs.get("collect_warnings")
            if collect is not None:
                collect.append(
                    ValidationWarning(
                        code="REVISION_CONSERVATIVE_FALLBACK",
                        message="No claim-linked authorized evidence available",
                    )
                )
                collect.append(
                    ValidationWarning(
                        code="REVISION_VALIDATION_FALLBACK",
                        message="Validation fallback",
                    )
                )
            return INSUFFICIENT_EVIDENCE_ANSWER

        mock_revise.side_effect = revise_with_notice
        result = await TribunalOrchestrator().run("Who are the guitarists?")
        return result, mock_revise


@pytest.mark.asyncio
async def test_failed_correction_uses_processing_failure_ruling(monkeypatch):
    async def call_llm(prompt_name, user_content, schema):
        if prompt_name == "claim_extraction":
            return {
                "claims": [
                    {
                        "claim_text": "Steve Gaines replaced Ed King in 1976.",
                        "claim_type": "factual",
                        "cited_sources": [],
                        "extracted_from_sentence": (
                            "Steve Gaines replaced Ed King in 1976"
                        ),
                    }
                ]
            }
        return {
            "status": "complete",
            "omitted_assertions": [],
            "unfaithful_claim_ids": [],
            "distorted_claim_ids": [],
            "rationale": "unused",
        }

    result, mock_revise = await _run_with_real_extraction(
        monkeypatch, LYNYRD_ANSWER, call_llm
    )
    assert result.claims == []
    assert result.final_answer == CLAIM_EXTRACTION_FAILURE_ANSWER
    assert result.final_answer != INSUFFICIENT_EVIDENCE_ANSWER
    assert result.overall_verdict == Verdict.NOT_ENOUGH_EVIDENCE
    assert result.reliability_score == "Not Applicable"
    assert any(
        warning.message == CLAIM_EXTRACTION_FAILURE_NOTICE
        for warning in result.validation_warnings
    )
    assert LYNYRD_ANSWER not in result.final_answer
    mock_revise.assert_called()


@pytest.mark.asyncio
async def test_genuine_abstention_keeps_insufficient_evidence_ruling(monkeypatch):
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    from hallucination_tribunal.core.config import get_settings

    get_settings.cache_clear()
    with (
        patch(
            "hallucination_tribunal.tribunal.orchestrator.RetrievalService"
        ) as mock_retrieval_cls,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_witness_answer",
            new_callable=AsyncMock,
        ) as mock_witness,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            new_callable=AsyncMock,
        ) as mock_revise,
    ):
        mock_retrieval = MagicMock()
        mock_retrieval.retrieve = AsyncMock(return_value=[_source()])
        mock_retrieval_cls.return_value = mock_retrieval
        mock_witness.return_value = WitnessAnswer(
            answer_text="The provided documents do not contain enough evidence.",
            citations=[],
        )
        mock_revise.return_value = INSUFFICIENT_EVIDENCE_ANSWER
        result = await TribunalOrchestrator().run("Who are the guitarists?")
    assert result.claims == []
    assert result.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert result.final_answer != CLAIM_EXTRACTION_FAILURE_ANSWER
    assert not any(
        warning.message == CLAIM_EXTRACTION_FAILURE_NOTICE
        for warning in result.validation_warnings
    )


@pytest.mark.asyncio
async def test_empty_docket_without_extraction_failure_is_not_processing_failure(
    monkeypatch,
):
    monkeypatch.setenv("TRIBUNAL_INDEPENDENT_RETRIEVAL", "false")
    from hallucination_tribunal.core.config import get_settings
    from hallucination_tribunal.tribunal import orchestrator as orch

    get_settings.cache_clear()

    async def successful_empty(*_args, **_kwargs):
        orch.extract_claims.last_telemetry = {
            "logical_llm_calls": 1,
            "provider_retries": 0,
            "provider_attempts": 1,
            "correction_attempts": 0,
            "ok": True,
        }
        return []

    with (
        patch(
            "hallucination_tribunal.tribunal.orchestrator.RetrievalService"
        ) as mock_retrieval_cls,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_witness_answer",
            new_callable=AsyncMock,
        ) as mock_witness,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.extract_claims",
            side_effect=successful_empty,
        ),
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_objections",
            new_callable=AsyncMock,
        ) as mock_objections,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.generate_verdicts",
            new_callable=AsyncMock,
        ) as mock_verdicts,
        patch(
            "hallucination_tribunal.tribunal.orchestrator.revise_final_answer",
            new_callable=AsyncMock,
        ) as mock_revise,
    ):
        mock_retrieval = MagicMock()
        mock_retrieval.retrieve = AsyncMock(return_value=[_source()])
        mock_retrieval_cls.return_value = mock_retrieval
        mock_witness.return_value = WitnessAnswer(
            answer_text="Approval is required for external APIs.",
            citations=[],
        )
        mock_objections.return_value = []
        mock_verdicts.return_value = []
        mock_revise.return_value = INSUFFICIENT_EVIDENCE_ANSWER
        result = await TribunalOrchestrator().run("Is approval required?")
    assert result.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
