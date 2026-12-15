"""Tribunal orchestration pipeline."""

from __future__ import annotations

import time
from collections.abc import Sequence

import httpx

from hallucination_tribunal.constants.tribunal import (
    CLAIM_EXTRACTION_FAILURE_ANSWER,
    CLAIM_EXTRACTION_FAILURE_NOTICE,
    JUDGE_CITATION_FAILURE_ANSWER,
    JUDGE_CITATION_FAILURE_NOTICE,
    REVISION_VALIDATION_FAILURE_ANSWER,
    REVISION_VALIDATION_FAILURE_NOTICE,
    DEFAULT_CANDIDATE_K_PER_BRANCH,
    DEFAULT_FINAL_K,
    FINAL_RULING_STATUS_CLAIM_EXTRACTION_FAILED,
    FINAL_RULING_STATUS_CONSERVATIVE_FALLBACK,
    FINAL_RULING_STATUS_JUDGE_CITATION_FAILED,
    FINAL_RULING_STATUS_REVISION_VALIDATION_FAILED,
    FINAL_RULING_STATUS_VALIDATED,
    FINAL_RULING_STATUS_VALIDATED_AFTER_CORRECTION,
    MAX_BATCH_RETRIEVAL_QUERIES,
    MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL,
    OVERALL_VERDICT_POLICY_VERSION,
    RELIABILITY_SCORING_VERSION,
    WARNING_DOCUMENT_SCOPE_VIOLATION,
    WARNING_EMPTY_RETRIEVAL,
    WARNING_EVIDENCE_CATALOG_CONFLICT,
    WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE,
    WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED,
    WARNING_RETRIEVAL_FAILED,
    WARNING_REVISION_CONSERVATIVE_FALLBACK,
    WARNING_REVISION_CORRECTION_APPLIED,
    WARNING_REVISION_VALIDATION_FALLBACK,
)
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.core.db import get_database
from hallucination_tribunal.core.logging import get_logger
from hallucination_tribunal.models.domain import (
    Claim,
    EffectiveRunConfiguration,
    EvidenceOrigin,
    ProsecutorObjection,
    RetrievedSource,
    RetrievalTrace,
    ScoreType,
    StageTelemetryRecord,
    TribunalResult,
    ValidationWarning,
    verdict_label,
)
from hallucination_tribunal.retrieval.service import RetrievalService
from hallucination_tribunal.tribunal.abstention import is_pure_abstention
from hallucination_tribunal.tribunal.agents import (
    CitationValidationState,
    JudgeExecutionResult,
    extract_claims,
    generate_objections,
    generate_verdicts,
    generate_witness_answer,
    reset_stage_llm_telemetry,
    revise_final_answer,
    stage_llm_telemetry,
)
from hallucination_tribunal.tribunal.evidence import (
    EvidenceCatalogBuilder,
    EvidenceCatalogConflictError,
)
from hallucination_tribunal.tribunal.query_builder import (
    build_judge_query,
    build_prosecutor_query,
)
from hallucination_tribunal.tribunal.scoring import (
    compute_reliability_score,
    summarize_claim_support,
)
from hallucination_tribunal.tribunal.validation_logging import (
    WarningCollector,
    begin_execution_logging,
    bind_tribunal_result_id,
    log_expected_abstention,
    log_extraction_failure,
    log_extraction_failure_ruling,
    log_failure_state_ruling,
    log_stage_completion,
    set_log_stage,
    stage_warning_count,
)
from hallucination_tribunal.tribunal.verdict_semantics import ClaimSearchStatus

logger = get_logger(__name__)


