"""Tribunal V2 constants (budgets, scoring versions, feature defaults)."""

# Independent Prosecutor and Judge retrieval (Phases B to D). Enabled by default for V2.0.
# TRIBUNAL_INDEPENDENT_RETRIEVAL=false remains a supported configuration (shared Witness evidence).
DEFAULT_TRIBUNAL_INDEPENDENT_RETRIEVAL = True

# D1 retrieval budgets
MAX_CLAIMS_FOR_PER_CLAIM_RETRIEVAL = 8
MAX_BATCH_RETRIEVAL_QUERIES = 2

# K defaults / ceilings (aligned with current API top_k bounds)
DEFAULT_FINAL_K = 6
DEFAULT_CANDIDATE_K_PER_BRANCH = 12
MAX_FINAL_K = 20

# Prompt / revision budgets
MAX_EVIDENCE_CHARS_PER_AGENT = 12000
# Per-chunk revision evidence limit is settings-driven (default: chunk_size).
# Do not reintroduce a competing hardcoded per-chunk default.
MAX_REVISION_CORRECTION_PASSES = 1
# Bounded Witness extraction faithfulness correction (E.4.1).
MAX_CLAIM_EXTRACTION_CORRECTION_PASSES = 1
# V2.0.1: the single correction pass receives actionable, bounded feedback (assessor
# omissions and deterministic filter rejection reasons). The feedback is untrusted data
# and never widens what the validators accept.
# Lexical token comparison (V2.0.1). Curly apostrophes (U+2019, U+02BC) are treated as
# the ASCII apostrophe, and a possessive "'s" (or a trailing plural-possessive or
# closing-quote apostrophe) is dropped before tokens are compared. These stems are
# contractions of "is" or "us" (that's, there's, let's), not possessives, so they are
# kept whole. Negative contractions (n't) are never split or stripped.
CURLY_APOSTROPHES = "\u2019\u02bc"
APOSTROPHE_S_CONTRACTION_STEMS = frozenset(
    {"that", "there", "here", "what", "who", "where", "when", "how", "let", "why"}
)
CORRECTION_FEEDBACK_LABEL = "correction_feedback"
MAX_CORRECTION_FEEDBACK_ITEMS = 8
MAX_CORRECTION_FEEDBACK_ITEM_CHARS = 300
CLAIM_REJECTION_ORIGINATING_SPAN_INVALID = "originating_span_invalid"
CLAIM_REJECTION_LEXICAL_EXPANSION = "lexical_expansion"
CORRECTION_FEEDBACK_OMITTED_HEADING = (
    "The completeness assessor reported that these Witness assertions may have been "
    "omitted. Extract one only if the Witness answer materially states it, and restate "
    "it with the Witness answer's own words:"
)
CORRECTION_FEEDBACK_EXPANSION_HEADING = (
    "A deterministic check dropped claims whose claim_text used words that do not "
    "appear in the Witness answer. Restate those assertions using the Witness "
    "answer's own word forms instead of these words:"
)
CORRECTION_FEEDBACK_ORIGIN_NOTE = (
    "claim(s) were dropped because extracted_from_sentence was not a verbatim "
    "contiguous span of the Witness answer. Copy the span exactly."
)

# V2.0.3: revision extractor correction uses the same bounds as Witness feedback, with
# wording that refers to the revised answer (not the Witness answer).
REVISION_CORRECTION_FEEDBACK_EXPANSION_HEADING = (
    "A deterministic check dropped claims whose claim_text used words that do not "
    "appear in the revised answer. Restate those assertions using the revised "
    "answer's own word forms instead of these words:"
)
REVISION_CORRECTION_FEEDBACK_ORIGIN_NOTE = (
    "claim(s) were dropped because extracted_from_sentence was not a verbatim "
    "contiguous span of the revised answer. Copy a contiguous span exactly, or "
    "reuse the whole compound sentence as the span for each atomic claim."
)
REVISION_CORRECTION_FEEDBACK_EMPTY_NOTE = (
    "No usable claims were extracted from the revised answer. Extract every "
    "material factual assertion using the revised answer's own words and a "
    "verbatim contiguous extracted_from_sentence."
)
CORRECTION_FEEDBACK_UNFAITHFUL_HEADING = (
    "The faithfulness assessor flagged these earlier claims as altered or invented. "
    "Do not repeat them; restate only what the Witness answer says:"
)

