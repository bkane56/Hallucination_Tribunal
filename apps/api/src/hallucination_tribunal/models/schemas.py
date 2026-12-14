"""API request/response schemas."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from hallucination_tribunal import __version__
from hallucination_tribunal.models.coercion import CoercedReliabilityScore, CoercedVerdict
from hallucination_tribunal.models.domain import (
    Claim,
    DocumentStatus,
    EffectiveRunConfiguration,
    EvidenceCatalog,
    JudgeVerdict,
    MaterialContradiction,
    ProsecutorObjection,
    RetrievedSource,
    RetrievalTrace,
    StageTelemetryRecord,
    ValidationWarning,
    WitnessAnswer,
)


class HealthResponse(BaseModel):
    status: str = "ok"
    version: str = __version__


class DocumentResponse(BaseModel):
    document_id: str
    filename: str
    file_type: str
    chunk_count: int
    status: DocumentStatus
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class DocumentListResponse(BaseModel):
    documents: list[DocumentResponse]


class DocumentUploadResponse(BaseModel):
    document_id: str
    filename: str
    status: str
    chunk_count: int


class SampleDocumentResponse(BaseModel):
    sample_id: str
    title: str
    category: str
    source: str
    url: str
    description: str
    good_for: str = ""
    filename: str
    already_imported: bool = False


class SampleDocumentListResponse(BaseModel):
    samples: list[SampleDocumentResponse]
    categories: list[str]


class CorpusOverviewResponse(BaseModel):
    documents: list[DocumentResponse]
    samples: list[SampleDocumentResponse]
    categories: list[str]


class SampleDocumentImportRequest(BaseModel):
    sample_ids: list[str] = Field(min_length=1)


class SampleDocumentImportResult(BaseModel):
    sample_id: str
    document_id: str | None = None
    filename: str | None = None
    status: str
    chunk_count: int = 0
    message: str | None = None


class SampleDocumentImportResponse(BaseModel):
    imported: list[SampleDocumentImportResult]
    skipped: list[SampleDocumentImportResult]
    errors: list[SampleDocumentImportResult]


class TribunalAskRequest(BaseModel):
    question: str = Field(min_length=1)
    document_ids: list[str] | None = None
    top_k: int = Field(default=6, ge=1, le=20)


class TribunalAskResponse(BaseModel):
    tribunal_result_id: str
    question: str
    final_answer: str
    overall_verdict: CoercedVerdict
    reliability_score: CoercedReliabilityScore
    retrieved_sources: list[RetrievedSource]
    witness_answer: WitnessAnswer
    claims: list[Claim]
    prosecutor_objections: list[ProsecutorObjection]
    judge_verdict: list[JudgeVerdict]  # domain model field: judge_verdicts
    created_at: datetime
    # V2 additive optional fields (absent or default in V1 clients / legacy payloads)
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
    unverified_share: float | None = None
    final_ruling_validation_status: str | None = None
    revision_evidence_chunk_ids: list[str] = Field(default_factory=list)
    stage_telemetry: list[StageTelemetryRecord] = Field(default_factory=list)


class EvaluationCaseResult(BaseModel):
    case_id: str
    question: str
    retrieval_hit: bool
    citation_accuracy: float
    unsupported_claim_count: int
    contradicted_claim_count: int
    reliability_score: CoercedReliabilityScore
    expected_verdict_behavior: str
    passed: bool


class EvaluationRunResponse(BaseModel):
    run_id: str
    started_at: datetime
    completed_at: datetime
    aggregate_metrics: dict[str, Any]
    case_results: list[EvaluationCaseResult]


class EvaluationRunsListResponse(BaseModel):
    runs: list[EvaluationRunResponse]
