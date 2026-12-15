"""Tribunal agent stages."""

import json
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import ValidationError

from hallucination_tribunal.core.logging import get_logger
from hallucination_tribunal.core.providers.ollama_llm import get_llm_provider
from hallucination_tribunal.constants.tribunal import (
    WARNING_DUPLICATE_VERDICT,
    WARNING_JUDGE_LLM_FAILED,
    WARNING_JUDGE_MALFORMED_VERDICT,
    WARNING_MISSING_VERDICT,
    WARNING_PROSECUTOR_LLM_FAILED,
    WARNING_PROSECUTOR_MALFORMED_OBJECTION,
    WARNING_PROSECUTOR_ZERO_OBJECTIONS,
)
from hallucination_tribunal.models.domain import (
    Citation,
    Claim,
    EvidenceCatalog,
    JudgeVerdict,
    ProsecutorObjection,
    RetrievedSource,
    ValidationWarning,
    Verdict,
    WitnessAnswer,
)
from hallucination_tribunal.tribunal.prompts import (
    format_context,
    format_judge_context,
    format_prosecutor_context,
    load_prompt,
)
from hallucination_tribunal.tribunal.validation import (
    authorized_chunk_ids_from_sources,
    validate_citation_ids,
    validate_claim_id,
    validate_prosecutor_objections,
)
from hallucination_tribunal.tribunal.verdict_semantics import (
    ClaimSearchStatus,
    apply_mechanical_verdict_gates,
    nee_fallback_verdict,
)

logger = get_logger(__name__)

# Application-observed call accounting for the current stage. Provider SDK
# retries are not observable here and are recorded separately as unavailable.
_stage_logical_calls: ContextVar[int] = ContextVar("stage_logical_calls", default=0)
_stage_application_retries: ContextVar[int] = ContextVar(
    "stage_application_retries", default=0
)
_stage_provider_attempts: ContextVar[int] = ContextVar(
    "stage_provider_attempts", default=0
)


def reset_stage_llm_telemetry() -> None:
    _stage_logical_calls.set(0)
    _stage_application_retries.set(0)
    _stage_provider_attempts.set(0)


def stage_llm_telemetry() -> dict[str, int | None]:
    """Return application-observed telemetry for the current stage.

    ``provider_sdk_retries`` is None because SDK-internal retries are not
    observable at this layer.
    """
    return {
        "logical_llm_calls": _stage_logical_calls.get(),
        "provider_retries": _stage_application_retries.get(),
        "provider_attempts": _stage_provider_attempts.get(),
        "provider_sdk_retries": None,
    }


def _operational_llm_error_types() -> tuple[type[BaseException], ...]:
    """Expected Judge LLM transport/provider failures (not programming bugs)."""
    from hallucination_tribunal.core.providers.llm import OllamaModelUnavailableError

    errors: list[type[BaseException]] = [
        TimeoutError,
        ConnectionError,
        OSError,
        RuntimeError,
        httpx.TimeoutException,
        httpx.TransportError,
        httpx.HTTPError,
        OllamaModelUnavailableError,
        json.JSONDecodeError,
        ValidationError,
        KeyError,
        TypeError,
        ValueError,
    ]
    try:
        import openai

        errors.extend(
            [
                openai.APITimeoutError,
                openai.APIConnectionError,
                openai.RateLimitError,
                openai.APIStatusError,
                openai.APIError,
            ]
        )
    except ImportError:
        pass
    return tuple(errors)


OPERATIONAL_LLM_ERRORS = _operational_llm_error_types()