def _operational_retrieval_error_types() -> tuple[type[BaseException], ...]:
    """Expected provider/transport failures; programming bugs are not included."""
    from hallucination_tribunal.core.providers.llm import OllamaModelUnavailableError

    errors: list[type[BaseException]] = [
        TimeoutError,
        ConnectionError,
        OSError,
        RuntimeError,
        OllamaModelUnavailableError,
        httpx.TimeoutException,
        httpx.TransportError,
        httpx.HTTPError,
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


OPERATIONAL_RETRIEVAL_ERRORS = _operational_retrieval_error_types()


def _split_overflow_batches(
    claims: Sequence[Claim],
    max_batches: int = MAX_BATCH_RETRIEVAL_QUERIES,
) -> list[list[Claim]]:
    """Partition overflow claims into at most ``max_batches`` non-empty batches."""
    if not claims:
        return []
    batch_count = min(max_batches, len(claims))
    batches: list[list[Claim]] = [[] for _ in range(batch_count)]
    for index, claim in enumerate(claims):
        batches[index % batch_count].append(claim)
    return [batch for batch in batches if batch]


def _filter_to_authorized_scope(
    sources: list[RetrievedSource],
    document_ids: list[str] | None,
) -> tuple[list[RetrievedSource], list[RetrievedSource]]:
    """Return (in_scope, out_of_scope) sources for the authorized document filter.

    ``None`` means unrestricted. An explicit empty list authorizes no documents.
    """
    if document_ids is None:
        return sources, []
    allowed = set(document_ids)
    in_scope = [src for src in sources if src.document_id in allowed]
    out_of_scope = [src for src in sources if src.document_id not in allowed]
    return in_scope, out_of_scope


def _execution_citation_state(judge_result: object) -> CitationValidationState:
    """Return citation state belonging to this Judge execution only."""
    if isinstance(judge_result, JudgeExecutionResult):
        state = judge_result.citation_state
        if isinstance(state, CitationValidationState):
            return state
    return CitationValidationState()


def _rewrite_failure_notices(
    warnings: list[ValidationWarning],
    message: str,
) -> None:
    """Replace fallback notice text with a controlled failure-cause notice."""
    rewritten: list[ValidationWarning] = []
    notice_written = False
    for warning in warnings:
        if warning.code in {
            WARNING_REVISION_CONSERVATIVE_FALLBACK,
            WARNING_REVISION_VALIDATION_FALLBACK,
        }:
            rewritten.append(warning.model_copy(update={"message": message}))
            notice_written = True
        else:
            rewritten.append(warning)
    if not notice_written:
        rewritten.append(
            ValidationWarning(
                code=WARNING_REVISION_CONSERVATIVE_FALLBACK,
                message=message,
            )
        )
    warnings[:] = rewritten


def _observed_int(value: object, default: int = 0) -> int:
    """Coerce application telemetry to int; ignore mocked or missing values."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return int(value)


def _final_ruling_validation_status(
    revision_map: dict,
    *,
    extraction_failed: bool,
    citation_prevented_ruling: bool,
    revision_failed_after_correction: bool,
) -> str | None:
    """Derive Final Ruling validation status from execution metadata only.

    Returns ``None`` when metadata does not establish a status; a missing
    warning list is never treated as proof of successful validation.
    """
    if extraction_failed:
        return FINAL_RULING_STATUS_CLAIM_EXTRACTION_FAILED
    if citation_prevented_ruling:
        return FINAL_RULING_STATUS_JUDGE_CITATION_FAILED
    if revision_failed_after_correction:
        return FINAL_RULING_STATUS_REVISION_VALIDATION_FAILED
    if revision_map.get("used_fallback") is True:
        return FINAL_RULING_STATUS_CONSERVATIVE_FALLBACK
    if (
        revision_map.get("used_fallback") is False
        and _observed_int(revision_map.get("generation_passes", 0)) >= 1
    ):
        if _observed_int(revision_map.get("correction_attempts", 0)) >= 1:
            return FINAL_RULING_STATUS_VALIDATED_AFTER_CORRECTION
        return FINAL_RULING_STATUS_VALIDATED
    return None


def _score_type_for_method(method: str) -> ScoreType:
    if method == "hybrid":
        return ScoreType.RRF_FUSION
    return ScoreType.VECTOR_SIMILARITY


def _merge_sources_isolating_conflicts(
    builder: EvidenceCatalogBuilder,
    sources: list[RetrievedSource],
    *,
    origin: EvidenceOrigin,
    query_id: str,
    score_type: ScoreType,
    warnings: list[ValidationWarning],
    claim_ids: list[str] | None = None,
) -> list[RetrievedSource]:
    """Add sources one-by-one so a single conflict does not discard the batch."""
    accepted: list[RetrievedSource] = []
    for index, source in enumerate(sources):
        try:
            builder.add_source(
                source,
                origin=origin,
                query_id=query_id,
                original_rank=index,
                final_rank=index,
                score_type=score_type,
            )
            accepted.append(source)
        except EvidenceCatalogConflictError as exc:
            logger.warning(
                "evidence_catalog_conflict",
                chunk_id=source.chunk_id,
                origin=origin.value,
                error=str(exc),
            )
            warnings.append(
                ValidationWarning(
                    code=WARNING_EVIDENCE_CATALOG_CONFLICT,
                    message=str(exc),
                    chunk_id=source.chunk_id,
                    claim_id=(
                        claim_ids[0]
                        if claim_ids is not None and len(claim_ids) == 1
                        else None
                    ),
                )
            )
    return accepted


class TribunalOrchestrator:
    def __init__(self):
        self.retrieval = RetrievalService()
        self.db = get_database()

    async def run(
        self,
        question: str,
        document_ids: list[str] | None = None,
        top_k: int = 6,
    ) -> TribunalResult:
        start = time.perf_counter()
        settings = get_settings()
        independent = settings.tribunal_independent_retrieval
        validation_warnings: list[ValidationWarning] = WarningCollector()
        from hallucination_tribunal.tribunal import diagnostics as diag

        correlation_id = diag.new_correlation_id()
        begin_execution_logging(correlation_id)
        set_log_stage("retrieval")

        sources = await self.retrieval.retrieve(
            question, top_k=top_k, document_ids=document_ids
        )
        # E.4.6: enforce document scope on both IR paths before agents see evidence.
        # None = unrestricted; [] = authorize no documents.
        sources, leaked_witness = _filter_to_authorized_scope(sources, document_ids)
        for src in leaked_witness:
            validation_warnings.append(
                ValidationWarning(
                    code=WARNING_DOCUMENT_SCOPE_VIOLATION,
                    message=(
                        "Dropped out-of-scope witness chunk "
                        f"{src.chunk_id} from document {src.document_id}"
                    ),
                    chunk_id=src.chunk_id,
                )
            )

        retrieval_ms = round((time.perf_counter() - start) * 1000, 2)
        logger.info(
            "retrieval_complete",
            chunk_count=len(sources),
            latency_ms=retrieval_ms,
            correlation_id=correlation_id,
            logical_llm_calls=0,
            provider_attempts=0,
            provider_retries=0,
            correction_attempts=None,
            validation_warning_count=stage_warning_count("retrieval"),
            stage_status="executed",
        )
        stage_telemetry: list[StageTelemetryRecord] = [
            StageTelemetryRecord(
                stage="retrieval",
                latency_ms=retrieval_ms,
                retrieval_latency_ms=retrieval_ms,
                logical_llm_calls=0,
                provider_retries=0,
                provider_attempts=0,
                provider_sdk_retries=None,
            )
        ]
        diag.record_stage_event(
            correlation_id=correlation_id,
            stage="retrieval",
            latency_ms=retrieval_ms,
            logical_llm_calls=0,
            provider_retries=0,
            chunk_count=len(sources),
            independent_retrieval=independent,
            source_ids=[src.chunk_id for src in sources],
        )

        witness_start = time.perf_counter()
        set_log_stage("witness")
        reset_stage_llm_telemetry()
        # Citation validation warnings collected on both paths.
        witness = await generate_witness_answer(
            question,
            sources,
            document_ids=document_ids,
            collect_warnings=validation_warnings,
        )
        witness_ms = round((time.perf_counter() - witness_start) * 1000, 2)
        witness_calls = stage_llm_telemetry()
        # Empty authorized evidence returns the canonical abstention without an LLM call.
        witness_logical = 0 if not sources else int(witness_calls["logical_llm_calls"] or 0)
        if not sources:
            witness_logical = 0
        stage_telemetry.append(
            StageTelemetryRecord(
                stage="witness",
                latency_ms=witness_ms,
                retrieval_latency_ms=retrieval_ms,
                logical_llm_calls=witness_logical,
                provider_retries=0 if not sources else witness_calls["provider_retries"],
                provider_attempts=0 if not sources else witness_calls["provider_attempts"],
                provider_sdk_retries=None,
            )
        )
        log_stage_completion(
            event="witness_complete",
            stage="witness",
            telemetry=stage_telemetry[-1],
            warning_count=stage_warning_count("witness"),
            status="skipped" if not sources else "executed",
        )
        if not sources:
            log_expected_abstention(reason="empty_authorized_evidence", empty_evidence=True)
        diag.record_stage_event(
            correlation_id=correlation_id,
            stage="witness",
            latency_ms=witness_ms,
            logical_llm_calls=witness_logical,
            provider_retries=0 if not sources else witness_calls["provider_retries"],
            provider_sdk_retries=None,
        )

        claims_start = time.perf_counter()
        set_log_stage("claim_extraction")
        pure_abstention = is_pure_abstention(witness.answer_text)
        if pure_abstention:
            claims = []
            extraction_telemetry = {
                "logical_llm_calls": 0,
                "provider_retries": 0,
                "provider_attempts": 0,
                "correction_attempts": 0,
                "ok": True,
            }
            extract_claims.last_telemetry = extraction_telemetry  # type: ignore[attr-defined]
            if sources:
                log_expected_abstention(reason="pure_witness_abstention")
        else:
            reset_stage_llm_telemetry()
            claims = await extract_claims(
                witness,
                sources,
                collect_warnings=validation_warnings,
            )
            extraction_telemetry = getattr(extract_claims, "last_telemetry", {}) or {}
        if not isinstance(extraction_telemetry, dict):
            extraction_telemetry = {}
        claims_ms = round((time.perf_counter() - claims_start) * 1000, 2)
        extraction_ok = extraction_telemetry.get("ok")
        if extraction_ok is False:
            log_extraction_failure(
                correction_attempts=_observed_int(
                    extraction_telemetry.get("correction_attempts")
                )
            )
        diag.record_stage_event(
            correlation_id=correlation_id,
            stage="claim_extraction",
            latency_ms=claims_ms,
            logical_llm_calls=extraction_telemetry.get("logical_llm_calls"),
            provider_retries=extraction_telemetry.get("provider_retries"),
            correction_attempts=extraction_telemetry.get("correction_attempts"),
            claim_count=len(claims),
        )
        stage_telemetry.append(
            StageTelemetryRecord(
                stage="claim_extraction",
                latency_ms=claims_ms,
                logical_llm_calls=_observed_int(
                    extraction_telemetry.get("logical_llm_calls")
                    if isinstance(extraction_telemetry, dict)
                    else 0
                ),
                provider_retries=_observed_int(
                    extraction_telemetry.get("provider_retries")
                    if isinstance(extraction_telemetry, dict)
                    else 0
                ),
                provider_attempts=_observed_int(
                    extraction_telemetry.get("provider_attempts")
                    if isinstance(extraction_telemetry, dict)
                    else 0
                ),
                provider_sdk_retries=None,
                correction_attempts=_observed_int(
                    extraction_telemetry.get("correction_attempts")
                    if isinstance(extraction_telemetry, dict)
                    else 0
                ),
            )
        )
        log_stage_completion(
            event="claims_extracted",
            stage="claim_extraction",
            telemetry=stage_telemetry[-1],
            warning_count=stage_warning_count("claim_extraction"),
            status="skipped" if pure_abstention else "executed",
            extra={
                "claim_count": len(claims),
                "extraction_outcome": (
                    "genuine_abstention"
                    if pure_abstention
                    else (
                        "extraction_failure"
                        if extraction_telemetry.get("ok") is False
                        else "extracted"
                    )
                ),
            },
        )

        retrieval_traces: list[RetrievalTrace] = []
        if not independent:
            retrieval_traces.append(
                RetrievalTrace(
                    stage=EvidenceOrigin.WITNESS,
                    query=question,
                    method=settings.retrieval_mode,
                    candidate_count=len(sources) + len(leaked_witness),
                    retained_count=len(sources),
                    source_ids=[src.chunk_id for src in sources],
                    warnings=(
                        [WARNING_DOCUMENT_SCOPE_VIOLATION] if leaked_witness else []
                    ),
                    latency_ms=retrieval_ms,
                )
            )
        evidence_catalog = None
        prosecutor_sources: list[RetrievedSource] = []
        catalog_builder: EvidenceCatalogBuilder | None = None
        context_witness_sources = sources

        prosecutor_start = time.perf_counter()
        set_log_stage("prosecutor")
        prosecutor_retrieval_started = time.perf_counter()
        if independent:
            (
                prosecutor_sources,
                retrieval_traces,
                independent_warnings,
                catalog_builder,
                context_witness_sources,
            ) = await self._run_independent_prosecutor_retrieval(
                question=question,
                claims=claims,
                witness_sources=sources,
                document_ids=document_ids,
                top_k=top_k,
            )
            validation_warnings.extend(independent_warnings)
            prosecutor_retrieval_ms = round(
                (time.perf_counter() - prosecutor_retrieval_started) * 1000, 2
            )
            # Prosecutor may cite only evidence available in its labeled context,
            # and those IDs must also exist in the run catalog (not catalog-only).
            prosecutor_authorized = {
                src.chunk_id
                for src in [*context_witness_sources, *prosecutor_sources]
            }
            catalog_ids_pre_judge = set(catalog_builder.chunk_ids())
            reset_stage_llm_telemetry()
            objections = await generate_objections(
                claims,
                witness,
                context_witness_sources,
                prosecutor_sources=prosecutor_sources,
                allowed_chunk_ids=prosecutor_authorized & catalog_ids_pre_judge,
                catalog_chunk_ids=catalog_ids_pre_judge,
                catalog=catalog_builder.build(),
                document_ids=document_ids,
                collect_warnings=validation_warnings,
            )
        else:
            prosecutor_retrieval_ms = 0.0
            retrieval_traces.append(
                RetrievalTrace(
                    stage=EvidenceOrigin.PROSECUTOR,
                    query=question,
                    method=settings.retrieval_mode,
                    candidate_count=len(sources),
                    retained_count=len(sources),
                    source_ids=[src.chunk_id for src in sources],
                    claim_ids=[claim.claim_id for claim in claims],
                    warnings=["shared_witness_retrieval"],
                    latency_ms=0.0,
                )
            )
            reset_stage_llm_telemetry()
            objections = await generate_objections(
                claims,
                witness,
                sources,
                document_ids=document_ids,
                collect_warnings=validation_warnings,
            )
        prosecutor_calls = stage_llm_telemetry()
        prosecutor_logical = 0 if not claims else int(prosecutor_calls["logical_llm_calls"] or 0)
        prosecutor_ms = round((time.perf_counter() - prosecutor_start) * 1000, 2)
        stage_telemetry.append(
            StageTelemetryRecord(
                stage="prosecutor",
                latency_ms=prosecutor_ms,
                retrieval_latency_ms=prosecutor_retrieval_ms,
                logical_llm_calls=prosecutor_logical,
                provider_retries=0 if not claims else prosecutor_calls["provider_retries"],
                provider_attempts=0 if not claims else prosecutor_calls["provider_attempts"],
                provider_sdk_retries=None,
            )
        )
        log_stage_completion(
            event="prosecutor_complete",
            stage="prosecutor",
            telemetry=stage_telemetry[-1],
            warning_count=stage_warning_count("prosecutor"),
            status="skipped" if not claims else "executed",
            extra={"objection_count": len(objections)},
        )
        diag.record_stage_event(
            correlation_id=correlation_id,
            stage="prosecutor",
            latency_ms=prosecutor_ms,
            retrieval_latency_ms=prosecutor_retrieval_ms,
            logical_llm_calls=prosecutor_logical,
            provider_retries=0 if not claims else prosecutor_calls["provider_retries"],
            provider_sdk_retries=None,
            objection_count=len(objections),
        )

        judge_start = time.perf_counter()
        set_log_stage("judge")
        judge_retrieval_started = time.perf_counter()
        judge_retrieval_ms = 0.0
        if independent and catalog_builder is not None:
            (
                judge_sources,
                judge_traces,
                judge_warnings,
                claim_search_status,
            ) = await self._run_independent_judge_retrieval(
                question=question,
                claims=claims,
                objections=objections,
                document_ids=document_ids,
                top_k=top_k,
                builder=catalog_builder,
            )
            retrieval_traces.extend(judge_traces)
            judge_retrieval_ms = round(
                (time.perf_counter() - judge_retrieval_started) * 1000, 2
            )
            validation_warnings.extend(judge_warnings)
            evidence_catalog = catalog_builder.build()
            # Judge authorized set = evidence shown in Judge context ∩ catalog.
            # Catalog membership alone is not sufficient (no cross-agent borrow).
            judge_context_ids = {
                src.chunk_id
                for src in [
                    *context_witness_sources,
                    *prosecutor_sources,
                    *judge_sources,
                ]
            }
            catalog_ids = set(evidence_catalog.items.keys())
            reset_stage_llm_telemetry()
            judge_result = await generate_verdicts(
                claims,
                objections,
                witness,
                sources,
                judge_sources=judge_sources,
                witness_sources=context_witness_sources,
                prosecutor_sources=prosecutor_sources,
                allowed_chunk_ids=judge_context_ids & catalog_ids,
                catalog_chunk_ids=catalog_ids,
                catalog=evidence_catalog,
                document_ids=document_ids,
                claim_search_status=claim_search_status,
                collect_warnings=validation_warnings,
            )
            verdicts = list(judge_result)
            citation_state = _execution_citation_state(judge_result)
        else:
            retrieval_traces.append(
                RetrievalTrace(
                    stage=EvidenceOrigin.JUDGE,
                    query=question,
                    method=settings.retrieval_mode,
                    candidate_count=len(sources),
                    retained_count=len(sources),
                    source_ids=[src.chunk_id for src in sources],
                    claim_ids=[claim.claim_id for claim in claims],
                    warnings=["shared_witness_retrieval"],
                    latency_ms=0.0,
                )
            )
            # Flag-off V1: Judge uses shared Witness sources with cite/claim gates.
            reset_stage_llm_telemetry()
            judge_result = await generate_verdicts(
                claims,
                objections,
                witness,
                sources,
                document_ids=document_ids,
                collect_warnings=validation_warnings,
            )
            verdicts = list(judge_result)
            citation_state = _execution_citation_state(judge_result)
        judge_calls = stage_llm_telemetry()
        judge_logical = 0 if not claims else int(judge_calls["logical_llm_calls"] or 0)
        judge_ms = round((time.perf_counter() - judge_start) * 1000, 2)
        stage_telemetry.append(
            StageTelemetryRecord(
                stage="judge",
                latency_ms=judge_ms,
                retrieval_latency_ms=judge_retrieval_ms,
                logical_llm_calls=judge_logical,
                provider_retries=0 if not claims else judge_calls["provider_retries"],
                provider_attempts=0 if not claims else judge_calls["provider_attempts"],
                provider_sdk_retries=None,
            )
        )
        log_stage_completion(
            event="judge_complete",
            stage="judge",
            telemetry=stage_telemetry[-1],
            warning_count=stage_warning_count("judge"),
            status="skipped" if not claims else "executed",
            extra={"verdict_count": len(verdicts)},
        )
        diag.record_stage_event(
            correlation_id=correlation_id,
            stage="judge",
            latency_ms=judge_ms,
            retrieval_latency_ms=judge_retrieval_ms,
            logical_llm_calls=judge_logical,
            provider_retries=0 if not claims else judge_calls["provider_retries"],
            provider_sdk_retries=None,
            verdict_count=len(verdicts),
        )

        # Phase E: grounded revision with catalog (independent) or Witness sources (V1).
        revision_start = time.perf_counter()
        set_log_stage("revision")
        revise_final_answer.last_telemetry = {}  # type: ignore[attr-defined]
        final_answer = await revise_final_answer(
            witness,
            verdicts,
            claims,
            catalog=evidence_catalog,
            sources=sources,
            document_ids=document_ids,
            question=question,
            collect_warnings=validation_warnings,
            correlation_id=correlation_id,
        )
        extraction_failed = (
            not pure_abstention
            and not claims
            and isinstance(extraction_telemetry, dict)
            and extraction_telemetry.get("ok") is False
        )
        if extraction_failed:
            final_answer = CLAIM_EXTRACTION_FAILURE_ANSWER
            rewritten: list[ValidationWarning] = []
            notice_written = False
            for warning in validation_warnings:
                if warning.code in {
                    WARNING_REVISION_CONSERVATIVE_FALLBACK,
                    WARNING_REVISION_VALIDATION_FALLBACK,
                }:
                    rewritten.append(
                        warning.model_copy(
                            update={"message": CLAIM_EXTRACTION_FAILURE_NOTICE}
                        )
                    )
                    notice_written = True
                else:
                    rewritten.append(warning)
            if not notice_written:
                rewritten.append(
                    ValidationWarning(
                        code=WARNING_REVISION_CONSERVATIVE_FALLBACK,
                        message=CLAIM_EXTRACTION_FAILURE_NOTICE,
                    )
                )
            validation_warnings[:] = rewritten
            log_extraction_failure_ruling()
        revision_telemetry = getattr(revise_final_answer, "last_telemetry", {}) or {}
        revision_map = revision_telemetry if isinstance(revision_telemetry, dict) else {}
        citation_prevented_ruling = (
            not extraction_failed
            and bool(claims)
            and citation_state.rejected_required_citations is True
            and citation_state.retained_claim_linked_citations is not True
            and revision_map.get("used_fallback") is True
        )
        revision_failed_after_correction = (
            not extraction_failed
            and not citation_prevented_ruling
            and revision_map.get("used_fallback") is True
            and _observed_int(revision_map.get("correction_attempts", 0)) >= 1
            and bool(revision_map.get("authorized_chunk_ids"))
        )
        if citation_prevented_ruling:
            final_answer = JUDGE_CITATION_FAILURE_ANSWER
            _rewrite_failure_notices(
                validation_warnings, JUDGE_CITATION_FAILURE_NOTICE
            )
            log_failure_state_ruling(failure_cause="judge_citation_validation_failure")
        elif revision_failed_after_correction:
            final_answer = REVISION_VALIDATION_FAILURE_ANSWER
            _rewrite_failure_notices(
                validation_warnings, REVISION_VALIDATION_FAILURE_NOTICE
            )
            log_failure_state_ruling(failure_cause="final_revision_validation_failure")
        revision_ms = round((time.perf_counter() - revision_start) * 1000, 2)
        revision_chunk_ids = [
            str(item) for item in (revision_map.get("authorized_chunk_ids") or [])
            if isinstance(item, str)
        ]
        stage_telemetry.append(
            StageTelemetryRecord(
                stage="revision",
                latency_ms=revision_ms,
                logical_llm_calls=_observed_int(revision_map.get("logical_llm_calls", 0)),
                provider_retries=_observed_int(revision_map.get("provider_retries", 0)),
                provider_attempts=_observed_int(revision_map.get("provider_attempts", 0)),
                provider_sdk_retries=None,
                correction_attempts=_observed_int(
                    revision_map.get("correction_attempts", 0)
                ),
            )
        )
        diag.record_stage_event(
            correlation_id=correlation_id,
            stage="revision",
            latency_ms=revision_ms,
            logical_llm_calls=_observed_int(revision_map.get("logical_llm_calls", 0)),
            provider_retries=_observed_int(revision_map.get("provider_retries", 0)),
            provider_sdk_retries=None,
            correction_attempts=_observed_int(
                revision_map.get("correction_attempts", 0)
            ),
            authorized_chunk_ids=revision_chunk_ids,
        )
        revision_fallback = bool(revision_map.get("used_fallback")) or any(
            warning.code == WARNING_REVISION_CONSERVATIVE_FALLBACK
            for warning in validation_warnings
        )
        if revision_map.get("used_fallback") is True:
            revision_outcome = "conservative_fallback"
        elif any(
            warning.code == WARNING_REVISION_CORRECTION_APPLIED
            for warning in validation_warnings
        ):
            revision_outcome = "correction_applied"
        elif revision_fallback:
            revision_outcome = "conservative_fallback"
        else:
            revision_outcome = "accepted"
        generation_passes = revision_map.get("generation_passes")
        log_stage_completion(
            event="revision_complete",
            stage="revision",
            telemetry=stage_telemetry[-1],
            warning_count=stage_warning_count("revision"),
            status=(
                "skipped"
                if generation_passes == 0
                else "executed"
            ),
            extra={
                "revision_outcome": revision_outcome,
                "conservative_fallback_applied": revision_fallback,
            },
        )
        # All claim-support metrics derive from the same final gated verdicts.
        reliability = compute_reliability_score(verdicts)
        support = summarize_claim_support(claims, verdicts)
        overall = support.overall_verdict
        final_ruling_status = _final_ruling_validation_status(
            revision_map,
            extraction_failed=extraction_failed,
            citation_prevented_ruling=citation_prevented_ruling,
            revision_failed_after_correction=revision_failed_after_correction,
        )

        # Persist document_ids with identity semantics: None / [] / nonempty.
        llm_model = (
            settings.openai_model
            if settings.llm_provider == "openai"
            else settings.ollama_model
        )
        if settings.embedding_provider == "openai":
            embedding_model = settings.openai_embedding_model
        elif settings.embedding_provider == "ollama":
            embedding_model = settings.ollama_embedding_model
        else:
            embedding_model = settings.local_embedding_model
        effective_configuration = EffectiveRunConfiguration(
            method=settings.retrieval_mode,
            final_k=top_k,
            candidate_k_per_branch=DEFAULT_CANDIDATE_K_PER_BRANCH,
            document_ids=document_ids,
            llm_provider=settings.llm_provider,
            llm_model=llm_model,
            embedding_provider=settings.embedding_provider,
            embedding_model=embedding_model,
            reliability_scoring_version=RELIABILITY_SCORING_VERSION,
            overall_verdict_policy_version=OVERALL_VERDICT_POLICY_VERSION,
            independent_retrieval=independent,
        )
        result = TribunalResult(
            question=question,
            final_answer=final_answer,
            overall_verdict=overall,
            reliability_score=reliability,
            retrieved_sources=sources,
            witness_answer=witness,
            claims=claims,
            prosecutor_objections=objections,
            judge_verdicts=verdicts,
            retrieval_traces=retrieval_traces,
            evidence_catalog=evidence_catalog,
            validation_warnings=validation_warnings,
            effective_configuration=effective_configuration,
            reliability_scoring_version=RELIABILITY_SCORING_VERSION,
            overall_verdict_policy_version=OVERALL_VERDICT_POLICY_VERSION,
            verdict_distribution=support.verdict_distribution,
            unverified_share=support.unverified_share,
            material_contradictions=support.material_contradictions,
            material_contradiction_count=support.material_contradiction_count,
            final_ruling_validation_status=final_ruling_status,
            revision_evidence_chunk_ids=revision_chunk_ids,
            stage_telemetry=stage_telemetry,
        )

        await self.db.save_tribunal_result(result)
        bind_tribunal_result_id(result.tribunal_result_id)
        logger.info(
            "tribunal_complete",
            tribunal_result_id=result.tribunal_result_id,
            correlation_id=correlation_id,
            reliability_score=str(reliability),
            overall_verdict=verdict_label(overall),
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
            independent_retrieval=independent,
            logical_llm_calls=sum(
                item.logical_llm_calls or 0 for item in stage_telemetry
            ),
            provider_attempts=sum(
                item.provider_attempts or 0 for item in stage_telemetry
            ),
            provider_retries=sum(
                item.provider_retries or 0 for item in stage_telemetry
            ),
            correction_attempts=sum(
                item.correction_attempts or 0 for item in stage_telemetry
            ),
            validation_warning_count=len(validation_warnings),
            revision_outcome=revision_outcome,
            conservative_fallback_applied=revision_fallback,
            extraction_outcome=(
                "genuine_abstention"
                if pure_abstention
                else (
                    "extraction_failure"
                    if extraction_telemetry.get("ok") is False
                    else "extracted"
                )
            ),
        )
        return result

    async def _run_independent_prosecutor_retrieval(
        self,
        *,
        question: str,
        claims: list[Claim],
        witness_sources: list[RetrievedSource],
        document_ids: list[str] | None,
        top_k: int,
    ) -> tuple[
        list[RetrievedSource],
        list[RetrievalTrace],
        list[ValidationWarning],
        EvidenceCatalogBuilder,
        list[RetrievedSource],
    ]:
        builder = EvidenceCatalogBuilder()
        warnings: list[ValidationWarning] = WarningCollector()
        method = get_settings().retrieval_mode
        score_type = _score_type_for_method(method)

        scoped_witness, leaked_witness = _filter_to_authorized_scope(
            witness_sources, document_ids
        )
        for src in leaked_witness:
            warnings.append(
                ValidationWarning(
                    code=WARNING_DOCUMENT_SCOPE_VIOLATION,
                    message=(
                        "Dropped out-of-scope witness chunk "
                        f"{src.chunk_id} from document {src.document_id}"
                    ),
                    chunk_id=src.chunk_id,
                )
            )

        accepted_witness = _merge_sources_isolating_conflicts(
            builder,
            scoped_witness,
            origin=EvidenceOrigin.WITNESS,
            query_id="witness-initial",
            score_type=score_type,
            warnings=warnings,
        )

        traces: list[RetrievalTrace] = [
            RetrievalTrace(
                stage=EvidenceOrigin.WITNESS,
                query=question,
                method=method,
                # candidate_count: rows returned by retrieve before orchestrator filters.
                candidate_count=len(witness_sources),
                # retained_count: accepted after scope filter + catalog conflict rejection.
                retained_count=len(accepted_witness),
                source_ids=[src.chunk_id for src in accepted_witness],
                warnings=(
                    [WARNING_DOCUMENT_SCOPE_VIOLATION] if leaked_witness else []
                )
                + (
                    [WARNING_EVIDENCE_CATALOG_CONFLICT]
                    if len(accepted_witness) < len(scoped_witness)
                    else []
                ),
            )
        ]
        prosecutor_sources_by_id: dict[str, RetrievedSource] = {}

        if not claims:
            traces.append(
                RetrievalTrace(
                    stage=EvidenceOrigin.PROSECUTOR,
                    query=question,
                    method=method,
                    candidate_count=0,
                    retained_count=0,
                    source_ids=[],
                    warnings=["skipped_no_claims"],
                    latency_ms=0.0,
                )
            )
            return [], traces, warnings, builder, accepted_witness

        per_claim = claims[:MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL]
        overflow = claims[MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL:]

        for claim in per_claim:
            await self._prosecutor_retrieve_once(
                question=question,
                claims_for_query=[claim],
                claim_ids=[claim.claim_id],
                document_ids=document_ids,
                top_k=top_k,
                query_id=f"prosecutor-claim-{claim.claim_id}",
                builder=builder,
                traces=traces,
                warnings=warnings,
                prosecutor_sources_by_id=prosecutor_sources_by_id,
                overflow_batch=False,
            )

        for batch_index, batch in enumerate(_split_overflow_batches(overflow)):
            claim_ids = [claim.claim_id for claim in batch]
            await self._prosecutor_retrieve_once(
                question=question,
                claims_for_query=batch,
                claim_ids=claim_ids,
                document_ids=document_ids,
                top_k=top_k,
                query_id=f"prosecutor-overflow-batch-{batch_index}",
                builder=builder,
                traces=traces,
                warnings=warnings,
                prosecutor_sources_by_id=prosecutor_sources_by_id,
                overflow_batch=True,
            )

        return (
            list(prosecutor_sources_by_id.values()),
            traces,
            warnings,
            builder,
            accepted_witness,
        )

    async def _run_independent_judge_retrieval(
        self,
        *,
        question: str,
        claims: list[Claim],
        objections: list[ProsecutorObjection],
        document_ids: list[str] | None,
        top_k: int,
        builder: EvidenceCatalogBuilder,
    ) -> tuple[
        list[RetrievedSource],
        list[RetrievalTrace],
        list[ValidationWarning],
        dict[str, ClaimSearchStatus],
    ]:
        traces: list[RetrievalTrace] = []
        warnings: list[ValidationWarning] = WarningCollector()
        judge_sources_by_id: dict[str, RetrievedSource] = {}
        claim_search_status: dict[str, ClaimSearchStatus] = {
            claim.claim_id: ClaimSearchStatus.EMPTY for claim in claims
        }
        if not claims:
            traces.append(
                RetrievalTrace(
                    stage=EvidenceOrigin.JUDGE,
                    query=question,
                    method=get_settings().retrieval_mode,
                    candidate_count=0,
                    retained_count=0,
                    source_ids=[],
                    warnings=["skipped_no_claims"],
                    latency_ms=0.0,
                )
            )
            return [], traces, warnings, claim_search_status

        objections_by_claim: dict[str, list[ProsecutorObjection]] = {
            claim.claim_id: [] for claim in claims
        }
        for objection in objections:
            if objection.claim_id in objections_by_claim:
                objections_by_claim[objection.claim_id].append(objection)

        per_claim = claims[:MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL]
        overflow = claims[MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL:]

        for claim in per_claim:
            await self._judge_retrieve_once(
                question=question,
                claims_for_query=[claim],
                claim_ids=[claim.claim_id],
                objections_for_query=objections_by_claim.get(claim.claim_id, []),
                document_ids=document_ids,
                top_k=top_k,
                query_id=f"judge-claim-{claim.claim_id}",
                builder=builder,
                traces=traces,
                warnings=warnings,
                judge_sources_by_id=judge_sources_by_id,
                claim_search_status=claim_search_status,
                overflow_batch=False,
            )

        for batch_index, batch in enumerate(_split_overflow_batches(overflow)):
            claim_ids = [claim.claim_id for claim in batch]
            batch_objections: list[ProsecutorObjection] = []
            for claim in batch:
                batch_objections.extend(objections_by_claim.get(claim.claim_id, []))
            await self._judge_retrieve_once(
                question=question,
                claims_for_query=batch,
                claim_ids=claim_ids,
                objections_for_query=batch_objections,
                document_ids=document_ids,
                top_k=top_k,
                query_id=f"judge-overflow-batch-{batch_index}",
                builder=builder,
                traces=traces,
                warnings=warnings,
                judge_sources_by_id=judge_sources_by_id,
                claim_search_status=claim_search_status,
                overflow_batch=True,
            )

        return (
            list(judge_sources_by_id.values()),
            traces,
            warnings,
            claim_search_status,
        )

    async def _judge_retrieve_once(
        self,
        *,
        question: str,
        claims_for_query: list[Claim],
        claim_ids: list[str],
        objections_for_query: list[ProsecutorObjection],
        document_ids: list[str] | None,
        top_k: int,
        query_id: str,
        builder: EvidenceCatalogBuilder,
        traces: list[RetrievalTrace],
        warnings: list[ValidationWarning],
        judge_sources_by_id: dict[str, RetrievedSource],
        claim_search_status: dict[str, ClaimSearchStatus],
        overflow_batch: bool,
    ) -> None:
        query = build_judge_query(question, claims_for_query, objections_for_query)
        method = get_settings().retrieval_mode
        final_k = top_k if top_k else DEFAULT_FINAL_K
        candidate_k = max(final_k * 2, DEFAULT_CANDIDATE_K_PER_BRANCH)
        started = time.perf_counter()
        trace_warnings: list[str] = []
        raw_sources: list[RetrievedSource] = []
        retained: list[RetrievedSource] = []

        try:
            raw_sources = await self.retrieval.retrieve(
                query,
                document_ids=document_ids,
                method=method,
                final_k=final_k,
                candidate_k_per_branch=candidate_k,
            )
            retained, leaked = _filter_to_authorized_scope(raw_sources, document_ids)
            if leaked:
                trace_warnings.append(WARNING_DOCUMENT_SCOPE_VIOLATION)
                for src in leaked:
                    warnings.append(
                        ValidationWarning(
                            code=WARNING_DOCUMENT_SCOPE_VIOLATION,
                            message=(
                                "Dropped out-of-scope judge chunk "
                                f"{src.chunk_id} from document {src.document_id}"
                            ),
                            chunk_id=src.chunk_id,
                            claim_id=claim_ids[0] if len(claim_ids) == 1 else None,
                        )
                    )
        except OPERATIONAL_RETRIEVAL_ERRORS as exc:
            logger.warning(
                "judge_retrieval_failed",
                query_id=query_id,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            code = (
                WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE
                if overflow_batch
                else WARNING_RETRIEVAL_FAILED
            )
            message = f"Judge retrieval failed for {query_id}: {type(exc).__name__}"
            trace_warnings.append(code)
            for claim_id in claim_ids:
                claim_search_status[claim_id] = ClaimSearchStatus.FAILED
                warnings.append(
                    ValidationWarning(
                        code=code,
                        message=message,
                        claim_id=claim_id,
                    )
                )
            traces.append(
                RetrievalTrace(
                    stage=EvidenceOrigin.JUDGE,
                    query=query,
                    method=method,
                    candidate_count=0,
                    retained_count=0,
                    source_ids=[],
                    claim_id=claim_ids[0] if len(claim_ids) == 1 else None,
                    claim_ids=list(claim_ids),
                    warnings=trace_warnings,
                    latency_ms=round((time.perf_counter() - started) * 1000, 2),
                )
            )
            return

        if not retained:
            code = (
                WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE
                if overflow_batch
                else WARNING_EMPTY_RETRIEVAL
            )
            if overflow_batch:
                message = (
                    "Overflow batch judge retrieval retained no evidence for "
                    f"claims {claim_ids}"
                )
            else:
                message = (
                    "Judge retrieval retained no evidence for "
                    f"claim {claim_ids[0] if claim_ids else query_id}"
                )
            trace_warnings.append(code)
            for claim_id in claim_ids:
                claim_search_status[claim_id] = ClaimSearchStatus.EMPTY
                warnings.append(
                    ValidationWarning(
                        code=code,
                        message=message,
                        claim_id=claim_id,
                    )
                )

        accepted = _merge_sources_isolating_conflicts(
            builder,
            retained,
            origin=EvidenceOrigin.JUDGE,
            query_id=query_id,
            score_type=_score_type_for_method(method),
            warnings=warnings,
            claim_ids=claim_ids,
        )
        if len(accepted) < len(retained):
            trace_warnings.append(WARNING_EVIDENCE_CATALOG_CONFLICT)

        for src in accepted:
            judge_sources_by_id.setdefault(src.chunk_id, src)

        if accepted:
            if overflow_batch:
                # Mechanical retain is not per-claim semantic adequacy (O6).
                for claim_id in claim_ids:
                    claim_search_status[claim_id] = ClaimSearchStatus.OVERFLOW_UNVERIFIED
                trace_warnings.append(WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED)
                for claim_id in claim_ids:
                    warnings.append(
                        ValidationWarning(
                            code=WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED,
                            message=(
                                "Overflow batch judge retrieval retained evidence for "
                                f"{query_id}; claim {claim_id} is not marked adequately "
                                "searched until evidence-based assessment with valid cites"
                            ),
                            claim_id=claim_id,
                        )
                    )
            else:
                for claim_id in claim_ids:
                    claim_search_status[claim_id] = ClaimSearchStatus.ADEQUATE

        traces.append(
            RetrievalTrace(
                stage=EvidenceOrigin.JUDGE,
                query=query,
                method=method,
                candidate_count=len(raw_sources),
                retained_count=len(accepted),
                source_ids=[src.chunk_id for src in accepted],
                claim_id=claim_ids[0] if len(claim_ids) == 1 else None,
                claim_ids=list(claim_ids),
                warnings=trace_warnings,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        )

    async def _prosecutor_retrieve_once(
        self,
        *,
        question: str,
        claims_for_query: list[Claim],
        claim_ids: list[str],
        document_ids: list[str] | None,
        top_k: int,
        query_id: str,
        builder: EvidenceCatalogBuilder,
        traces: list[RetrievalTrace],
        warnings: list[ValidationWarning],
        prosecutor_sources_by_id: dict[str, RetrievedSource],
        overflow_batch: bool,
    ) -> None:
        query = build_prosecutor_query(question, claims_for_query)
        method = get_settings().retrieval_mode
        final_k = top_k if top_k else DEFAULT_FINAL_K
        candidate_k = max(final_k * 2, DEFAULT_CANDIDATE_K_PER_BRANCH)
        started = time.perf_counter()
        trace_warnings: list[str] = []
        raw_sources: list[RetrievedSource] = []
        retained: list[RetrievedSource] = []

        try:
            raw_sources = await self.retrieval.retrieve(
                query,
                document_ids=document_ids,
                method=method,
                final_k=final_k,
                candidate_k_per_branch=candidate_k,
            )
            retained, leaked = _filter_to_authorized_scope(raw_sources, document_ids)
            if leaked:
                trace_warnings.append(WARNING_DOCUMENT_SCOPE_VIOLATION)
                for src in leaked:
                    warnings.append(
                        ValidationWarning(
                            code=WARNING_DOCUMENT_SCOPE_VIOLATION,
                            message=(
                                "Dropped out-of-scope prosecutor chunk "
                                f"{src.chunk_id} from document {src.document_id}"
                            ),
                            chunk_id=src.chunk_id,
                            claim_id=claim_ids[0] if len(claim_ids) == 1 else None,
                        )
                    )
        except OPERATIONAL_RETRIEVAL_ERRORS as exc:
            logger.warning(
                "prosecutor_retrieval_failed",
                query_id=query_id,
                error_type=type(exc).__name__,
                error=str(exc),
            )
            code = (
                WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE
                if overflow_batch
                else WARNING_RETRIEVAL_FAILED
            )
            message = (
                f"Prosecutor retrieval failed for {query_id}: {type(exc).__name__}"
            )
            trace_warnings.append(code)
            for claim_id in claim_ids:
                warnings.append(
                    ValidationWarning(
                        code=code,
                        message=message,
                        claim_id=claim_id,
                    )
                )
            traces.append(
                RetrievalTrace(
                    stage=EvidenceOrigin.PROSECUTOR,
                    query=query,
                    method=method,
                    candidate_count=0,
                    retained_count=0,
                    source_ids=[],
                    claim_id=claim_ids[0] if len(claim_ids) == 1 else None,
                    claim_ids=list(claim_ids),
                    warnings=trace_warnings,
                    latency_ms=round((time.perf_counter() - started) * 1000, 2),
                )
            )
            return

        if not retained:
            code = (
                WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE
                if overflow_batch
                else WARNING_EMPTY_RETRIEVAL
            )
            if overflow_batch:
                message = (
                    "Overflow batch prosecutor retrieval retained no evidence for "
                    f"claims {claim_ids}"
                )
            else:
                message = (
                    "Prosecutor retrieval retained no evidence for "
                    f"claim {claim_ids[0] if claim_ids else query_id}"
                )
            trace_warnings.append(code)
            for claim_id in claim_ids:
                warnings.append(
                    ValidationWarning(
                        code=code,
                        message=message,
                        claim_id=claim_id,
                    )
                )

        accepted = _merge_sources_isolating_conflicts(
            builder,
            retained,
            origin=EvidenceOrigin.PROSECUTOR,
            query_id=query_id,
            score_type=_score_type_for_method(method),
            warnings=warnings,
            claim_ids=claim_ids,
        )
        if len(accepted) < len(retained):
            trace_warnings.append(WARNING_EVIDENCE_CATALOG_CONFLICT)

        for src in accepted:
            prosecutor_sources_by_id.setdefault(src.chunk_id, src)

        # Overflow batches that return some evidence still do not prove per-claim
        # semantic adequacy; Phase C owns final NEE classification.
        if overflow_batch and accepted:
            trace_warnings.append(WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED)
            for claim_id in claim_ids:
                warnings.append(
                    ValidationWarning(
                        code=WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED,
                        message=(
                            "Overflow batch retained evidence for query "
                            f"{query_id}, but semantic adequacy for claim "
                            f"{claim_id} remains unverified until Judge evaluation"
                        ),
                        claim_id=claim_id,
                    )
                )

        traces.append(
            RetrievalTrace(
                stage=EvidenceOrigin.PROSECUTOR,
                query=query,
                method=method,
                candidate_count=len(raw_sources),
                retained_count=len(accepted),
                source_ids=[src.chunk_id for src in accepted],
                claim_id=claim_ids[0] if len(claim_ids) == 1 else None,
                claim_ids=list(claim_ids),
                warnings=trace_warnings,
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )
        )