# Controlled Final Ruling when claim extraction fails and no validated claims remain.
CLAIM_EXTRACTION_FAILURE_ANSWER = (
    "The Tribunal could not reliably validate the factual claims extracted "
    "from the Witness answer. No verified ruling can be issued."
)
CLAIM_EXTRACTION_FAILURE_NOTICE = (
    "Claim extraction failed before a verified ruling could be issued. "
    "This is a processing failure, not a genuine insufficient-evidence abstention."
)
JUDGE_CITATION_FAILURE_ANSWER = (
    "The Tribunal could not validate the citations supporting its verdicts. "
    "No verified Final Ruling can be issued."
)
JUDGE_CITATION_FAILURE_NOTICE = (
    "Judge citation validation failed and prevented a verified Final Ruling. "
    "This is a citation validation failure, not genuine insufficient evidence."
)
REVISION_VALIDATION_FAILURE_ANSWER = (
    "The Tribunal could not validate the revised answer after correction. "
    "No verified Final Ruling can be issued."
)
REVISION_VALIDATION_FAILURE_NOTICE = (
    "Final Revision validation failed after bounded correction. "
    "This is a revision validation failure, not genuine insufficient evidence."
)

# Canonical Prosecutor objection types (E.4.2)
OBJECTION_TYPE_UNSUPPORTED = "unsupported"
OBJECTION_TYPE_CONTRADICTED = "contradicted"
OBJECTION_TYPE_MISSING_EVIDENCE = "missing_evidence"
OBJECTION_TYPE_OVERCLAIM = "overclaim"
OBJECTION_TYPE_CITATION_MISMATCH = "citation_mismatch"
OBJECTION_TYPE_OTHER_MATERIAL = "other_material"
CANONICAL_OBJECTION_TYPES = frozenset(
    {
        OBJECTION_TYPE_UNSUPPORTED,
        OBJECTION_TYPE_CONTRADICTED,
        OBJECTION_TYPE_MISSING_EVIDENCE,
        OBJECTION_TYPE_OVERCLAIM,
        OBJECTION_TYPE_CITATION_MISMATCH,
        OBJECTION_TYPE_OTHER_MATERIAL,
    }
)

# Witness claim-extraction faithfulness (E.4.1)
CLAIM_EXTRACTION_FAITHFULNESS_COMPLETE = "complete"
CLAIM_EXTRACTION_FAITHFULNESS_INCOMPLETE = "incomplete"
CLAIM_EXTRACTION_FAITHFULNESS_INCONCLUSIVE = "inconclusive"
CLAIM_EXTRACTION_FAITHFULNESS_UNFAITHFUL = "unfaithful"
CLAIM_EXTRACTION_FAITHFULNESS_STATUSES = frozenset(
    {
        CLAIM_EXTRACTION_FAITHFULNESS_COMPLETE,
        CLAIM_EXTRACTION_FAITHFULNESS_INCOMPLETE,
        CLAIM_EXTRACTION_FAITHFULNESS_INCONCLUSIVE,
        CLAIM_EXTRACTION_FAITHFULNESS_UNFAITHFUL,
    }
)
CLAIM_EXTRACTION_FAITHFULNESS_ACCEPTABLE = frozenset(
    {CLAIM_EXTRACTION_FAITHFULNESS_COMPLETE}
)
WARNING_CLAIM_EXTRACTION_UNFAITHFUL = "CLAIM_EXTRACTION_UNFAITHFUL"
WARNING_CLAIM_EXTRACTION_INCOMPLETE = "CLAIM_EXTRACTION_INCOMPLETE"
WARNING_CLAIM_EXTRACTION_EMPTY = "CLAIM_EXTRACTION_EMPTY"
WARNING_CLAIM_EXTRACTION_ORIGIN_INVALID = "CLAIM_EXTRACTION_ORIGIN_INVALID"
WARNING_CLAIM_EXTRACTION_EXPANSION = "CLAIM_EXTRACTION_EXPANSION"
WARNING_CLAIM_EXTRACTION_CORRECTED = "CLAIM_EXTRACTION_CORRECTED"
WARNING_PROSECUTOR_INVALID_OBJECTION_TYPE = "PROSECUTOR_INVALID_OBJECTION_TYPE"
WARNING_PROSECUTOR_ZERO_OBJECTIONS = "PROSECUTOR_ZERO_OBJECTIONS"
WARNING_PROSECUTOR_ALL_OBJECTIONS_REJECTED = "PROSECUTOR_ALL_OBJECTIONS_REJECTED"
WARNING_REVISION_VALIDATION_FALLBACK = "REVISION_VALIDATION_FALLBACK"
WARNING_EVIDENCE_ADEQUACY_UNESTABLISHED = "EVIDENCE_ADEQUACY_UNESTABLISHED"
WARNING_DIAGNOSTICS_WRITE_FAILED = "DIAGNOSTICS_WRITE_FAILED"

