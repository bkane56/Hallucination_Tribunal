import type { Verdict } from "@/lib/types";

export const CLAIM_SUPPORT_SCORE_LABEL = "Claim Support Score";

export const CLAIM_SUPPORT_DISCLOSURE =
  "Heuristic based on adjudicated claims. Does not measure factual accuracy, answer completeness, or question relevance.";

export const INSUFFICIENT_EVIDENCE_SHARE_LABEL = "Insufficient Evidence Share";

export const INSUFFICIENT_EVIDENCE_SHARE_HELP =
  "Share of adjudicated claims whose final verdict is Not Enough Evidence.";

export const VERDICT_DISTRIBUTION_ORDER: Verdict[] = [
  "Supported",
  "Partially Supported",
  "Unsupported",
  "Contradicted",
  "Not Enough Evidence",
];

export const DISTRIBUTION_NOT_RECORDED =
  "Verdict distribution not recorded for this historical result.";

export const SHARE_NOT_RECORDED = "Not recorded";
export const SHARE_NOT_APPLICABLE = "Not applicable (no adjudicated claims)";

export const POLICY_RECORDED_CAPTION_PREFIX = "Overall verdict policy: ";
export const POLICY_NOT_RECORDED_CAPTION =
  "Distribution-based overall verdict aggregation was not recorded for this result.";

export const VALIDATION_STATUS_NOT_RECORDED = "Validation status not recorded";

export const VALIDATION_STATUS_LABELS: Record<string, string> = {
  validated: "Validated",
  validated_after_correction: "Validated after bounded correction",
  conservative_fallback: "Conservative fallback applied",
  revision_validation_failed: "Revision validation failed",
  judge_citation_validation_failed: "Judge citation validation failed",
  claim_extraction_failed: "Claim extraction failed",
};
