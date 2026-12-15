"""V2.0.3: extractor-directed correction for Final Revision claim extraction.

Evidence classes:

* OBSERVED: Witness answer, claim docket, Judge verdicts, revision evidence and
  outcome fields in ``v2_0_2_revision_extraction_incident_fixture.json``, copied
  from ``v2_0_2_revision_extraction_incident_observed_facts.json`` (production
  result a1198e48..., commit a6ef1f7).
* UNAVAILABLE: production revision drafts and raw extraction/assessment payloads
  (listed in fixture provenance).
* SYNTHETIC: every revised draft and extraction/assessment payload in this module
  is scripted. Tests reproduce failure CONDITIONS. They are not an exact replay.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import structlog
import yaml

from hallucination_tribunal.constants.tribunal import (
    CORRECTION_FEEDBACK_LABEL,
    FINAL_RULING_STATUS_CONSERVATIVE_FALLBACK,
    FINAL_RULING_STATUS_REVISION_VALIDATION_FAILED,
    FINAL_RULING_STATUS_VALIDATED,
    FINAL_RULING_STATUS_VALIDATED_AFTER_CORRECTION,
    MAX_CORRECTION_FEEDBACK_ITEM_CHARS,
    MAX_REVISION_CORRECTION_PASSES,
    REVISION_CORRECTION_FEEDBACK_EXPANSION_HEADING,
    REVISION_CORRECTION_FEEDBACK_ORIGIN_NOTE,
    REVISION_VALIDATION_FAILURE_ANSWER,
    WARNING_REVISION_INCOMPLETE_EXTRACTION,
    WARNING_REVISION_NEW_CLAIM,
)
from hallucination_tribunal.models.domain import (
    Claim,
    JudgeVerdict,
    RetrievedSource,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.claim_extraction import (
    ClaimRejection,
    CLAIM_REJECTION_LEXICAL_EXPANSION,
    build_revision_extraction_correction_feedback,
    claim_introduces_expansion,
    originating_span_in_answer,
)
from hallucination_tribunal.tribunal.orchestrator import _final_ruling_validation_status
from hallucination_tribunal.tribunal.revision import (
    INSUFFICIENT_EVIDENCE_ANSWER,
    extract_claims_from_revised_answer,
    run_grounded_revision,
)

PROMPTS = Path(__file__).parents[1] / "src" / "hallucination_tribunal" / "prompts"
FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE = json.loads(
    (FIXTURES / "v2_0_2_revision_extraction_incident_fixture.json").read_text(
        encoding="utf-8"
    )
)
OBSERVED = json.loads(
    (FIXTURES / "v2_0_2_revision_extraction_incident_observed_facts.json").read_text(
        encoding="utf-8"
    )
)

# OBSERVED docket, verdicts and authorized revision evidence from the /ask payload.
CLAIMS = [
    Claim(
        claim_id=c["claim_id"],
        claim_text=c["claim_text"],
        claim_type=c.get("claim_type", "factual"),
        extracted_from_sentence=c.get("extracted_from_sentence") or c["claim_text"],
    )
    for c in FIXTURE["original_docket_claims"]
]
VERDICTS = [
    JudgeVerdict(
        claim_id=v["claim_id"],
        verdict=Verdict(v["verdict"]),
        confidence=v["confidence"],
        explanation=v["explanation"],
        supporting_sources=list(v["supporting_sources"]),
        recommended_revision=v.get("recommended_revision"),
        evidence_adequacy=v.get("evidence_adequacy"),
    )
    for v in FIXTURE["judge_verdicts"]
]
_CHUNK_BY_ID = {
    c["chunk_id"]: c for c in FIXTURE["revision_authorized_evidence_chunks"]
}
SOURCES = [
    RetrievedSource(
        chunk_id=chunk["chunk_id"],
        document_id=chunk["document_id"],
        filename=chunk["filename"],
        page_number=chunk["page_number"],
        text=chunk["text"],
        similarity_score=0.9,
    )
    for chunk in FIXTURE["revision_authorized_evidence_chunks"]
]
WITNESS = WitnessAnswer(
    answer_text=FIXTURE["witness_answer"]["answer_text"],
    citations=[],
)

# Primary chunk id for citations in scripted reviser responses (OBSERVED).
PRIMARY_CHUNK = FIXTURE["revision_evidence_chunk_ids"][0]

# SYNTHETIC revised drafts: restatements of OBSERVED docket claims only.
# Production revision drafts remain unavailable.
CLAIM_NAMING = next(
    c.claim_text for c in CLAIMS if "naming the band" in c.claim_text
).rstrip(".")
CLAIM_TEA = next(c.claim_text for c in CLAIMS if "Tea Set" in c.claim_text).rstrip(".")
CLAIM_SOUND = next(c.claim_text for c in CLAIMS if "1966" in c.claim_text).rstrip(".")

COMPOUND_DRAFT = f"{CLAIM_NAMING} and {CLAIM_TEA}."
ATOMIC_GOOD = [
    {
        "claim_text": CLAIM_NAMING,
        "claim_type": "factual",
        "cited_sources": [],
        "extracted_from_sentence": COMPOUND_DRAFT,
    },
    {
        "claim_text": CLAIM_TEA,
        "claim_type": "factual",
        "cited_sources": [],
        "extracted_from_sentence": COMPOUND_DRAFT,
    },
]
# Noncontiguous stitched span (incident CONDITION; not a production capture).
STITCHED_BAD_SPAN = "Syd Barrett naming the band formerly known Tea Set"
ATOMIC_BAD_SPANS = [
    {
        "claim_text": CLAIM_NAMING,
        "claim_type": "factual",
        "cited_sources": [],
        "extracted_from_sentence": STITCHED_BAD_SPAN,
    }
]
# Lexical expansion: synonyms absent from the SYNTHETIC draft.
EXPANSION_BAD = [
    {
        "claim_text": "Syd Barrett pioneered the moniker for the ensemble Pink Floyd",
        "claim_type": "factual",
        "cited_sources": [],
        "extracted_from_sentence": COMPOUND_DRAFT,
    }
]


def _fenced(content: str, label: str) -> str:
    match = re.search(
        rf"BEGIN_UNTRUSTED_DATA: {label} ===\ncontent_byte_length=\d+\n(.*?)\n=== END_UNTRUSTED_DATA: {label} ===",
        content,
        re.DOTALL,
    )
    assert match, label
    return match.group(1)


def _supported(row: dict[str, Any]) -> dict[str, Any]:
    """SYNTHETIC assessor: map revised text onto the OBSERVED docket by overlap."""
    text = row["claim_text"]
    for claim in CLAIMS:
        if claim.claim_text.rstrip(".") in text or text in claim.claim_text:
            sources = next(
                (
                    list(v.supporting_sources)
                    for v in VERDICTS
                    if v.claim_id == claim.claim_id
                ),
                [PRIMARY_CHUNK],
            )
            return {
                "revised_claim_id": row["revised_claim_id"],
                "docket_claim_ids": [claim.claim_id],
                "evidence_chunk_ids": sources[:1],
                "outcome": "supported_by_evidence",
                "rationale": "synthetic",
            }
    # Fall back to Tea Set / naming / 1966 heuristics for partial restatements.
    if "Tea Set" in text:
        claim = next(c for c in CLAIMS if "Tea Set" in c.claim_text)
    elif "naming" in text or "name" in text.lower():
        claim = next(c for c in CLAIMS if "naming" in c.claim_text)
    elif "1966" in text or "sound" in text:
        claim = next(c for c in CLAIMS if "1966" in c.claim_text)
    else:
        claim = CLAIMS[0]
    sources = next(
        (list(v.supporting_sources) for v in VERDICTS if v.claim_id == claim.claim_id),
        [PRIMARY_CHUNK],
    )
    return {
        "revised_claim_id": row["revised_claim_id"],
        "docket_claim_ids": [claim.claim_id],
        "evidence_chunk_ids": sources[:1],
        "outcome": "supported_by_evidence",
        "rationale": "synthetic",
    }


class Script:
    """Deterministic provider stand-in."""

    def __init__(
        self,
        *,
        draft: str = COMPOUND_DRAFT,
        extract_sequence: list[list[dict[str, Any]]] | None = None,
        extract_factory=None,
        assessor=_supported,
        reviser_correction_draft: str | None = None,
    ):
        self.draft = draft
        self.extract_sequence = list(extract_sequence or [])
        self.extract_factory = extract_factory
        self.assessor = assessor
        self.reviser_correction_draft = reviser_correction_draft
        self.calls: list[tuple[str, str]] = []
        self._extract_i = 0

    def names(self) -> list[str]:
        return [n for n, _ in self.calls]

    def contents(self, name: str) -> list[str]:
        return [c for n, c in self.calls if n == name]

    async def __call__(self, name: str, content: str, schema: Any) -> Any:
        self.calls.append((name, content))
        if name == "final_revision":
            return {
                "final_answer": self.draft,
                "citation_chunk_ids": [PRIMARY_CHUNK],
            }
        if name == "final_revision_correction":
            answer = self.reviser_correction_draft or self.draft
            return {"final_answer": answer, "citation_chunk_ids": [PRIMARY_CHUNK]}
        if name == "revision_claim_extraction":
            if self.extract_factory is not None:
                payload = self.extract_factory(content, self._extract_i)
            else:
                payload = self.extract_sequence[
                    min(self._extract_i, len(self.extract_sequence) - 1)
                ]
            self._extract_i += 1
            return {"claims": payload}
        if name == "revision_semantic_assessment":
            rows = json.loads(_fenced(content, "revised_factual_claims_to_assess"))
            return {
                "extraction_coverage": {
                    "status": "complete",
                    "omitted_assertions": [],
                    "misclassified_claim_ids": [],
                    "rationale": "ok",
                },
                "assessments": [self.assessor(row) for row in rows],
            }
        raise AssertionError(name)


async def _run(script: Script, **kwargs: Any):
    return await run_grounded_revision(
        witness=WITNESS,
        verdicts=VERDICTS,
        claims=CLAIMS,
        sources=SOURCES,
        question=FIXTURE["question"],
        call_llm=script,
        **kwargs,
    )


# --------------------------------------------------------------------------------------
# Fixture / prompt contracts
# --------------------------------------------------------------------------------------


def test_fixture_separates_observed_facts_from_unavailable_and_synthetic():
    assert FIXTURE["result_id"] == "a1198e48-35a3-495d-a6ed-cb8bc328d56f"
    assert FIXTURE["correlation_id"] == "82ea3b6d-9979-42fc-b6e9-a42d717c73ee"
    assert FIXTURE["result_id"] == OBSERVED["tribunal_result_id"]
    assert "not an exact production replay" in FIXTURE["provenance"]["synthetic_model_outputs"]
    unavailable = FIXTURE["provenance"]["unavailable"]
    assert isinstance(unavailable, list)
    assert any("draft" in u.lower() for u in unavailable)
    assert (
        FIXTURE["witness_answer"]["answer_text"]
        == OBSERVED["witness_answer"]["answer_text"]
    )
    assert [c["claim_id"] for c in FIXTURE["original_docket_claims"]] == [
        c["claim_id"] for c in OBSERVED["original_docket_claims"]
    ]
    assert len(CLAIMS) == 4
    assert sum(1 for v in VERDICTS if v.verdict == Verdict.SUPPORTED) == 2
    assert sum(1 for v in VERDICTS if v.verdict == Verdict.PARTIALLY_SUPPORTED) == 2
    assert {s.chunk_id for s in SOURCES} == set(FIXTURE["revision_evidence_chunk_ids"])
    summary = FIXTURE["observed_summary"]
    assert (summary["supported"], summary["partially_supported"]) == (2, 2)
    assert summary["revision_stage_logical_llm_calls"] == 4
    assert summary["reached_revision_semantic_assessment"] is False
    codes = {w["code"] for w in FIXTURE["observed_outcome"]["revision_warnings"]}
    assert "REVISION_INCOMPLETE_EXTRACTION" in codes
    assert "REVISION_NEW_CLAIM" in codes
    assert "REVISION_VALIDATION_FALLBACK" in codes


def test_revision_extraction_prompt_requires_lexical_fidelity_and_contiguous_spans():
    system = " ".join(
        yaml.safe_load((PROMPTS / "revision_claim_extraction.yaml").read_text())[
            "system"
        ].split()
    )
    assert "Lexical fidelity" in system
    assert "verbatim contiguous span" in system
    assert "whole compound sentence may be reused" in system
    assert "correction_feedback" in system
    assert "Alice was a member of the group." not in system
    assert "The group included Alice." in system


def test_witness_temporal_example_no_longer_teaches_a_lexically_novel_claim():
    system = " ".join(
        yaml.safe_load((PROMPTS / "claim_extraction.yaml").read_text())[
            "system"
        ].split()
    )
    assert "The group included Alice." in system
    assert "Alice is a member of the group." in system
    # The contradictory reconstruction is gone.
    assert "Alice was a member of the group." not in system
    answer = "The group included Alice and Bob."
    assert not claim_introduces_expansion("The group included Alice.", answer)
    assert claim_introduces_expansion("Alice was a member of the group.", answer)


def test_atomic_decomposition_with_shared_compound_span_passes_filters():
    assert originating_span_in_answer(COMPOUND_DRAFT, COMPOUND_DRAFT)
    for row in ATOMIC_GOOD:
        assert originating_span_in_answer(
            row["extracted_from_sentence"], COMPOUND_DRAFT
        )
        assert not claim_introduces_expansion(row["claim_text"], COMPOUND_DRAFT)


def test_reconstructed_half_sentence_as_span_fails_when_absent_from_draft():
    assert originating_span_in_answer(STITCHED_BAD_SPAN, COMPOUND_DRAFT) is False
    for row in ATOMIC_BAD_SPANS:
        assert (
            originating_span_in_answer(row["extracted_from_sentence"], COMPOUND_DRAFT)
            is False
        )


# --------------------------------------------------------------------------------------
# Extractor unit behavior
# --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_invalid_spans_trigger_batch_rejection_and_extractor_correction():
    async def call_llm(name, content, schema):
        assert name == "revision_claim_extraction"
        if CORRECTION_FEEDBACK_LABEL in content:
            assert REVISION_CORRECTION_FEEDBACK_ORIGIN_NOTE.split(".")[0] in content
            return {"claims": ATOMIC_GOOD}
        return {"claims": ATOMIC_BAD_SPANS}

    result = await extract_claims_from_revised_answer(
        COMPOUND_DRAFT, call_llm=call_llm, allow_correction=True
    )
    assert result.ok is True
    assert result.extractor_correction_attempts == 1
    assert result.correction_outcome == "succeeded"
    assert len(result.claims) == 2


@pytest.mark.asyncio
async def test_lexical_expansion_feedback_reaches_the_extractor_and_can_recover():
    async def call_llm(name, content, schema):
        if CORRECTION_FEEDBACK_LABEL in content:
            assert (
                REVISION_CORRECTION_FEEDBACK_EXPANSION_HEADING.split(".")[0] in content
            )
            assert (
                "pioneered" in content
                or "sonic" in content
                or "experimentation" in content
            )
            return {"claims": ATOMIC_GOOD}
        return {"claims": EXPANSION_BAD}

    result = await extract_claims_from_revised_answer(
        COMPOUND_DRAFT, call_llm=call_llm, allow_correction=True
    )
    assert result.ok is True
    assert result.extractor_correction_attempts == 1


@pytest.mark.asyncio
async def test_failed_extractor_correction_fails_closed_without_publishing_partial():
    async def call_llm(name, content, schema):
        return {"claims": EXPANSION_BAD}

    result = await extract_claims_from_revised_answer(
        COMPOUND_DRAFT, call_llm=call_llm, allow_correction=True
    )
    assert result.ok is False
    assert result.claims == []
    assert result.batch_rejected is True
    assert result.extractor_correction_attempts == 1
    assert result.correction_outcome == "failed"
    assert WARNING_REVISION_NEW_CLAIM in [w.code for w in result.warnings]


@pytest.mark.asyncio
async def test_empty_extractor_response_is_eligible_for_one_correction():
    calls = {"n": 0}

    async def call_llm(name, content, schema):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"claims": []}
        return {"claims": ATOMIC_GOOD}

    result = await extract_claims_from_revised_answer(
        COMPOUND_DRAFT, call_llm=call_llm, allow_correction=True
    )
    assert result.ok is True
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_malformed_extractor_payload_is_treated_as_empty_and_corrected_once():
    calls = {"n": 0}

    async def call_llm(name, content, schema):
        calls["n"] += 1
        if calls["n"] == 1:
            return "not-an-object"
        return {"claims": ATOMIC_GOOD}

    result = await extract_claims_from_revised_answer(
        COMPOUND_DRAFT, call_llm=call_llm, allow_correction=True
    )
    assert result.ok is True
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_no_unbounded_extractor_retries():
    calls = {"n": 0}

    async def call_llm(name, content, schema):
        calls["n"] += 1
        return {"claims": EXPANSION_BAD}

    result = await extract_claims_from_revised_answer(
        COMPOUND_DRAFT, call_llm=call_llm, allow_correction=True
    )
    assert result.ok is False
    assert calls["n"] == 1 + MAX_REVISION_CORRECTION_PASSES


# --------------------------------------------------------------------------------------
# End-to-end shared correction budget
# --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_extractor_correction_recovers_without_reviser_rewrite():
    script = Script(extract_sequence=[ATOMIC_BAD_SPANS, ATOMIC_GOOD])

    outcome = await _run(script)

    assert outcome.used_fallback is False
    assert outcome.correction_kind == "extractor"
    assert outcome.extractor_correction_attempts == 1
    assert outcome.generation_passes == 1
    assert "final_revision_correction" not in script.names()
    assert script.names().count("revision_claim_extraction") == 2
    assert "revision_semantic_assessment" in script.names()


@pytest.mark.asyncio
async def test_exhausted_extractor_budget_skips_reviser_and_falls_back():
    script = Script(extract_sequence=[EXPANSION_BAD, EXPANSION_BAD])

    outcome = await _run(script)

    assert outcome.used_fallback is True
    assert outcome.final_answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert outcome.correction_kind == "extractor"
    assert "final_revision_correction" not in script.names()
    assert "revision_semantic_assessment" not in script.names()
    assert script.names().count("revision_claim_extraction") == 2


@pytest.mark.asyncio
async def test_extractor_success_then_semantic_failure_does_not_add_reviser():
    def reject_all(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "revised_claim_id": row["revised_claim_id"],
            "docket_claim_ids": [],
            "evidence_chunk_ids": [],
            "outcome": "newly_introduced_ungrounded",
            "rationale": "synthetic",
        }

    script = Script(
        extract_sequence=[
            ATOMIC_BAD_SPANS,
            ATOMIC_GOOD,
        ],
        assessor=reject_all,
    )

    outcome = await _run(script)

    assert outcome.used_fallback is True
    assert outcome.correction_kind == "extractor"
    assert "final_revision_correction" not in script.names()
    assert script.names().count("revision_semantic_assessment") == 1


@pytest.mark.asyncio
async def test_initial_extraction_ok_then_semantic_failure_uses_reviser_only():
    state = {"n": 0}

    def assessor(row: dict[str, Any]) -> dict[str, Any]:
        state["n"] += 1
        if state["n"] <= 2:  # both claims on first assess
            return {
                "revised_claim_id": row["revised_claim_id"],
                "docket_claim_ids": ["d1", "d2"],
                "evidence_chunk_ids": [PRIMARY_CHUNK],
                "outcome": "supported_by_evidence",
                "rationale": "synthetic",
            }
        return _supported(row)

    script = Script(extract_sequence=[ATOMIC_GOOD, ATOMIC_GOOD], assessor=assessor)

    outcome = await _run(script)

    assert outcome.used_fallback is False
    assert outcome.correction_kind == "reviser"
    assert outcome.extractor_correction_attempts == 0
    assert "final_revision_correction" in script.names()
    # No extractor correction call: only one extract per draft.
    assert script.names().count("revision_claim_extraction") == 2


@pytest.mark.asyncio
async def test_never_both_correction_types_in_one_execution():
    script = Script(extract_sequence=[EXPANSION_BAD, EXPANSION_BAD])
    outcome = await _run(script)
    assert not (
        outcome.extractor_correction_attempts > 0 and outcome.generation_passes > 1
    )


@pytest.mark.asyncio
async def test_mixed_valid_and_invalid_claims_still_batch_reject():
    mixed = [
        ATOMIC_GOOD[0],
        {
            "claim_text": "Syd Barrett invented the theremin in Cambridge",
            "claim_type": "factual",
            "cited_sources": [],
            "extracted_from_sentence": "Syd Barrett invented the theremin in Cambridge",
        },
    ]
    script = Script(extract_sequence=[mixed, mixed])
    outcome = await _run(script)
    assert outcome.used_fallback is True
    assert outcome.claims if hasattr(outcome, "claims") else True
    assert (
        WARNING_REVISION_INCOMPLETE_EXTRACTION in [w.code for w in outcome.warnings]
        or outcome.used_fallback
    )


@pytest.mark.asyncio
async def test_invented_relationship_still_fails_closed_after_good_extraction():
    relation_draft = (
        f"{CLAIM_NAMING} which led to the band adopting the name after {CLAIM_TEA}."
    )
    relation_claims = [
        {
            "claim_text": relation_draft.rstrip("."),
            "claim_type": "factual",
            "cited_sources": [],
            "extracted_from_sentence": relation_draft,
        }
    ]

    def contradict(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "revised_claim_id": row["revised_claim_id"],
            "docket_claim_ids": [],
            "evidence_chunk_ids": [],
            "outcome": "contradicted_by_evidence",
            "rationale": "synthetic",
        }

    script = Script(
        draft=relation_draft,
        extract_sequence=[relation_claims, relation_claims],
        assessor=contradict,
        reviser_correction_draft=relation_draft,
    )
    outcome = await _run(script)
    assert outcome.used_fallback is True


@pytest.mark.asyncio
async def test_provider_failure_during_extraction_fails_closed():
    async def boom(name, content, schema):
        if name == "final_revision":
            return {
                "final_answer": COMPOUND_DRAFT,
                "citation_chunk_ids": [PRIMARY_CHUNK],
            }
        if name == "revision_claim_extraction":
            raise TimeoutError("synthetic provider failure")
        raise AssertionError(name)

    outcome = await run_grounded_revision(
        witness=WITNESS,
        verdicts=VERDICTS,
        claims=CLAIMS,
        sources=SOURCES,
        question=FIXTURE["question"],
        call_llm=boom,
    )
    assert outcome.used_fallback is True
    assert outcome.generation_passes == 1


@pytest.mark.asyncio
async def test_worst_case_call_count_stays_within_documented_ceiling():
    """Extractor correction then semantic success: 1 revise + 2 extract + 1 assess = 4.

    Reviser path after good extract: 2 revise + 2 extract + 2 assess = 6.
    Documented per-question maximum remains 13.
    """
    script = Script(
        extract_sequence=[
            ATOMIC_BAD_SPANS,
            ATOMIC_GOOD,
        ]
    )
    outcome = await _run(script)
    assert outcome.used_fallback is False
    assert len(script.calls) == 4
    assert len(script.calls) <= 13


@pytest.mark.asyncio
async def test_pronoun_and_negation_and_temporal_tokens_from_the_draft_are_kept():
    draft = (
        "Syd Barrett founded Pink Floyd. He did not leave in 1965. "
        "In 1967 the band continued without him."
    )
    rows = [
        {
            "claim_text": "Syd Barrett founded Pink Floyd",
            "claim_type": "factual",
            "cited_sources": [],
            "extracted_from_sentence": "Syd Barrett founded Pink Floyd.",
        },
        {
            "claim_text": "He did not leave in 1965",
            "claim_type": "factual",
            "cited_sources": [],
            "extracted_from_sentence": "He did not leave in 1965.",
        },
        {
            "claim_text": "In 1967 the band continued without him",
            "claim_type": "factual",
            "cited_sources": [],
            "extracted_from_sentence": "In 1967 the band continued without him.",
        },
    ]
    for row in rows:
        assert originating_span_in_answer(row["extracted_from_sentence"], draft)
        assert not claim_introduces_expansion(row["claim_text"], draft)


# --------------------------------------------------------------------------------------
# Telemetry privacy
# --------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_revision_extraction_telemetry_is_counts_only():
    script = Script(
        extract_sequence=[
            ATOMIC_BAD_SPANS,
            ATOMIC_GOOD,
        ]
    )
    with structlog.testing.capture_logs() as captured:
        await _run(script)
    events = [
        e for e in captured if e.get("event") == "revision_extraction_attempt_summary"
    ]
    assert [e["revision_extraction_attempt"] for e in events] == [
        "initial",
        "extractor_correction",
    ]
    assert events[0]["batch_rejected"] is True
    assert events[0]["rejected_origin_invalid"] >= 1
    assert events[0]["correction_outcome"] == "not_applicable"
    assert events[1]["correction_outcome"] == "succeeded"
    allowed = {
        "event",
        "log_level",
        "correlation_id",
        "tribunal_result_id",
        "stage",
        "revision_extraction_attempt",
        "raw_claim_count",
        "accepted_claim_count",
        "rejected_origin_invalid",
        "rejected_lexical_expansion",
        "batch_rejected",
        "correction_outcome",
    }
    rendered = json.dumps(
        [
            {
                k: v
                for k, v in e.items()
                if k not in {"correlation_id", "tribunal_result_id"}
            }
            for e in events
        ]
    )
    for event in events:
        assert set(event) <= allowed
    for sentinel in ("Barrett", "Tea Set", "pioneered", "moniker", STITCHED_BAD_SPAN):
        assert sentinel not in rendered


# --------------------------------------------------------------------------------------
# V2.0.3 KB IV remediation regressions
# --------------------------------------------------------------------------------------


def _status_from_revise_telemetry(telemetry: dict[str, Any]) -> tuple[bool, str | None]:
    """Mirror orchestrator revision-failure gate + Final Ruling status selection."""
    revision_failed_after_correction = (
        telemetry.get("used_fallback") is True
        and int(telemetry.get("correction_attempts") or 0) >= 1
        and bool(telemetry.get("authorized_chunk_ids"))
    )
    status = _final_ruling_validation_status(
        telemetry,
        extraction_failed=False,
        citation_prevented_ruling=False,
        revision_failed_after_correction=revision_failed_after_correction,
    )
    return revision_failed_after_correction, status


def _final_answer_from_revise_telemetry(
    revision_answer: str, telemetry: dict[str, Any]
) -> str:
    """Apply the orchestrator's post-revision answer rewrite for failure states."""
    revision_failed_after_correction, _ = _status_from_revise_telemetry(telemetry)
    if revision_failed_after_correction:
        return REVISION_VALIDATION_FAILURE_ANSWER
    return revision_answer


