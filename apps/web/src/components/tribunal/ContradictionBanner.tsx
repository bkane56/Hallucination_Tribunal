"use client";

import type {
  EvidenceCatalog,
  MaterialContradiction,
  RetrievedSource,
} from "@/lib/types";
import { resolveSupportingEvidence } from "@/lib/utils";

interface ContradictionBannerProps {
  count?: number | null;
  contradictions?: MaterialContradiction[] | null;
  sources: RetrievedSource[];
  evidenceCatalog?: EvidenceCatalog | null;
}

/**
 * High-visibility report of every gated Contradicted claim, independent of the
 * overall verdict label. Conveyed by heading text and border weight, not color alone.
 */
export function ContradictionBanner({
  count,
  contradictions,
  sources,
  evidenceCatalog = null,
}: ContradictionBannerProps) {
  const items = contradictions ?? [];
  const total = typeof count === "number" ? count : items.length;
  if (total <= 0) {
    return null;
  }

  return (
    <section
      role="alert"
      aria-labelledby="contradiction-banner-heading"
      className="rounded-lg border-2 border-dark-red bg-dark-red/10 p-4 text-charcoal"
    >
      <h3
        id="contradiction-banner-heading"
        className="text-base font-bold text-dark-red"
      >
        Contradiction alert: {total} {total === 1 ? "claim is" : "claims are"}{" "}
        contradicted by the evidence
      </h3>
      <p className="mt-1 text-sm">
        This is reported regardless of the overall verdict. Each contradicted
        claim is listed here and marked in the Claim Docket.
      </p>
      {items.length > 0 && (
        <ul className="mt-3 space-y-3 text-sm">
          {items.map((item) => {
            const resolution = resolveSupportingEvidence(
              sources,
              item.supporting_sources,
              evidenceCatalog,
              2
            );
            return (
              <li
                key={item.claim_id}
                className="rounded border border-dark-red/40 bg-ivory p-3"
              >
                <p>
                  <strong>Contradicted claim:</strong> {item.claim_text}
                </p>
                <p className="mt-1">
                  <strong>Judge reasoning:</strong> {item.explanation}
                </p>
                <p className="mt-1">
                  <strong>Evidence:</strong>{" "}
                  {resolution.status === "resolved"
                    ? resolution.evidence.map((e) => e.filename).join(", ")
                    : resolution.status === "ambiguous"
                      ? "Ambiguous evidence reference"
                      : "Evidence reference could not be resolved"}
                </p>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
