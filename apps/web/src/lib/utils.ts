import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import {
  VALIDATION_STATUS_LABELS,
  VALIDATION_STATUS_NOT_RECORDED,
} from "@/lib/constants/claimSupport";
import type { EvidenceCatalog, RetrievedSource, Verdict } from "@/lib/types";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export type SupportingEvidenceStatus = "resolved" | "ambiguous" | "unavailable";

export interface SupportingEvidenceResolution {
  status: SupportingEvidenceStatus;
  evidence: RetrievedSource[];
}

/** Filenames typically carry an extension; opaque IDs do not. */
const FILENAME_EXTENSION = /\.(md|txt|pdf|docx|html|htm|json|csv|rst|adoc)$/i;

/**
 * Treat as chunk-id-like when the ref does not look like a legacy filename.
 * Failed chunk-id-like refs must never fall back to filename matching.
 */
export function looksLikeChunkId(ref: string): boolean {
  const trimmed = ref.trim();
  if (!trimmed) return false;
  if (FILENAME_EXTENSION.test(trimmed)) return false;
  return true;
}

function catalogItemAsSource(
  item: NonNullable<EvidenceCatalog["items"]>[string]
): RetrievedSource {
  return {
    chunk_id: item.chunk_id,
    document_id: item.document_id,
    filename: item.filename,
    page_number: item.page_number ?? null,
    section_title: item.section_title ?? null,
    text: item.text,
    similarity_score: 0,
  };
}

/**
 * Resolve verdict supporting_sources to displayable evidence.
 * Order: exact chunk_id → EvidenceCatalog → unambiguous legacy filename (D7).
 * Never invent evidence from an ambiguous filename or a failed chunk-id-like ref.
 */
export function resolveSupportingEvidence(
  sources: RetrievedSource[],
  supportingSources: string[] | undefined | null,
  evidenceCatalog?: EvidenceCatalog | null,
  limit = 2
): SupportingEvidenceResolution {
  if (!supportingSources || supportingSources.length === 0) {
    return { status: "unavailable", evidence: [] };
  }

  const catalogItems = evidenceCatalog?.items;
  const resolved: RetrievedSource[] = [];
  const seenChunkIds = new Set<string>();
  let ambiguous = false;

  const pushUnique = (source: RetrievedSource) => {
    if (seenChunkIds.has(source.chunk_id)) return;
    if (resolved.length >= limit) return;
    seenChunkIds.add(source.chunk_id);
    resolved.push(source);
  };

  for (const ref of supportingSources) {
    if (resolved.length >= limit) break;

    const byChunkId = sources.find((s) => s.chunk_id === ref);
    if (byChunkId) {
      pushUnique(byChunkId);
      continue;
    }

    const catalogItem = catalogItems?.[ref];
    if (catalogItem) {
      pushUnique(catalogItemAsSource(catalogItem));
      continue;
    }

    // Failed chunk-id-like refs must not fall back to filename matching.
    if (looksLikeChunkId(ref)) {
      continue;
    }

    // Legacy filename fallback: only when the match is unambiguous.
    const filenameMatches = sources.filter((s) => s.filename === ref);
    if (filenameMatches.length === 0) {
      continue;
    }

    const uniqueByChunk = new Map<string, RetrievedSource>();
    for (const match of filenameMatches) {
      uniqueByChunk.set(match.chunk_id, match);
    }

    if (uniqueByChunk.size > 1) {
      // Supporting refs are bare filenames; without a unique chunk we cannot
      // safely pick among same-filename chunks (even with page/doc metadata).
      ambiguous = true;
      continue;
    }

    pushUnique([...uniqueByChunk.values()][0]);
  }

  if (ambiguous) {
    return { status: "ambiguous", evidence: [] };
  }
  if (resolved.length === 0) {
    return { status: "unavailable", evidence: [] };
  }
  return { status: "resolved", evidence: resolved };
}

export function verdictColor(verdict: Verdict | string): string {
  switch (verdict) {
    case "Supported":
      return "text-verdict-teal bg-verdict-teal/10 border-verdict-teal/30";
    case "Partially Supported":
      return "text-objection-amber bg-objection-amber/10 border-objection-amber/30";
    case "Not Enough Evidence":
      return "text-slate-gray bg-slate-gray/10 border-slate-gray/30";
    case "Unsupported":
      return "text-overruled-red bg-overruled-red/10 border-overruled-red/30";
    case "Contradicted":
      return "text-dark-red bg-dark-red/10 border-dark-red/30";
    default:
      return "text-charcoal bg-ivory border-paper-line";
  }
}

export function formatReliability(score: number | string): string {
  if (score === "Not Applicable") return score;
  if (typeof score === "number") return `${Math.round(score * 100)}%`;
  return String(score);
}

/**
 * A verdict distribution is recorded only when the API supplied counts.
 * Historical results omit it or send an empty object; computed results always
 * contain every verdict label (including zero counts).
 */
export function isDistributionRecorded(
  distribution: Record<string, number> | null | undefined
): distribution is Record<string, number> {
  return !!distribution && Object.keys(distribution).length > 0;
}

/** Format a 0-1 share as a percentage with up to one decimal place. */
export function formatShare(share: number): string {
  const percent = Math.round(share * 1000) / 10;
  return `${percent}%`;
}

/** True only for a status the application recorded and this UI knows how to label. */
export function isRecordedValidationStatus(
  status: string | null | undefined
): status is string {
  return (
    !!status && Object.prototype.hasOwnProperty.call(VALIDATION_STATUS_LABELS, status)
  );
}

/** Unknown or absent statuses are never inferred; they read as not recorded. */
export function formatValidationStatus(status: string | null | undefined): string {
  return isRecordedValidationStatus(status)
    ? VALIDATION_STATUS_LABELS[status]
    : VALIDATION_STATUS_NOT_RECORDED;
}