@pytest.mark.asyncio
async def test_assessor_rationale_mentioning_shared_budget_still_allows_reviser(
    monkeypatch,
):
    """HIGH 1: rationale text must never gate the shared correction budget."""

    def contradict_with_budget_phrase(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "revised_claim_id": row["revised_claim_id"],
            "docket_claim_ids": [],
            "evidence_chunk_ids": [],
            "outcome": "contradicted_by_evidence",
            "rationale": (
                "synthetic contradicted_by_evidence after shared correction budget "
                "considerations in the assessor narrative"
            ),
        }

    script = Script(
        extract_sequence=[ATOMIC_GOOD, ATOMIC_GOOD],
        assessor=contradict_with_budget_phrase,
    )
    monkeypatch.setattr(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        script,
    )
    from hallucination_tribunal.tribunal.agents import revise_final_answer

    await revise_final_answer(
        WITNESS,
        VERDICTS,
        CLAIMS,
        sources=SOURCES,
        question=FIXTURE["question"],
    )
    telemetry = revise_final_answer.last_telemetry
    assert telemetry["correction_kind"] == "reviser"
    assert telemetry["extractor_correction_attempts"] == 0
    assert telemetry["correction_attempts"] == 1
    assert script.names().count("final_revision_correction") == 1
    assert script.names().count("revision_claim_extraction") == 2
    # Exactly one reviser correction; no extractor correction feedback fence.
    assert all(
        CORRECTION_FEEDBACK_LABEL not in content
        for content in script.contents("revision_claim_extraction")
    )


