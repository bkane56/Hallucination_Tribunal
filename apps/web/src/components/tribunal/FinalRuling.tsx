"use client";

import type { ValidationWarning } from "@/lib/types";
import { formatValidationStatus } from "@/lib/utils";

interface FinalRulingProps {
  finalAnswer: string;
  validationWarnings?: ValidationWarning[];
  /** Execution-recorded status; absent means "not recorded", never "validated". */
  validationStatus?: string | null;
}

export function FinalRuling({
  finalAnswer,
  validationWarnings = [],
  validationStatus = null,
}: FinalRulingProps) {
  const revisionWarnings = validationWarnings.filter((w) =>
    w.code.startsWith("REVISION_")
  );
  const usedFallback = revisionWarnings.some(
    (w) =>
      w.code === "REVISION_CONSERVATIVE_FALLBACK" ||
      w.code === "REVISION_VALIDATION_FALLBACK"
  );

  return (
    <section className="rounded-lg border border-paper-line bg-ivory p-4">
      <h3 className="mb-2 font-semibold">Final Ruling</h3>
      <p className="mb-2 text-xs text-slate-gray">
        <span className="font-medium text-charcoal">Final Ruling validation:</span>{" "}
        {formatValidationStatus(validationStatus)}. Reported separately from claim
        support metrics.
      </p>
      {usedFallback && (
        <p
          className="mb-2 rounded border border-objection-amber/40 bg-objection-amber/10 px-3 py-2 text-sm text-charcoal"
          role="status"
        >
          Conservative fallback applied. This Final Ruling is not the unverified
          Witness draft; see revision notices below.
        </p>
      )}
      <p className="text-sm whitespace-pre-wrap">{finalAnswer}</p>
      {revisionWarnings.length > 0 && (
        <div
          className="mt-3 border-t border-paper-line pt-3"
          aria-label="Revision notices"
        >
          <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-gray">
            Revision notices ({revisionWarnings.length})
          </p>
          <ul className="space-y-1 text-sm">
            {revisionWarnings.map((warning, index) => (
              <li
                key={`${warning.code}-${index}`}
                className="rounded border border-paper-line bg-parchment/40 px-2 py-1"
              >
                <span className="font-mono text-xs text-objection-amber">
                  {warning.code}
                </span>
                <span className="mx-1 text-slate-gray">:</span>
                <span>{warning.message}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
