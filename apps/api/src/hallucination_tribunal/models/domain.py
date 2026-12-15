"""Domain models for The Hallucination Tribunal."""

from datetime import datetime
from enum import Enum
from typing import Annotated, Any
from uuid import uuid4

from pydantic import BaseModel, BeforeValidator, Field

from hallucination_tribunal.models.coercion import LlmStrList, coerce_null_to_list


class DocumentStatus(str, Enum):
    PENDING = "pending"
    INDEXED = "indexed"
    ERROR = "error"


class Verdict(str, Enum):
    SUPPORTED = "Supported"
    PARTIALLY_SUPPORTED = "Partially Supported"
    UNSUPPORTED = "Unsupported"
    CONTRADICTED = "Contradicted"
    NOT_ENOUGH_EVIDENCE = "Not Enough Evidence"


def verdict_label(value: Verdict | str) -> str:
    """Canonical stored label: the enum value (not ``str(Verdict.X)``), or the string."""
    return value.value if isinstance(value, Verdict) else str(value)


VERDICT_SCORES: dict[Verdict, float] = {
    Verdict.SUPPORTED: 1.0,
    Verdict.PARTIALLY_SUPPORTED: 0.6,
    Verdict.NOT_ENOUGH_EVIDENCE: 0.4,
    Verdict.UNSUPPORTED: 0.0,
    Verdict.CONTRADICTED: 0.0,
}


class Document(BaseModel):
    document_id: str = Field(default_factory=lambda: str(uuid4()))
    filename: str
    file_type: str
    original_path: str
    text_hash: str = ""
    chunk_count: int = 0
    status: DocumentStatus = DocumentStatus.PENDING
    error_message: str | None = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class Chunk(BaseModel):
    chunk_id: str = Field(default_factory=lambda: str(uuid4()))
    document_id: str
    chunk_index: int
    text: str
    token_count: int = 0
    embedding_id: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    source_page: int | None = None
    source_section: str | None = None


class RetrievedSource(BaseModel):
    chunk_id: str
    document_id: str
    filename: str
    page_number: int | None = None
    section_title: str | None = None
    text: str
    similarity_score: float


class Citation(BaseModel):
    document_name: str
    page_number: int | None = None
    section_title: str | None = None
    chunk_id: str | None = None


class WitnessAnswer(BaseModel):
    answer_text: str
    citations: Annotated[list[Citation], BeforeValidator(coerce_null_to_list)] = Field(
        default_factory=list
    )
    uncertainty_notes: str | None = None


class Claim(BaseModel):
    claim_id: str = Field(default_factory=lambda: str(uuid4()))
    claim_text: str
    claim_type: str = "factual"
    cited_sources: LlmStrList = Field(default_factory=list)
    extracted_from_sentence: str = ""


class ProsecutorObjection(BaseModel):
    objection_id: str = Field(default_factory=lambda: str(uuid4()))
    claim_id: str
    objection_type: str
    explanation: str
    missing_evidence: str | None = None
    contradicted_by_sources: LlmStrList = Field(default_factory=list)


class JudgeVerdict(BaseModel):
    claim_id: str
    verdict: Verdict
    confidence: float = Field(ge=0.0, le=1.0)
    explanation: str
    supporting_sources: LlmStrList = Field(default_factory=list)
    recommended_revision: str | None = None
    # Optional E.4.1 field; absent on historical results.
    evidence_adequacy: str | None = None


class EvidenceOrigin(str, Enum):
    WITNESS = "witness"
    PROSECUTOR = "prosecutor"
    JUDGE = "judge"


class ScoreType(str, Enum):
    VECTOR_SIMILARITY = "vector_similarity"
    RRF_FUSION = "rrf_fusion"
    CROSS_ENCODER_RERANK = "cross_encoder_rerank"
    OTHER = "other"


class TypedScore(BaseModel):
    score_type: ScoreType
    value: float


class EvidenceItem(BaseModel):
    chunk_id: str
    document_id: str
    filename: str
    page_number: int | None = None
    section_title: str | None = None
    text: str = ""
    origins: list[EvidenceOrigin] = Field(default_factory=list)
    query_ids: list[str] = Field(default_factory=list)
    original_rank: int | None = None
    final_rank: int | None = None
    scores: list[TypedScore] = Field(default_factory=list)