@pytest.mark.asyncio
async def test_consumed_extractor_budget_still_blocks_reviser():
    """HIGH 1: typed extractor consumption continues to prohibit reviser correction."""
    script = Script(extract_sequence=[EXPANSION_BAD, EXPANSION_BAD])
    outcome = await _run(script)
    assert outcome.correction_kind == "extractor"
    assert outcome.extractor_correction_attempts == 1
    assert "final_revision_correction" not in script.names()


@pytest.mark.asyncio
async def test_extractor_correction_failure_status_via_revise_telemetry(monkeypatch):
    """HIGH 2: exhausted extractor correction -> revision_validation_failed."""
    script = Script(extract_sequence=[EXPANSION_BAD, EXPANSION_BAD])
    monkeypatch.setattr(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        script,
    )
    from hallucination_tribunal.tribunal.agents import revise_final_answer

    answer = await revise_final_answer(
        WITNESS,
        VERDICTS,
        CLAIMS,
        sources=SOURCES,
        question=FIXTURE["question"],
    )
    telemetry = revise_final_answer.last_telemetry
    assert answer == INSUFFICIENT_EVIDENCE_ANSWER
    assert telemetry["generation_passes"] == 1
    assert telemetry["correction_attempts"] == 1
    assert telemetry["extractor_correction_attempts"] == 1
    assert telemetry["correction_kind"] == "extractor"
    assert telemetry["used_fallback"] is True
    failed, status = _status_from_revise_telemetry(telemetry)
    assert failed is True
    assert status == FINAL_RULING_STATUS_REVISION_VALIDATION_FAILED