async def _call_llm_with_retry(
    prompt_name: str,
    user_content: str,
    schema: dict[str, Any],
) -> dict[str, Any]:
    prompt = load_prompt(prompt_name)
    llm = get_llm_provider()
    system = prompt["system"]
    _stage_logical_calls.set(_stage_logical_calls.get() + 1)
    _stage_provider_attempts.set(_stage_provider_attempts.get() + 1)
    try:
        return await llm.generate_structured(system, user_content, schema)
    except (json.JSONDecodeError, ValidationError, KeyError) as first_error:
        logger.warning(
            "llm_retry",
            prompt=prompt_name,
            error_type=type(first_error).__name__,
            error=str(first_error),
        )
        retry_content = (
            f"{user_content}\n\nIMPORTANT: Respond with valid JSON only."
        )
        _stage_application_retries.set(_stage_application_retries.get() + 1)
        _stage_provider_attempts.set(_stage_provider_attempts.get() + 1)
        return await llm.generate_structured(system, retry_content, schema)


async def generate_witness_answer(
    question: str,
    sources: list[RetrievedSource],
    *,
    catalog: EvidenceCatalog | None = None,
    document_ids: list[str] | None = None,
    collect_warnings: list[ValidationWarning] | None = None,
) -> WitnessAnswer:
    if not sources:
        return WitnessAnswer(
            answer_text="The provided documents do not contain enough evidence to answer this question.",
            citations=[],
            uncertainty_notes="No evidence was retrieved from the document corpus.",
        )

    context = format_context(sources)
    user_content = f"Question: {question}\n\nRetrieved Evidence:\n{context}"
    schema = load_prompt("witness")["output_schema"]

    data = await _call_llm_with_retry("witness", user_content, schema)
    authorized = authorized_chunk_ids_from_sources(sources)
    catalog_ids = set(catalog.items.keys()) if catalog is not None else None
    citations: list[Citation] = []
    for c in data.get("citations") or []:
        if not isinstance(c, dict):
            continue
        raw_chunk = c.get("chunk_id")
        if raw_chunk is None or raw_chunk == "":
            citations.append(
                Citation(
                    document_name=c.get("document_name", ""),
                    page_number=c.get("page_number"),
                    section_title=c.get("section_title"),
                    chunk_id=None,
                )
            )
            continue
        valid = validate_citation_ids(
            [raw_chunk],
            authorized_chunk_ids=authorized,
            catalog_chunk_ids=catalog_ids,
            catalog=catalog,
            document_ids=document_ids,
            field_name="witness_citations",
            warnings=collect_warnings,
            # Catalog membership is required only when a catalog is present.
            require_catalog_membership=catalog is not None,
        )
        citations.append(
            Citation(
                document_name=c.get("document_name", ""),
                page_number=c.get("page_number"),
                section_title=c.get("section_title"),
                chunk_id=valid[0] if valid else None,
            )
        )
    return WitnessAnswer(
        answer_text=data.get("answer_text", ""),
        citations=citations,
        uncertainty_notes=data.get("uncertainty_notes"),
    )


async def extract_claims(
    witness: WitnessAnswer,
    sources: list[RetrievedSource] | None = None,
    *,
    collect_warnings: list[ValidationWarning] | None = None,
    call_llm=None,
) -> list[Claim]:
    """Extract claims from the Witness answer only (E.4.1).

    ``sources`` is retained for call-site compatibility but is not provided to
    the extractor. Retrieved document text must not drive claim invention.
    """
    _ = sources  # intentionally unused; Witness-only extraction
    from hallucination_tribunal.tribunal.claim_extraction import (
        extract_and_validate_witness_claims,
    )

    llm_call = call_llm or _call_llm_with_retry
    before = stage_llm_telemetry()
    result = await extract_and_validate_witness_claims(
        witness,
        call_llm=llm_call,
        collect_warnings=collect_warnings,
    )
    after = stage_llm_telemetry()
    observed_retries = int(after["provider_retries"] or 0) - int(
        before["provider_retries"] or 0
    )
    # Attach telemetry for orchestrator stage diagnostics (not part of public API).
    extract_claims.last_telemetry = {  # type: ignore[attr-defined]
        "logical_llm_calls": result.logical_llm_calls,
        "provider_retries": observed_retries,
        "provider_attempts": result.logical_llm_calls + observed_retries,
        "provider_sdk_retries": None,
        "correction_attempts": result.correction_attempts,
        "ok": result.ok,
    }
    return result.claims


