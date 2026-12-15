"use client";

import {
  CLAIM_SUPPORT_DISCLOSURE,
  CLAIM_SUPPORT_SCORE_LABEL,
  DISTRIBUTION_NOT_RECORDED,
  INSUFFICIENT_EVIDENCE_SHARE_HELP,
  INSUFFICIENT_EVIDENCE_SHARE_LABEL,
  POLICY_NOT_RECORDED_CAPTION,
  POLICY_RECORDED_CAPTION_PREFIX,
  SHARE_NOT_APPLICABLE,
  SHARE_NOT_RECORDED,
  VERDICT_DISTRIBUTION_ORDER,
} from "@/lib/constants/claimSupport";
import {
  cn,
  formatReliability,
  formatShare,
  isDistributionRecorded,
  verdictColor,
} from "@/lib/utils";

const DISCLOSURE_ID = "claim-support-score-disclosure";

interface ClaimSupportScoreCardProps {
  score: number | string;
}

/** Numeric legacy heuristic (`reliability_score`) with a required disclosure. */
export function ClaimSupportScoreCard({ score }: ClaimSupportScoreCardProps) {
  return (
    <div className="rounded-lg border border-paper-line bg-ivory p-4">
      <p className="text-sm text-slate-gray">{CLAIM_SUPPORT_SCORE_LABEL}</p>
      <p
        className="mt-1 text-2xl font-semibold text-charcoal"
        aria-describedby={DISCLOSURE_ID}
      >
        {formatReliability(score)}
      </p>
      <p id={DISCLOSURE_ID} className="mt-1 text-xs text-slate-gray">
        {CLAIM_SUPPORT_DISCLOSURE}
      </p>
    </div>
  );
}

interface ClaimSupportBreakdownProps {
  verdictDistribution?: Record<string, number> | null;
  unverifiedShare?: number | null;
  overallVerdictPolicyVersion?: string | null;
}

function shareText(
  share: number | null | undefined,
  distributionRecorded: boolean
): string {
  if (typeof share === "number") return formatShare(share);
  return distributionRecorded ? SHARE_NOT_APPLICABLE : SHARE_NOT_RECORDED;
}

/**
 * Verdict counts, Insufficient Evidence Share and policy caption.
 * Missing historical metadata is reported as not recorded, never as zero.
 */
export function ClaimSupportBreakdown({
  verdictDistribution,
  unverifiedShare,
  overallVerdictPolicyVersion,
}: ClaimSupportBreakdownProps) {
  const recorded = isDistributionRecorded(verdictDistribution);

  return (
    <section
      className="rounded-lg border border-paper-line bg-ivory p-4"
      aria-label="Claim support breakdown"
    >
      <h3 className="mb-2 font-semibold">Claim Support Breakdown</h3>
      {recorded ? (
        <dl className="grid grid-cols-2 gap-2 text-sm md:grid-cols-5">
          {VERDICT_DISTRIBUTION_ORDER.map((label) => (
            <div
              key={label}
              className={cn("rounded border p-2", verdictColor(label))}
            >
              <dt className="text-xs font-medium">{label}</dt>
              <dd className="mt-1 text-xl font-semibold">
                {verdictDistribution[label] ?? "\u2014"}
              </dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="text-sm text-slate-gray">{DISTRIBUTION_NOT_RECORDED}</p>
      )}
      <p className="mt-3 text-sm">
        <span className="font-medium">{INSUFFICIENT_EVIDENCE_SHARE_LABEL}:</span>{" "}
        <span>{shareText(unverifiedShare, recorded)}</span>
      </p>
      <p className="text-xs text-slate-gray">{INSUFFICIENT_EVIDENCE_SHARE_HELP}</p>
      <p className="mt-2 text-xs text-slate-gray">
        {recorded && overallVerdictPolicyVersion
          ? `${POLICY_RECORDED_CAPTION_PREFIX}${overallVerdictPolicyVersion}`
          : POLICY_NOT_RECORDED_CAPTION}
      </p>
    </section>
  );
}