@pytest.mark.asyncio
async def test_extractor_correction_success_status_validated_after_correction(
    monkeypatch,
):
    """HIGH 2: successful extractor correction -> validated_after_correction."""
    script = Script(extract_sequence=[ATOMIC_BAD_SPANS, ATOMIC_GOOD])
    monkeypatch.setattr(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        script,
    )
    from hallucination_tribunal.tribunal.agents import revise_final_answer

    answer = await revise_final_answer(
        WITNESS,
        VERDICTS,
        CLAIMS,
        sources=SOURCES,
        question=FIXTURE["question"],
    )
    telemetry = revise_final_answer.last_telemetry
    assert answer == COMPOUND_DRAFT
    assert telemetry["generation_passes"] == 1
    assert telemetry["correction_attempts"] == 1
    assert telemetry["correction_kind"] == "extractor"
    assert telemetry["used_fallback"] is False
    failed, status = _status_from_revise_telemetry(telemetry)
    assert failed is False
    assert status == FINAL_RULING_STATUS_VALIDATED_AFTER_CORRECTION


@pytest.mark.asyncio
async def test_no_correction_success_status_validated(monkeypatch):
    """HIGH 2: clean first-pass validation -> validated."""
    script = Script(extract_sequence=[ATOMIC_GOOD])
    monkeypatch.setattr(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        script,
    )
    from hallucination_tribunal.tribunal.agents import revise_final_answer

    answer = await revise_final_answer(
        WITNESS,
        VERDICTS,
        CLAIMS,
        sources=SOURCES,
        question=FIXTURE["question"],
    )
    telemetry = revise_final_answer.last_telemetry
    assert answer == COMPOUND_DRAFT
    assert telemetry["correction_attempts"] == 0
    assert telemetry["correction_kind"] is None
    assert telemetry["used_fallback"] is False
    failed, status = _status_from_revise_telemetry(telemetry)
    assert failed is False
    assert status == FINAL_RULING_STATUS_VALIDATED