async def generate_objections(
    claims: list[Claim],
    witness: WitnessAnswer,
    sources: list[RetrievedSource],
    *,
    prosecutor_sources: list[RetrievedSource] | None = None,
    allowed_chunk_ids: set[str] | None = None,
    catalog_chunk_ids: set[str] | None = None,
    catalog: EvidenceCatalog | None = None,
    document_ids: list[str] | None = None,
    collect_warnings: list[ValidationWarning] | None = None,
) -> list[ProsecutorObjection]:
    """Generate Prosecutor objections.

    When ``prosecutor_sources`` is provided (independent retrieval), evidence is
    labeled by origin. Claim/chunk IDs are validated centrally; never remapped.
    """
    if not claims:
        return []

    if prosecutor_sources is not None:
        context = format_prosecutor_context(
            witness_sources=sources,
            prosecutor_sources=prosecutor_sources,
        )
        default_authorized = authorized_chunk_ids_from_sources(
            [*sources, *prosecutor_sources]
        )
    else:
        context = format_context(sources)
        default_authorized = authorized_chunk_ids_from_sources(sources)

    # None = derive; explicit empty set = no authorized citation IDs.
    if allowed_chunk_ids is not None:
        evidence_chunk_ids = set(allowed_chunk_ids)
    else:
        evidence_chunk_ids = default_authorized

    claims_text = json.dumps([c.model_dump() for c in claims], indent=2)
    user_content = (
        f"Witness Answer:\n{witness.answer_text}\n\n"
        f"Claims:\n{claims_text}\n\n"
        f"Retrieved Evidence:\n{context}"
    )
    schema = load_prompt("prosecutor")["output_schema"]
    independent = prosecutor_sources is not None or allowed_chunk_ids is not None
    try:
        data = await _call_llm_with_retry("prosecutor", user_content, schema)
    except (json.JSONDecodeError, ValidationError, KeyError, TypeError, ValueError) as exc:
        if not independent:
            raise
        logger.warning(
            "prosecutor_llm_failed",
            error_type=type(exc).__name__,
            error=str(exc),
        )
        if collect_warnings is not None:
            collect_warnings.append(
                ValidationWarning(
                    code=WARNING_PROSECUTOR_LLM_FAILED,
                    message=f"Prosecutor LLM failed after retry: {type(exc).__name__}",
                )
            )
        return []

    if "objections" not in data:
        if collect_warnings is not None:
            collect_warnings.append(
                ValidationWarning(
                    code=WARNING_PROSECUTOR_MALFORMED_OBJECTION,
                    message="Prosecutor response omitted the objections field",
                )
            )
        return []

    raw_objections = data.get("objections")
    # Empty list is successful completion when no material deficiencies exist.
    if isinstance(raw_objections, list) and len(raw_objections) == 0:
        if collect_warnings is not None:
            collect_warnings.append(
                ValidationWarning(
                    code=WARNING_PROSECUTOR_ZERO_OBJECTIONS,
                    message=(
                        "Prosecutor returned zero objections; treated as successful "
                        "completion with no material evidentiary deficiencies"
                    ),
                )
            )
        return []

    return validate_prosecutor_objections(
        raw_objections,
        known_claim_ids={c.claim_id for c in claims},
        authorized_chunk_ids=evidence_chunk_ids,
        catalog_chunk_ids=catalog_chunk_ids,
        catalog=catalog,
        document_ids=document_ids,
        warnings=collect_warnings,
        require_catalog_membership=independent,
    )


@dataclass(frozen=True)
class CitationValidationState:
    """Citation validation outcome for one Judge execution."""

    rejected_required_citations: bool = False
    retained_claim_linked_citations: bool = False