# Judge evidence adequacy (E.4.1 H1) — model-reported; not inferred from retrieval.
EVIDENCE_ADEQUACY_ADEQUATE_EXAMINED = "adequate_examined"
EVIDENCE_ADEQUACY_INSUFFICIENT = "insufficient"
EVIDENCE_ADEQUACY_UNCERTAIN = "uncertain"
EVIDENCE_ADEQUACY_RETRIEVAL_FAILED_OR_ABSENT = "retrieval_failed_or_absent"
EVIDENCE_ADEQUACY_VALUES = frozenset(
    {
        EVIDENCE_ADEQUACY_ADEQUATE_EXAMINED,
        EVIDENCE_ADEQUACY_INSUFFICIENT,
        EVIDENCE_ADEQUACY_UNCERTAIN,
        EVIDENCE_ADEQUACY_RETRIEVAL_FAILED_OR_ABSENT,
    }
)

# Extraction-local warning codes superseded after a successful correction pass.
CLAIM_EXTRACTION_SUPERSEDED_WARNING_CODES = frozenset(
    {
        WARNING_CLAIM_EXTRACTION_UNFAITHFUL,
        WARNING_CLAIM_EXTRACTION_INCOMPLETE,
        WARNING_CLAIM_EXTRACTION_EMPTY,
        WARNING_CLAIM_EXTRACTION_ORIGIN_INVALID,
        WARNING_CLAIM_EXTRACTION_EXPANSION,
    }
)

# Compatibility metadata versions (kept distinct per plan correction 4)
RELIABILITY_SCORING_VERSION = "legacy_v1_mean"
OVERALL_VERDICT_POLICY_VERSION = "v2_distribution_aggregate_v1"
NEE_SHARE_OVERALL_THRESHOLD = 0.5

# Final Ruling validation status, derived from execution metadata only (never from
# ruling text). Absent (None) on historical results and when metadata is missing.
FINAL_RULING_STATUS_VALIDATED = "validated"
FINAL_RULING_STATUS_VALIDATED_AFTER_CORRECTION = "validated_after_correction"
FINAL_RULING_STATUS_CONSERVATIVE_FALLBACK = "conservative_fallback"
FINAL_RULING_STATUS_REVISION_VALIDATION_FAILED = "revision_validation_failed"
FINAL_RULING_STATUS_JUDGE_CITATION_FAILED = "judge_citation_validation_failed"
FINAL_RULING_STATUS_CLAIM_EXTRACTION_FAILED = "claim_extraction_failed"
FINAL_RULING_STATUSES = frozenset(
    {
        FINAL_RULING_STATUS_VALIDATED,
        FINAL_RULING_STATUS_VALIDATED_AFTER_CORRECTION,
        FINAL_RULING_STATUS_CONSERVATIVE_FALLBACK,
        FINAL_RULING_STATUS_REVISION_VALIDATION_FAILED,
        FINAL_RULING_STATUS_JUDGE_CITATION_FAILED,
        FINAL_RULING_STATUS_CLAIM_EXTRACTION_FAILED,
    }
)