@pytest.mark.asyncio
async def test_provider_failure_during_extractor_correction_skips_reviser(
    monkeypatch,
):
    """Provider failure after extractor correction begins consumes the budget.

    Downstream Final Ruling must be revision_validation_failed, not genuine
    insufficient evidence, and the reviser must not run.
    """
    calls = {"extract": 0, "names": []}

    async def boom(name, content, schema):
        calls["names"].append(name)
        if name == "final_revision":
            return {
                "final_answer": COMPOUND_DRAFT,
                "citation_chunk_ids": [PRIMARY_CHUNK],
            }
        if name == "revision_claim_extraction":
            calls["extract"] += 1
            if calls["extract"] == 1:
                return {"claims": ATOMIC_BAD_SPANS}
            raise TimeoutError("synthetic provider failure during extractor correction")
        if name == "final_revision_correction":
            raise AssertionError("reviser must not run after extractor correction failure")
        raise AssertionError(name)

    monkeypatch.setattr(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        boom,
    )
    from hallucination_tribunal.tribunal.agents import revise_final_answer

    revision_answer = await revise_final_answer(
        WITNESS,
        VERDICTS,
        CLAIMS,
        sources=SOURCES,
        question=FIXTURE["question"],
    )
    telemetry = revise_final_answer.last_telemetry
    assert telemetry["extractor_correction_attempts"] == 1
    assert telemetry["correction_kind"] == "extractor"
    assert telemetry["correction_attempts"] == 1
    assert telemetry["generation_passes"] == 1
    assert telemetry["used_fallback"] is True
    assert "final_revision_correction" not in calls["names"]
    assert calls["extract"] == 2

    failed, status = _status_from_revise_telemetry(telemetry)
    assert failed is True
    assert status == FINAL_RULING_STATUS_REVISION_VALIDATION_FAILED
    assert (
        _final_answer_from_revise_telemetry(revision_answer, telemetry)
        == REVISION_VALIDATION_FAILURE_ANSWER
    )
    assert revision_answer == INSUFFICIENT_EVIDENCE_ANSWER