class EvidenceCatalog(BaseModel):
    """Deduped evidence store keyed by chunk_id."""

    items: dict[str, EvidenceItem] = Field(default_factory=dict)


class RetrievalTrace(BaseModel):
    """Provenance for one retrieval attempt.

    Count semantics (orchestrator-owned; RetrievalService does not expose
    internal vector/BM25 pool sizes):
    - ``candidate_count``: number of ``RetrievedSource`` rows returned by
      ``RetrievalService.retrieve`` before orchestrator scope filtering.
    - ``retained_count``: number of those rows accepted after authorized
      ``document_ids`` filtering and catalog conflict rejection.
    - ``source_ids``: chunk IDs of the retained (accepted) evidence only.
    """

    stage: EvidenceOrigin
    query: str
    method: str
    candidate_count: int = 0
    retained_count: int = 0
    source_ids: list[str] = Field(default_factory=list)
    claim_id: str | None = None
    claim_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    latency_ms: float | None = None


class ValidationWarning(BaseModel):
    code: str
    message: str
    claim_id: str | None = None
    chunk_id: str | None = None


class MaterialContradiction(BaseModel):
    claim_id: str
    claim_text: str
    explanation: str
    supporting_sources: list[str] = Field(default_factory=list)


class StageTelemetryRecord(BaseModel):
    """Application-observed stage timing and LLM accounting."""

    stage: str
    latency_ms: float | None = None
    retrieval_latency_ms: float | None = None
    logical_llm_calls: int | None = None
    provider_retries: int | None = None
    provider_attempts: int | None = None
    # SDK-internal retries are not observable at the application layer.
    provider_sdk_retries: int | None = None
    correction_attempts: int | None = None


class EffectiveRunConfiguration(BaseModel):
    method: str | None = None
    final_k: int | None = None
    candidate_k_per_branch: int | None = None
    reranker: str = "none"
    document_ids: list[str] | None = None
    llm_provider: str | None = None
    llm_model: str | None = None
    embedding_provider: str | None = None
    embedding_model: str | None = None
    reliability_scoring_version: str | None = None
    overall_verdict_policy_version: str | None = None
    independent_retrieval: bool = False
    timestamp: datetime | None = None


class TribunalResult(BaseModel):
    tribunal_result_id: str = Field(default_factory=lambda: str(uuid4()))
    question: str
    final_answer: str
    overall_verdict: Verdict | str
    reliability_score: float | str
    retrieved_sources: list[RetrievedSource] = Field(default_factory=list)
    witness_answer: WitnessAnswer
    claims: list[Claim] = Field(default_factory=list)
    prosecutor_objections: list[ProsecutorObjection] = Field(default_factory=list)
    judge_verdicts: list[JudgeVerdict] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    # V2 additive fields (optional; defaults preserve V1 payload compatibility)
    retrieval_traces: list[RetrievalTrace] = Field(default_factory=list)
    evidence_catalog: EvidenceCatalog | None = None
    reliability_scoring_version: str | None = None
    overall_verdict_policy_version: str | None = None
    validation_warnings: list[ValidationWarning] = Field(default_factory=list)
    effective_configuration: EffectiveRunConfiguration | None = None
    material_contradictions: list[MaterialContradiction] = Field(default_factory=list)
    # None = not recorded (historical result); 0 = computed zero.
    material_contradiction_count: int | None = None
    # {} = not recorded (historical result); computed results hold all five labels.
    verdict_distribution: dict[str, int] = Field(default_factory=dict)
    # Final gated Not Enough Evidence count / adjudicated claims; None when not
    # recorded or when there are no adjudicated claims.
    unverified_share: float | None = None
    # Execution-recorded Final Ruling validation status; None = not recorded.
    final_ruling_validation_status: str | None = None
    revision_evidence_chunk_ids: list[str] = Field(default_factory=list)
    stage_telemetry: list[StageTelemetryRecord] = Field(default_factory=list)
