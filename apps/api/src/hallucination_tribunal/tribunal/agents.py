"""Tribunal agent stages."""

import json
from typing import Any
from uuid import uuid4

import httpx
from pydantic import ValidationError

from hallucination_tribunal.core.logging import get_logger
from hallucination_tribunal.core.providers.ollama_llm import get_llm_provider
from hallucination_tribunal.constants.tribunal import (
    WARNING_DUPLICATE_VERDICT,
    WARNING_JUDGE_LLM_FAILED,
    WARNING_JUDGE_MALFORMED_VERDICT,
    WARNING_MISSING_VERDICT,
    WARNING_UNKNOWN_CHUNK_ID,
    WARNING_UNKNOWN_CLAIM_ID,
)
from hallucination_tribunal.models.domain import (
    Citation,
    Claim,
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
from hallucination_tribunal.tribunal.verdict_semantics import (
    ClaimSearchStatus,
    apply_mechanical_verdict_gates,
    nee_fallback_verdict,
)

logger = get_logger(__name__)


def _operational_llm_error_types() -> tuple[type[BaseException], ...]:
    """Expected Judge LLM transport/provider failures (not programming bugs)."""
    errors: list[type[BaseException]] = [
        TimeoutError,
        ConnectionError,
        OSError,
        RuntimeError,
        httpx.TimeoutException,
        httpx.TransportError,
        httpx.HTTPError,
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
        return await llm.generate_structured(system, retry_content, schema)


async def generate_witness_answer(
    question: str,
    sources: list[RetrievedSource],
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
    citations = [
        Citation(
            document_name=c.get("document_name", ""),
            page_number=c.get("page_number"),
            section_title=c.get("section_title"),
            chunk_id=c.get("chunk_id"),
        )
        for c in data.get("citations", [])
    ]
    return WitnessAnswer(
        answer_text=data.get("answer_text", ""),
        citations=citations,
        uncertainty_notes=data.get("uncertainty_notes"),
    )


async def extract_claims(
    witness: WitnessAnswer,
    sources: list[RetrievedSource],
) -> list[Claim]:
    context = format_context(sources)
    user_content = (
        f"Witness Answer:\n{witness.answer_text}\n\n"
        f"Retrieved Evidence:\n{context}"
    )
    schema = load_prompt("claim_extraction")["output_schema"]
    data = await _call_llm_with_retry("claim_extraction", user_content, schema)

    claims: list[Claim] = []
    for item in data.get("claims") or []:
        claims.append(
            Claim.model_validate(
                {
                    "claim_id": str(uuid4()),
                    "claim_text": item.get("claim_text", ""),
                    "claim_type": item.get("claim_type", "factual"),
                    "cited_sources": item.get("cited_sources"),
                    "extracted_from_sentence": item.get("extracted_from_sentence", ""),
                }
            )
        )
    return claims


async def generate_objections(
    claims: list[Claim],
    witness: WitnessAnswer,
    sources: list[RetrievedSource],
    *,
    prosecutor_sources: list[RetrievedSource] | None = None,
    allowed_chunk_ids: set[str] | None = None,
    collect_warnings: list[ValidationWarning] | None = None,
) -> list[ProsecutorObjection]:
    """Generate Prosecutor objections.

    When ``prosecutor_sources`` is provided (independent retrieval), evidence is
    labeled by origin. Unknown claim/chunk IDs are dropped with warnings rather
    than silently remapped into fabricated support.
    """
    if not claims:
        return []

    if prosecutor_sources is not None:
        context = format_prosecutor_context(
            witness_sources=sources,
            prosecutor_sources=prosecutor_sources,
        )
        evidence_chunk_ids = {
            src.chunk_id for src in [*sources, *prosecutor_sources]
        }
    else:
        context = format_context(sources)
        evidence_chunk_ids = {src.chunk_id for src in sources}

    if allowed_chunk_ids is not None:
        evidence_chunk_ids = set(allowed_chunk_ids)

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
        logger.warning("prosecutor_llm_failed", error=str(exc))
        if collect_warnings is not None:
            collect_warnings.append(
                ValidationWarning(
                    code="PROSECUTOR_LLM_FAILED",
                    message=f"Prosecutor LLM failed after retry: {exc}",
                )
            )
        return []

    claim_ids = {c.claim_id for c in claims}
    objections: list[ProsecutorObjection] = []
    default_claim_id = claims[0].claim_id

    for item in data.get("objections") or []:
        if independent and not isinstance(item, dict):
            if collect_warnings is not None:
                collect_warnings.append(
                    ValidationWarning(
                        code="PROSECUTOR_MALFORMED_OBJECTION",
                        message="Skipped non-object prosecutor objection entry",
                    )
                )
            continue

        if not isinstance(item, dict):
            continue

        claim_id = item.get("claim_id") or ""
        if independent:
            if claim_id not in claim_ids:
                if collect_warnings is not None:
                    collect_warnings.append(
                        ValidationWarning(
                            code=WARNING_UNKNOWN_CLAIM_ID,
                            message=(
                                f"Dropped objection with unknown claim_id={claim_id!r}"
                            ),
                            claim_id=claim_id or None,
                        )
                    )
                continue
            raw_sources = item.get("contradicted_by_sources")
            if raw_sources is None:
                filtered_sources: list[Any] = []
            elif not isinstance(raw_sources, list):
                filtered_sources = []
                if collect_warnings is not None:
                    collect_warnings.append(
                        ValidationWarning(
                            code="PROSECUTOR_MALFORMED_OBJECTION",
                            message="contradicted_by_sources was not a list; coerced to []",
                            claim_id=claim_id,
                        )
                    )
            else:
                filtered_sources = []
                for source_id in raw_sources:
                    if not isinstance(source_id, str):
                        continue
                    if source_id in evidence_chunk_ids:
                        filtered_sources.append(source_id)
                    elif collect_warnings is not None:
                        collect_warnings.append(
                            ValidationWarning(
                                code=WARNING_UNKNOWN_CHUNK_ID,
                                message=(
                                    "Dropped contradicted_by_sources entry not present "
                                    f"in authorized evidence: {source_id!r}"
                                ),
                                claim_id=claim_id,
                                chunk_id=source_id,
                            )
                        )
        else:
            # V1 path: preserve legacy claim_id fallback and source coercion.
            claim_id = claim_id or default_claim_id
            filtered_sources = item.get("contradicted_by_sources")

        objections.append(
            ProsecutorObjection.model_validate(
                {
                    "objection_id": str(uuid4()),
                    "claim_id": claim_id,
                    "objection_type": item.get("objection_type", "unsupported"),
                    "explanation": item.get("explanation", ""),
                    "missing_evidence": item.get("missing_evidence"),
                    "contradicted_by_sources": filtered_sources,
                }
            )
        )
    return objections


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
    claim_search_status: dict[str, ClaimSearchStatus] | None = None,
    collect_warnings: list[ValidationWarning] | None = None,
) -> list[JudgeVerdict]:
    """Generate Judge verdicts.

    Independent path (``judge_sources`` provided): labeled multi-agent evidence,
    no silent claim-ID remap, one verdict per claim, D2 mechanical gates.
    V1 path preserves legacy claim-ID fallback behavior.
    """
    if not claims:
        return []

    independent = judge_sources is not None
    if independent:
        context = format_judge_context(
            witness_sources=witness_sources if witness_sources is not None else sources,
            prosecutor_sources=prosecutor_sources or [],
            judge_sources=judge_sources or [],
        )
        # None = derive from provided sources; explicit empty set = no authorized IDs.
        if allowed_chunk_ids is not None:
            evidence_chunk_ids = set(allowed_chunk_ids)
        else:
            evidence_chunk_ids = {
                src.chunk_id
                for src in [
                    *(witness_sources or []),
                    *(prosecutor_sources or []),
                    *(judge_sources or []),
                ]
            }
    else:
        context = format_context(sources)
        evidence_chunk_ids = {src.chunk_id for src in sources}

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
        if not independent:
            raise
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
        return [
            nee_fallback_verdict(
                claim.claim_id,
                "Judge LLM failed after retry; Not Enough Evidence.",
            )
            for claim in claims
        ]

    claim_ids = [c.claim_id for c in claims]
    claim_id_set = set(claim_ids)

    if not independent:
        # V1 path: preserve legacy ordered append + claim_id fallback remap.
        verdicts: list[JudgeVerdict] = []
        for item in data.get("verdicts") or []:
            if not isinstance(item, dict):
                continue
            claim_id = item.get("claim_id") or ""
            if claim_id not in claim_id_set and claims:
                claim_id = claims[len(verdicts) % len(claims)].claim_id
            try:
                verdict_label = Verdict(
                    item.get("verdict", Verdict.NOT_ENOUGH_EVIDENCE.value)
                )
            except ValueError:
                verdict_label = Verdict.NOT_ENOUGH_EVIDENCE
            verdicts.append(
                JudgeVerdict.model_validate(
                    {
                        "claim_id": claim_id,
                        "verdict": verdict_label,
                        "confidence": float(item.get("confidence", 0.5)),
                        "explanation": item.get("explanation", ""),
                        "supporting_sources": item.get("supporting_sources"),
                        "recommended_revision": item.get("recommended_revision"),
                    }
                )
            )
        return verdicts

    # Independent path: no silent remap; exactly one verdict per claim + D2 gates.
    parsed_by_claim: dict[str, JudgeVerdict] = {}
    relevance_by_claim: dict[str, str | None] = {}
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

        claim_id = item.get("claim_id") or ""
        if claim_id not in claim_id_set:
            if collect_warnings is not None:
                collect_warnings.append(
                    ValidationWarning(
                        code=WARNING_UNKNOWN_CLAIM_ID,
                        message=f"Dropped verdict with unknown claim_id={claim_id!r}",
                        claim_id=claim_id or None,
                    )
                )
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

        relevance_by_claim[claim_id] = item.get("relevance")
        parsed_by_claim[claim_id] = JudgeVerdict.model_validate(
            {
                "claim_id": claim_id,
                "verdict": verdict_label,
                "confidence": confidence,
                "explanation": item.get("explanation", ""),
                "supporting_sources": item.get("supporting_sources"),
                "recommended_revision": item.get("recommended_revision"),
            }
        )

    status_map = claim_search_status or {}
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
        status = status_map.get(claim.claim_id, ClaimSearchStatus.EMPTY)
        ordered.append(
            apply_mechanical_verdict_gates(
                verdict,
                search_status=status,
                allowed_chunk_ids=evidence_chunk_ids,
                relevance=relevance_by_claim.get(claim.claim_id),
                warnings=collect_warnings,
            )
        )
    return ordered


async def revise_final_answer(
    witness: WitnessAnswer,
    verdicts: list[JudgeVerdict],
    claims: list[Claim],
) -> str:
    claims_text = json.dumps([c.model_dump() for c in claims], indent=2)
    verdicts_text = json.dumps(
        [v.model_dump(mode="json") for v in verdicts], indent=2
    )
    user_content = (
        f"Original Witness Answer:\n{witness.answer_text}\n\n"
        f"Claims:\n{claims_text}\n\n"
        f"Judge Verdicts:\n{verdicts_text}"
    )
    schema = load_prompt("final_revision")["output_schema"]
    data = await _call_llm_with_retry("final_revision", user_content, schema)
    return data.get("final_answer", witness.answer_text)