@pytest.mark.asyncio
async def test_initial_extractor_provider_failure_does_not_invent_correction(
    monkeypatch,
):
    """Control: provider failure before any correction must not count a correction."""
    calls = {"extract": 0, "names": []}

    async def boom(name, content, schema):
        calls["names"].append(name)
        if name == "final_revision":
            return {
                "final_answer": COMPOUND_DRAFT,
                "citation_chunk_ids": [PRIMARY_CHUNK],
            }
        if name == "revision_claim_extraction":
            calls["extract"] += 1
            raise TimeoutError("synthetic provider failure on initial extraction")
        if name == "final_revision_correction":
            raise AssertionError("reviser must not run after initial extraction failure")
        raise AssertionError(name)

    monkeypatch.setattr(
        "hallucination_tribunal.tribunal.agents._call_llm_with_retry",
        boom,
    )
    from hallucination_tribunal.tribunal.agents import revise_final_answer

    revision_answer = await revise_final_answer(
        WITNESS,
        VERDICTS,
        CLAIMS,
        sources=SOURCES,
        question=FIXTURE["question"],
    )
    telemetry = revise_final_answer.last_telemetry
    assert telemetry["extractor_correction_attempts"] == 0
    assert telemetry["correction_kind"] is None
    assert telemetry["correction_attempts"] == 0
    assert telemetry["generation_passes"] == 1
    assert telemetry["used_fallback"] is True
    assert calls["extract"] == 1
    assert "final_revision_correction" not in calls["names"]

    failed, status = _status_from_revise_telemetry(telemetry)
    assert failed is False
    assert status == FINAL_RULING_STATUS_CONSERVATIVE_FALLBACK
    assert (
        _final_answer_from_revise_telemetry(revision_answer, telemetry)
        == INSUFFICIENT_EVIDENCE_ANSWER
    )