class JudgeExecutionResult(list):
    """Judge verdicts and the citation state belonging to that execution."""

    def __init__(
        self,
        verdicts: list[JudgeVerdict],
        citation_state: CitationValidationState | None = None,
    ) -> None:
        super().__init__(verdicts)
        self.citation_state = citation_state or CitationValidationState()


def _submitted_citations_were_rejected(submitted: Any, valid_cites: list[str]) -> bool:
    """True when citation validation dropped a submitted citation as invalid."""
    if submitted is None:
        return False
    if not isinstance(submitted, list):
        return True
    valid = set(valid_cites)
    for entry in submitted:
        if not isinstance(entry, str) or not entry.strip():
            return True
        if entry.strip() not in valid:
            return True
    return False


async def generate_verdicts(
    claims: list[Claim],
    objections: list[ProsecutorObjection],
    witness: WitnessAnswer,
    sources: list[RetrievedSource],
    *,
    judge_sources: list[RetrievedSource] | None = None,
    witness_sources: list[RetrievedSource] | None = None,
    prosecutor_sources: list[RetrievedSource] | None = None,
    allowed_chunk_ids: set[str] | None = None,
    catalog_chunk_ids: set[str] | None = None,
    catalog: EvidenceCatalog | None = None,
    document_ids: list[str] | None = None,
    claim_search_status: dict[str, ClaimSearchStatus] | None = None,
    collect_warnings: list[ValidationWarning] | None = None,
) -> JudgeExecutionResult:
    """Generate Judge verdicts.

    Both IR-on and IR-off paths enforce identical claim-ID membership (no silent
    remap), citation validation, and mechanical verdict gates (E.4.3).
    Independent path uses labeled multi-agent evidence; V1 uses Witness sources.
    Citation validation state is returned with this execution's verdicts.
    """
    if not claims:
        return JudgeExecutionResult([], CitationValidationState())

    independent = judge_sources is not None
    if independent:
        wit_ctx = witness_sources if witness_sources is not None else sources
        pros_ctx = prosecutor_sources or []
        judge_ctx = judge_sources or []
        context = format_judge_context(
            witness_sources=wit_ctx,
            prosecutor_sources=pros_ctx,
            judge_sources=judge_ctx,
        )
        # None = derive from evidence shown to Judge; explicit empty = none authorized.
        if allowed_chunk_ids is not None:
            evidence_chunk_ids = set(allowed_chunk_ids)
        else:
            evidence_chunk_ids = authorized_chunk_ids_from_sources(
                [*wit_ctx, *pros_ctx, *judge_ctx]
            )
    else:
        context = format_context(sources)
        if allowed_chunk_ids is not None:
            evidence_chunk_ids = set(allowed_chunk_ids)
        else:
            evidence_chunk_ids = authorized_chunk_ids_from_sources(sources)

    claims_text = json.dumps([c.model_dump() for c in claims], indent=2)
    objections_text = json.dumps([o.model_dump() for o in objections], indent=2)
    user_content = (
        f"Witness Answer:\n{witness.answer_text}\n\n"
        f"Claims:\n{claims_text}\n\n"
        f"Prosecutor Objections (allegations only):\n{objections_text}\n\n"
        f"Retrieved Evidence:\n{context}"
    )
    schema = load_prompt("judge")["output_schema"]
    try:
        data = await _call_llm_with_retry("judge", user_content, schema)
    except OPERATIONAL_LLM_ERRORS as exc:
        logger.warning(
            "judge_llm_failed",
            error_type=type(exc).__name__,
            error=str(exc),
        )
        if collect_warnings is not None:
            collect_warnings.append(
                ValidationWarning(
                    code=WARNING_JUDGE_LLM_FAILED,
                    message=(
                        "Judge LLM failed after retry: "
                        f"{type(exc).__name__}"
                    ),
                )
            )
        return JudgeExecutionResult(
            [
                nee_fallback_verdict(
                    claim.claim_id,
                    "Judge LLM failed after retry; Not Enough Evidence.",
                )
                for claim in claims
            ],
            CitationValidationState(),
        )

    claim_id_set = {c.claim_id for c in claims}
    resolved_catalog_ids = catalog_chunk_ids
    if resolved_catalog_ids is None and catalog is not None:
        resolved_catalog_ids = set(catalog.items.keys())

    parsed_by_claim: dict[str, JudgeVerdict] = {}
    relevance_by_claim: dict[str, str | None] = {}
    adequacy_by_claim: dict[str, str | None] = {}
    rejected_required_citations = False
    retained_claim_linked_citations = False
    citation_required_verdicts = {
        Verdict.SUPPORTED,
        Verdict.PARTIALLY_SUPPORTED,
        Verdict.CONTRADICTED,
        Verdict.UNSUPPORTED,
    }
    claim_linked_verdicts = {
        Verdict.SUPPORTED,
        Verdict.PARTIALLY_SUPPORTED,
        Verdict.CONTRADICTED,
    }
    for item in data.get("verdicts") or []:
        if not isinstance(item, dict):
            if collect_warnings is not None:
                collect_warnings.append(
                    ValidationWarning(
                        code=WARNING_JUDGE_MALFORMED_VERDICT,
                        message="Skipped non-object judge verdict entry",
                    )
                )
            continue

        claim_id = validate_claim_id(
            item.get("claim_id"),
            known_claim_ids=claim_id_set,
            warnings=collect_warnings,
            context="verdict",
        )
        if claim_id is None:
            continue
        if claim_id in parsed_by_claim:
            if collect_warnings is not None:
                collect_warnings.append(
                    ValidationWarning(
                        code=WARNING_DUPLICATE_VERDICT,
                        message=(
                            f"Duplicate verdict for claim_id={claim_id}; keeping first"
                        ),
                        claim_id=claim_id,
                    )
                )
            continue

        try:
            verdict_label = Verdict(
                item.get("verdict", Verdict.NOT_ENOUGH_EVIDENCE.value)
            )
        except ValueError:
            verdict_label = Verdict.NOT_ENOUGH_EVIDENCE

        try:
            confidence = float(item.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        confidence = max(0.0, min(1.0, confidence))

        submitted_sources = item.get("supporting_sources")
        valid_cites = validate_citation_ids(
            submitted_sources,
            authorized_chunk_ids=evidence_chunk_ids,
            catalog_chunk_ids=resolved_catalog_ids,
            catalog=catalog,
            document_ids=document_ids,
            claim_id=claim_id,
            field_name="supporting_sources",
            warnings=collect_warnings,
            require_catalog_membership=independent,
        )
        submitted_rejected = _submitted_citations_were_rejected(
            submitted_sources, valid_cites
        )
        if (
            submitted_rejected
            and verdict_label in citation_required_verdicts
            and not valid_cites
        ):
            rejected_required_citations = True
        if verdict_label in claim_linked_verdicts and valid_cites:
            retained_claim_linked_citations = True

        relevance_by_claim[claim_id] = item.get("relevance")
        adequacy_by_claim[claim_id] = item.get("evidence_adequacy")
        parsed_by_claim[claim_id] = JudgeVerdict.model_validate(
            {
                "claim_id": claim_id,
                "verdict": verdict_label,
                "confidence": confidence,
                "explanation": item.get("explanation", ""),
                "supporting_sources": valid_cites,
                "recommended_revision": item.get("recommended_revision"),
                "evidence_adequacy": item.get("evidence_adequacy"),
            }
        )

    citation_state = CitationValidationState(
        rejected_required_citations=rejected_required_citations,
        retained_claim_linked_citations=retained_claim_linked_citations,
    )
    status_map = claim_search_status or {}
    # V1 shared retrieval has no per-claim search status; default ADEQUATE so
    # citation/relevance gates still apply without falsely treating shared
    # retrieval as empty. Independent path supplies explicit statuses.
    default_status = (
        ClaimSearchStatus.EMPTY if independent else ClaimSearchStatus.ADEQUATE
    )
    ordered: list[JudgeVerdict] = []
    for claim in claims:
        verdict = parsed_by_claim.get(claim.claim_id)
        if verdict is None:
            if collect_warnings is not None:
                collect_warnings.append(
                    ValidationWarning(
                        code=WARNING_MISSING_VERDICT,
                        message=(
                            f"Missing Judge verdict for claim {claim.claim_id}; "
                            "defaulting to Not Enough Evidence"
                        ),
                        claim_id=claim.claim_id,
                    )
                )
            verdict = nee_fallback_verdict(
                claim.claim_id,
                "Missing Judge verdict for claim; Not Enough Evidence.",
            )
        status = status_map.get(claim.claim_id, default_status)
        ordered.append(
            apply_mechanical_verdict_gates(
                verdict,
                search_status=status,
                relevance=relevance_by_claim.get(claim.claim_id),
                evidence_adequacy=adequacy_by_claim.get(claim.claim_id),
                warnings=collect_warnings,
            )
        )
    return JudgeExecutionResult(ordered, citation_state)


async def revise_final_answer(
    witness: WitnessAnswer,
    verdicts: list[JudgeVerdict],
    claims: list[Claim],
    *,
    catalog: EvidenceCatalog | None = None,
    sources: list[RetrievedSource] | None = None,
    document_ids: list[str] | None = None,
    question: str | None = None,
    collect_warnings: list[ValidationWarning] | None = None,
    max_correction_passes: int | None = None,
    correlation_id: str | None = None,
) -> str:
    """Produce a grounded Final Ruling with bounded correction and O4 fallback.

    Keyword evidence inputs are additive. Callers may still invoke with the
    legacy positional ``(witness, verdicts, claims)`` signature; when no
    sources/catalog are supplied, revision uses an empty evidence pool and
    falls back conservatively rather than returning the unverified Witness text.
    """
    from hallucination_tribunal.constants.tribunal import (
        MAX_REVISION_CORRECTION_PASSES,
    )
    from hallucination_tribunal.tribunal.revision import (
        REVISION_OPERATIONAL_ERRORS,
        run_grounded_revision,
    )

    reset_stage_llm_telemetry()
    outcome = await run_grounded_revision(
        witness=witness,
        verdicts=verdicts,
        claims=claims,
        catalog=catalog,
        sources=sources,
        document_ids=document_ids,
        question=question,
        collect_warnings=collect_warnings,
        call_llm=_call_llm_with_retry,
        max_correction_passes=(
            MAX_REVISION_CORRECTION_PASSES
            if max_correction_passes is None
            else max_correction_passes
        ),
        operational_errors=REVISION_OPERATIONAL_ERRORS,
        correlation_id=correlation_id,
    )
    observed = stage_llm_telemetry()
    revise_final_answer.last_telemetry = {  # type: ignore[attr-defined]
        "logical_llm_calls": observed["logical_llm_calls"],
        "provider_retries": observed["provider_retries"],
        "provider_attempts": observed["provider_attempts"],
        "provider_sdk_retries": None,
        # Shared budget is at most one (extractor XOR reviser). Count either kind
        # without inventing reviser generation_passes for extractor corrections.
        "correction_attempts": 1 if outcome.correction_kind is not None else 0,
        "extractor_correction_attempts": outcome.extractor_correction_attempts,
        "correction_kind": outcome.correction_kind,
        "generation_passes": outcome.generation_passes,
        "semantic_assessment_calls": outcome.semantic_assessment_calls,
        "authorized_chunk_ids": list(outcome.authorized_chunk_ids),
        "used_fallback": outcome.used_fallback,
        "duration_ms": None,
    }
    return outcome.final_answer
