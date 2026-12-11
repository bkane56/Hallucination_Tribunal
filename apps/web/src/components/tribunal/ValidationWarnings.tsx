"use client";

import { useState } from "react";
import type { ValidationWarning } from "@/lib/types";

interface ValidationWarningsProps {
  warnings: ValidationWarning[];
}

/**
 * Compact, expandable panel for API validation_warnings.
 * Shows code + safe message only (never confidential source text).
 */
export function ValidationWarnings({ warnings }: ValidationWarningsProps) {
  const [expanded, setExpanded] = useState(false);

  if (warnings.length === 0) {
    return null;
  }

  return (
    <section
      className="rounded-lg border border-objection-amber/40 bg-objection-amber/5 p-4"
      aria-label="Validation Warnings"
    >
      <button
        type="button"
        className="flex w-full items-center justify-between text-left text-sm font-semibold text-charcoal"
        aria-expanded={expanded}
        aria-controls="validation-warnings-list"
        onClick={() => setExpanded((open) => !open)}
      >
        <span>
          Validation Warnings ({warnings.length})
        </span>
        <span className="text-xs font-normal text-slate-gray">
          {expanded ? "Hide" : "Show"}
        </span>
      </button>
      {expanded && (
        <ul
          id="validation-warnings-list"
          className="mt-3 space-y-2 text-sm"
          role="list"
        >
          {warnings.map((warning, index) => (
            <li
              key={`${warning.code}-${warning.claim_id ?? ""}-${warning.chunk_id ?? ""}-${index}`}
              className="rounded border border-paper-line bg-ivory px-3 py-2"
            >
              <p>
                <span className="font-mono text-xs font-medium text-objection-amber">
                  {warning.code}
                </span>
                <span className="mx-1 text-slate-gray">:</span>
                <span>{warning.message}</span>
              </p>
              {(warning.claim_id || warning.chunk_id) && (
                <p className="mt-1 text-xs text-slate-gray">
                  {warning.claim_id ? `claim_id: ${warning.claim_id}` : null}
                  {warning.claim_id && warning.chunk_id ? " · " : null}
                  {warning.chunk_id ? `chunk_id: ${warning.chunk_id}` : null}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