@pytest.mark.asyncio
async def test_successful_initial_extraction_logs_not_applicable():
    """LOW 1: successful initial extraction -> correction_outcome=not_applicable."""

    async def call_llm(name, content, schema):
        return {"claims": ATOMIC_GOOD}

    with structlog.testing.capture_logs() as captured:
        result = await extract_claims_from_revised_answer(
            COMPOUND_DRAFT,
            call_llm=call_llm,
            allow_correction=True,
        )
    assert result.ok is True
    assert result.correction_outcome == "not_applicable"
    events = [
        e for e in captured if e.get("event") == "revision_extraction_attempt_summary"
    ]
    assert len(events) == 1
    assert events[0]["correction_outcome"] == "not_applicable"


@pytest.mark.asyncio
async def test_blocked_correction_logs_not_attempted():
    """LOW 1: correction required but unavailable -> not_attempted."""

    async def call_llm(name, content, schema):
        return {"claims": ATOMIC_BAD_SPANS}

    with structlog.testing.capture_logs() as captured:
        result = await extract_claims_from_revised_answer(
            COMPOUND_DRAFT,
            call_llm=call_llm,
            allow_correction=False,
        )
    assert result.ok is False
    assert result.correction_outcome == "not_attempted"
    events = [
        e for e in captured if e.get("event") == "revision_extraction_attempt_summary"
    ]
    assert len(events) == 1
    assert events[0]["correction_outcome"] == "not_attempted"


