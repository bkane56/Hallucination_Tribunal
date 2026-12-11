"""Tribunal orchestration pipeline."""

from __future__ import annotations

import time
from collections.abc import Sequence

import httpx

from hallucination_tribunal.constants.tribunal import (
    DEFAULT_CANDIDATE_K_PER_BRANCH,
    DEFAULT_FINAL_K,
    MAX_BATCH_RETRIEVAL_QUERIES,
    MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL,
    WARNING_DOCUMENT_SCOPE_VIOLATION,
    WARNING_EMPTY_RETRIEVAL,
    WARNING_EVIDENCE_CATALOG_CONFLICT,
    WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE,
    WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED,
    WARNING_RETRIEVAL_FAILED,
)
from hallucination_tribunal.core.config import get_settings
from hallucination_tribunal.core.db import get_database
from hallucination_tribunal.core.logging import get_logger
from hallucination_tribunal.models.domain import (
    Claim,
    EvidenceOrigin,
    ProsecutorObjection,
    RetrievedSource,
    RetrievalTrace,
    ScoreType,
    TribunalResult,
    ValidationWarning,
)
from hallucination_tribunal.retrieval.service import RetrievalService
from hallucination_tribunal.tribunal.agents import (
    extract_claims,
    generate_objections,
    generate_verdicts,
    generate_witness_answer,
    revise_final_answer,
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
    compute_overall_verdict,
    compute_reliability_score,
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
    """Return (in_scope, out_of_scope) sources for the authorized document filter."""
    if not document_ids:
        return sources, []
    allowed = set(document_ids)
    in_scope = [src for src in sources if src.document_id in allowed]
    out_of_scope = [src for src in sources if src.document_id not in allowed]
    return in_scope, out_of_scope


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
        validation_warnings: list[ValidationWarning] = []

        sources = await self.retrieval.retrieve(
            question, top_k=top_k, document_ids=document_ids
        )
        # Independent path: enforce document scope before any agent sees Witness evidence.
        # Flag-off V1 leaves retrieve results unchanged (existing V1 scope limitation).
        if independent:
            sources, leaked_witness = _filter_to_authorized_scope(
                sources, document_ids
            )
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

        logger.info(
            "retrieval_complete",
            chunk_count=len(sources),
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )

        witness_start = time.perf_counter()
        if independent:
            # Wire Witness citations into the run-level warning collector.
            # Scope: Witness-authorized chunks + optional document_ids (no catalog yet).
            witness = await generate_witness_answer(
                question,
                sources,
                document_ids=document_ids,
                collect_warnings=validation_warnings,
            )
        else:
            witness = await generate_witness_answer(question, sources)
        logger.info(
            "witness_complete",
            latency_ms=round((time.perf_counter() - witness_start) * 1000, 2),
        )

        claims_start = time.perf_counter()
        claims = await extract_claims(witness, sources)
        logger.info(
            "claims_extracted",
            claim_count=len(claims),
            latency_ms=round((time.perf_counter() - claims_start) * 1000, 2),
        )

        retrieval_traces: list[RetrievalTrace] = []
        evidence_catalog = None
        prosecutor_sources: list[RetrievedSource] = []
        catalog_builder: EvidenceCatalogBuilder | None = None
        context_witness_sources = sources

        prosecutor_start = time.perf_counter()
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
            # Prosecutor may cite only evidence available in its labeled context,
            # and those IDs must also exist in the run catalog (not catalog-only).
            prosecutor_authorized = {
                src.chunk_id
                for src in [*context_witness_sources, *prosecutor_sources]
            }
            catalog_ids_pre_judge = set(catalog_builder.chunk_ids())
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
            objections = await generate_objections(claims, witness, sources)
        logger.info(
            "prosecutor_complete",
            objection_count=len(objections),
            latency_ms=round((time.perf_counter() - prosecutor_start) * 1000, 2),
        )

        judge_start = time.perf_counter()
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
            verdicts = await generate_verdicts(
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
        else:
            # Flag-off V1: Judge uses shared Witness sources only.
            verdicts = await generate_verdicts(claims, objections, witness, sources)
        logger.info(
            "judge_complete",
            verdict_count=len(verdicts),
            latency_ms=round((time.perf_counter() - judge_start) * 1000, 2),
        )

        # Phase E: grounded revision with catalog (independent) or Witness sources (V1).
        final_answer = await revise_final_answer(
            witness,
            verdicts,
            claims,
            catalog=evidence_catalog,
            sources=sources,
            document_ids=document_ids,
            collect_warnings=validation_warnings,
        )
        reliability = compute_reliability_score(verdicts)
        overall = compute_overall_verdict(verdicts)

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
        )

        await self.db.save_tribunal_result(result)
        logger.info(
            "tribunal_complete",
            tribunal_result_id=result.tribunal_result_id,
            reliability_score=str(reliability),
            overall_verdict=str(overall),
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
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
        warnings: list[ValidationWarning] = []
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
        warnings: list[ValidationWarning] = []
        judge_sources_by_id: dict[str, RetrievedSource] = {}
        claim_search_status: dict[str, ClaimSearchStatus] = {
            claim.claim_id: ClaimSearchStatus.EMPTY for claim in claims
        }
        if not claims:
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