# Validation / overflow warning codes (shared vocabulary for later phases)
WARNING_OVERFLOW_BATCH_INADEQUATE_EVIDENCE = "OVERFLOW_BATCH_INADEQUATE_EVIDENCE"
WARNING_OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED = (
    "OVERFLOW_BATCH_SEMANTIC_ADEQUACY_UNVERIFIED"
)
WARNING_RETRIEVAL_FAILED = "RETRIEVAL_FAILED"
WARNING_EMPTY_RETRIEVAL = "EMPTY_RETRIEVAL"
WARNING_EVIDENCE_CATALOG_CONFLICT = "EVIDENCE_CATALOG_CONFLICT"
WARNING_UNKNOWN_CLAIM_ID = "UNKNOWN_CLAIM_ID"
WARNING_MALFORMED_CLAIM_ID = "MALFORMED_CLAIM_ID"
WARNING_UNKNOWN_CHUNK_ID = "UNKNOWN_CHUNK_ID"
WARNING_UNAUTHORIZED_CHUNK_ID = "UNAUTHORIZED_CHUNK_ID"
WARNING_MALFORMED_CHUNK_ID = "MALFORMED_CHUNK_ID"
WARNING_MISSING_CITATION = "MISSING_CITATION"
WARNING_DUPLICATE_CITATION = "DUPLICATE_CITATION"
WARNING_DUPLICATE_VERDICT = "DUPLICATE_VERDICT"
WARNING_DUPLICATE_OBJECTION = "DUPLICATE_OBJECTION"
WARNING_MISSING_VERDICT = "MISSING_VERDICT"
WARNING_JUDGE_LLM_FAILED = "JUDGE_LLM_FAILED"
WARNING_JUDGE_MALFORMED_VERDICT = "JUDGE_MALFORMED_VERDICT"
WARNING_PROSECUTOR_LLM_FAILED = "PROSECUTOR_LLM_FAILED"
WARNING_PROSECUTOR_MALFORMED_OBJECTION = "PROSECUTOR_MALFORMED_OBJECTION"
WARNING_DOCUMENT_SCOPE_VIOLATION = "DOCUMENT_SCOPE_VIOLATION"
WARNING_EVIDENCE_RELEVANCE_UNCERTAIN = "EVIDENCE_RELEVANCE_UNCERTAIN"
WARNING_REVISION_NEW_CLAIM = "REVISION_NEW_CLAIM"
WARNING_REVISION_INVALID_CITATION = "REVISION_INVALID_CITATION"
WARNING_REVISION_CORRECTION_APPLIED = "REVISION_CORRECTION_APPLIED"
WARNING_REVISION_CONSERVATIVE_FALLBACK = "REVISION_CONSERVATIVE_FALLBACK"
WARNING_REVISION_SEMANTIC_FAILED = "REVISION_SEMANTIC_FAILED"
WARNING_REVISION_EMPTY_EXTRACTION = "REVISION_EMPTY_EXTRACTION"
WARNING_REVISION_INCONCLUSIVE = "REVISION_INCONCLUSIVE"
WARNING_REVISION_INCOMPLETE_EXTRACTION = "REVISION_INCOMPLETE_EXTRACTION"
WARNING_REVISION_PROSE_CITATION = "REVISION_PROSE_CITATION"
WARNING_REVISION_EVIDENCE_TRUNCATED = "REVISION_EVIDENCE_TRUNCATED"
WARNING_REVISION_NO_CLAIM_LINKED_EVIDENCE = "REVISION_NO_CLAIM_LINKED_EVIDENCE"

# Phase E.1 / E.2 semantic assessment outcomes (LLM structured contract)
SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE = "supported_by_evidence"
SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE = "contradicted_by_evidence"
SEMANTIC_OUTCOME_INSUFFICIENT_EVIDENCE = "insufficient_evidence"
SEMANTIC_OUTCOME_NEWLY_INTRODUCED_UNGROUNDED = "newly_introduced_ungrounded"
SEMANTIC_ASSESSMENT_OUTCOMES = frozenset(
    {
        SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
        SEMANTIC_OUTCOME_CONTRADICTED_BY_EVIDENCE,
        SEMANTIC_OUTCOME_INSUFFICIENT_EVIDENCE,
        SEMANTIC_OUTCOME_NEWLY_INTRODUCED_UNGROUNDED,
    }
)
# Outcomes that allow a revised factual assertion to pass grounding.
SEMANTIC_ACCEPTABLE_OUTCOMES = frozenset(
    {
        SEMANTIC_OUTCOME_SUPPORTED_BY_EVIDENCE,
    }
)

# Phase E.2 extraction-completeness contract (same semantic assessment call)
EXTRACTION_COVERAGE_COMPLETE = "complete"
EXTRACTION_COVERAGE_INCOMPLETE = "incomplete"
EXTRACTION_COVERAGE_INCONCLUSIVE = "inconclusive"
EXTRACTION_COVERAGE_STATUSES = frozenset(
    {
        EXTRACTION_COVERAGE_COMPLETE,
        EXTRACTION_COVERAGE_INCOMPLETE,
        EXTRACTION_COVERAGE_INCONCLUSIVE,
    }
)
EXTRACTION_COVERAGE_ACCEPTABLE = frozenset({EXTRACTION_COVERAGE_COMPLETE})