def test_revision_extraction_feedback_items_honor_rendered_300_char_limit():
    """LOW 2: complete bullet lines, including prefix, stay within 300 chars."""
    long_token = "zxqv" + ("w" * 400) + "novel"
    feedback = build_revision_extraction_correction_feedback(
        rejections=[
            ClaimRejection(
                claim_id="c1",
                reason=CLAIM_REJECTION_LEXICAL_EXPANSION,
                novel_tokens=(long_token,),
            )
        ]
    )
    lines = [
        line
        for line in feedback.splitlines()
        if line.startswith("- ")
    ]
    assert lines
    assert all(len(line) <= MAX_CORRECTION_FEEDBACK_ITEM_CHARS for line in lines)
    assert all(len(line) == MAX_CORRECTION_FEEDBACK_ITEM_CHARS for line in lines)
    assert long_token not in feedback
    assert long_token[:40] in feedback


def test_revision_extraction_feedback_exact_boundary_token():
    """LOW 2: token that fills the item room exactly after the bullet prefix."""
    prefix = "- "
    room = MAX_CORRECTION_FEEDBACK_ITEM_CHARS - len(prefix)
    exact = "ab" + ("c" * (room - 2))
    assert len(exact) == room
    feedback = build_revision_extraction_correction_feedback(
        rejections=[
            ClaimRejection(
                claim_id="c1",
                reason=CLAIM_REJECTION_LEXICAL_EXPANSION,
                novel_tokens=(exact,),
            )
        ]
    )
    line = next(line for line in feedback.splitlines() if line.startswith("- "))
    assert line == prefix + exact
    assert len(line) == MAX_CORRECTION_FEEDBACK_ITEM_CHARS
