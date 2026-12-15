"""Constants for structured Final Revision correction feedback (V2.0.2).

The correction call is told which validation outcome failed, in code-authored
words, plus the bounded text of the revised assertions concerned. Assessor
rationale and raw validator messages are never forwarded.
"""

from enum import Enum


class RevisionFeedbackKind(str, Enum):
    """Closed set of validation outcomes that can be explained to the reviser.

    Values are safe to log: they are code constants, never model output.
    Declaration order is the deterministic presentation order.
    """

    ASSOCIATION_NONE = "association_none"
    ASSOCIATION_MULTIPLE = "association_multiple"
    ASSOCIATION_INVALID = "association_invalid"
    EVIDENCE_NOT_CLAIM_LINKED = "evidence_not_claim_linked"
    CONTRADICTED = "contradicted"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    NEWLY_INTRODUCED = "newly_introduced"
    EXTRACTION_INCOMPLETE = "extraction_incomplete"
    CITATION_INVALID = "citation_invalid"
    ASSESSMENT_INCONCLUSIVE = "assessment_inconclusive"
    DRAFT_UNUSABLE = "draft_unusable"
    OTHER = "other"


REVISION_FEEDBACK_LABEL = "revision_validation_feedback"

# Code-authored guidance, one line per kind present. No model output is ever
# interpolated into these strings.
REVISION_FEEDBACK_GUIDANCE: dict[RevisionFeedbackKind, str] = {
    RevisionFeedbackKind.ASSOCIATION_NONE: (
        "No single docket claim could be identified for the listed assertions. "
        "Restate each as one atomic assertion that restates exactly one docket "
        "claim, or remove it."
    ),
    RevisionFeedbackKind.ASSOCIATION_MULTIPLE: (
        "The listed assertions could not be tied to exactly one docket claim "
        "(they combine docket claims, or the validation matched more than one). "
        "Split each into separate atomic sentences that each restate one docket "
        "claim, and do not state any relationship between docket claims."
    ),
    RevisionFeedbackKind.ASSOCIATION_INVALID: (
        "The docket association for the listed assertions was invalid. Restate "
        "each as one atomic assertion of one docket claim, or remove it."
    ),
    RevisionFeedbackKind.EVIDENCE_NOT_CLAIM_LINKED: (
        "The listed assertions rely on evidence that is not linked to their own "
        "docket claim or that was truncated. Restate each using only the evidence "
        "listed for its own docket claim, or remove it."
    ),
    RevisionFeedbackKind.CONTRADICTED: (
        "The evidence contradicts the listed assertions. Remove each, or replace "
        "it with what the evidence for a single docket claim states. Do not link "
        "separate docket claims with a causal, temporal or explanatory relation."
    ),
    RevisionFeedbackKind.INSUFFICIENT_EVIDENCE: (
        "The authorized evidence does not support the listed assertions. Remove "
        "each, or state it clearly as unverified."
    ),
    RevisionFeedbackKind.NEWLY_INTRODUCED: (
        "The listed assertions are not grounded in the docket. Remove each. Do "
        "not add facts, and do not add relationships between separate docket "
        "claims."
    ),
    RevisionFeedbackKind.EXTRACTION_INCOMPLETE: (
        "Some factual content in the draft was not captured as separate "
        "assertions. Write each fact as its own plain sentence and do not hide "
        "facts inside qualifications."
    ),
    RevisionFeedbackKind.CITATION_INVALID: (
        "Citations were invalid. Use only chunk IDs from the authorized list, "
        "only in citation_chunk_ids, and no chunk_id markup in the prose."
    ),
    RevisionFeedbackKind.ASSESSMENT_INCONCLUSIVE: (
        "The draft could not be validated conclusively. Use short atomic "
        "factual sentences that each restate one docket claim."
    ),
    RevisionFeedbackKind.DRAFT_UNUSABLE: (
        "The prior draft was unusable. Write a new answer from the claim docket "
        "and the authorized evidence."
    ),
    RevisionFeedbackKind.OTHER: (
        "The draft failed validation. Keep each sentence atomic and grounded in "
        "one docket claim."
    ),
}

REVISION_FEEDBACK_OMITTED_NOTE = (
    "additional validation failures are not listed because the feedback is bounded."
)
