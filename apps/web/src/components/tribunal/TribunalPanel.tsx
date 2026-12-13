"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import type { Document, TribunalResult } from "@/lib/types";
import { verdictColor } from "@/lib/utils";
import { ClaimDocket } from "./ClaimDocket";
import { ClaimSupportBreakdown, ClaimSupportScoreCard } from "./ClaimSupportSummary";
import { ContradictionBanner } from "./ContradictionBanner";
import { FinalRuling } from "./FinalRuling";
import { ValidationWarnings } from "./ValidationWarnings";

type DocumentSelectionMode = "all" | "selected" | "none";

const PROSECUTOR_FAILURE_CODES = new Set([
  "PROSECUTOR_LLM_FAILED",
  "PROSECUTOR_MALFORMED_OBJECTION",
  "PROSECUTOR_ALL_OBJECTIONS_REJECTED",
  "PROSECUTOR_INVALID_OBJECTION_TYPE",
]);

export function TribunalPanel() {
  const [question, setQuestion] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<TribunalResult | null>(null);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [docLoadError, setDocLoadError] = useState<string | null>(null);
  const [selectionMode, setSelectionMode] = useState<DocumentSelectionMode>("all");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await api.listDocuments();
        if (!cancelled) {
          setDocuments(data.documents ?? []);
          setDocLoadError(null);
        }
      } catch (err) {
        if (!cancelled) {
          setDocLoadError(
            err instanceof Error ? err.message : "Failed to load documents"
          );
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  function resolveDocumentIds(): string[] | null | undefined {
    if (selectionMode === "all") {
      return undefined;
    }
    if (selectionMode === "none") {
      return [];
    }
    return selectedIds;
  }

  function selectionSummary(): string {
    if (selectionMode === "all") {
      return "Searching all documents (unrestricted corpus).";
    }
    if (selectionMode === "none") {
      return "Explicitly selected no documents (authorized set is empty).";
    }
    if (selectedIds.length === 0) {
      return "Select one or more documents, or choose another mode.";
    }
    return `Searching ${selectedIds.length} selected document(s).`;
  }

  async function runTribunal() {
    if (!question.trim()) return;
    if (selectionMode === "selected" && selectedIds.length === 0) {
      setError("Select at least one document, or choose All / None.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await api.askTribunal(question.trim(), resolveDocumentIds());
      setResult(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Tribunal failed");
    } finally {
      setLoading(false);
    }
  }

  function toggleDocument(documentId: string) {
    setSelectedIds((prev) =>
      prev.includes(documentId)
        ? prev.filter((id) => id !== documentId)
        : [...prev, documentId]
    );
  }

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-paper-line bg-ivory p-6 shadow-sm">
        <h2 className="mb-2 text-lg font-semibold">Ask the Tribunal</h2>
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="What does the policy say about external LLM APIs?"
          className="min-h-[100px] w-full rounded-md border border-paper-line bg-white px-3 py-2 text-sm"
          aria-label="Question for the tribunal"
        />

        <fieldset className="mt-4 space-y-2">
          <legend className="text-sm font-medium text-charcoal">
            Document selection
          </legend>
          <p className="text-xs text-slate-gray" role="status">
            {selectionSummary()}
          </p>
          <div className="flex flex-wrap gap-3 text-sm">
            <label className="inline-flex items-center gap-2">
              <input
                type="radio"
                name="document-selection-mode"
                checked={selectionMode === "all"}
                onChange={() => setSelectionMode("all")}
                aria-label="Search all documents"
              />
              All documents
            </label>
            <label className="inline-flex items-center gap-2">
              <input
                type="radio"
                name="document-selection-mode"
                checked={selectionMode === "selected"}
                onChange={() => setSelectionMode("selected")}
                aria-label="Search selected documents"
              />
              Selected documents
            </label>
            <label className="inline-flex items-center gap-2">
              <input
                type="radio"
                name="document-selection-mode"
                checked={selectionMode === "none"}
                onChange={() => setSelectionMode("none")}
                aria-label="Select no documents"
              />
              No documents
            </label>
          </div>
          {selectionMode === "selected" && (
            <div
              className="max-h-40 overflow-y-auto rounded border border-paper-line bg-white p-2 text-sm"
              aria-label="Document checklist"
            >
              {docLoadError && (
                <p className="text-overruled-red" role="alert">
                  {docLoadError}
                </p>
              )}
              {!docLoadError && documents.length === 0 && (
                <p className="text-slate-gray">No indexed documents available.</p>
              )}
              {documents.map((doc) => (
                <label
                  key={doc.document_id}
                  className="flex items-center gap-2 py-1"
                >
                  <input
                    type="checkbox"
                    checked={selectedIds.includes(doc.document_id)}
                    onChange={() => toggleDocument(doc.document_id)}
                    aria-label={`Select ${doc.filename}`}
                  />
                  <span>{doc.filename}</span>
                </label>
              ))}
            </div>
          )}
        </fieldset>

        <button
          type="button"
          disabled={loading || !question.trim()}
          onClick={runTribunal}
          className="mt-3 rounded-md bg-gavel-gold px-4 py-2 text-sm font-medium text-deep-ink disabled:opacity-50"
        >
          {loading ? "Running Tribunal..." : "Run Tribunal"}
        </button>
        {loading && (
          <p className="mt-3 text-sm text-slate-gray">
            The tribunal runs five review stages via the configured LLM. This typically
            takes 30 seconds to 2 minutes.
          </p>
        )}
        {error && (
          <p className="mt-3 text-sm text-overruled-red" role="alert">
            {error}
          </p>
        )}
      </div>

      {result && (
        <>
          <div className="grid gap-4 md:grid-cols-3">
            <div className="rounded-lg border border-paper-line bg-ivory p-4">
              <p className="text-sm text-slate-gray">Tribunal Verdict</p>
              <p
                className={`mt-1 inline-block rounded border px-2 py-1 text-sm font-medium ${verdictColor(result.overall_verdict)}`}
              >
                {result.overall_verdict}
              </p>
            </div>
            <ClaimSupportScoreCard score={result.reliability_score} />
            <div className="rounded-lg border border-paper-line bg-ivory p-4">
              <p className="text-sm text-slate-gray">Claims Reviewed</p>
              <p className="mt-1 text-2xl font-semibold">{result.claims.length}</p>
            </div>
          </div>

          <ContradictionBanner
            count={result.material_contradiction_count}
            contradictions={result.material_contradictions}
            sources={result.retrieved_sources}
            evidenceCatalog={result.evidence_catalog}
          />

          <ClaimSupportBreakdown
            verdictDistribution={result.verdict_distribution}
            unverifiedShare={result.unverified_share}
            overallVerdictPolicyVersion={result.overall_verdict_policy_version}
          />

          {result.effective_configuration && (
            <p className="text-xs text-slate-gray" role="status">
              Run document scope:{" "}
              {result.effective_configuration.document_ids === undefined ||
              result.effective_configuration.document_ids === null
                ? "unrestricted (all documents)"
                : result.effective_configuration.document_ids.length === 0
                  ? "explicitly empty"
                  : `${result.effective_configuration.document_ids.length} selected`}
            </p>
          )}

          <section className="rounded-lg border border-paper-line bg-ivory p-4">
            <h3 className="mb-2 font-semibold">Evidence Locker</h3>
            <div className="space-y-2 text-sm">
              {result.retrieved_sources.map((src) => (
                <div key={src.chunk_id} className="rounded border border-paper-line p-2">
                  <p className="font-medium">
                    {src.filename}
                    {src.page_number ? `, p. ${src.page_number}` : ""}
                  </p>
                  <p className="text-slate-gray">{src.text}</p>
                </div>
              ))}
            </div>
          </section>

          <section className="rounded-lg border border-paper-line bg-ivory p-4">
            <h3 className="mb-2 font-semibold">Witness Answer</h3>
            <p className="text-sm whitespace-pre-wrap">{result.witness_answer.answer_text}</p>
          </section>

          <section className="rounded-lg border border-paper-line bg-ivory p-4">
            <h3 className="mb-2 font-semibold">Prosecutor Objections</h3>
            {(() => {
              const warnings = result.validation_warnings ?? [];
              const prosecutorFailed = warnings.some((w) =>
                PROSECUTOR_FAILURE_CODES.has(w.code)
              );
              const zeroSuccess = warnings.some(
                (w) => w.code === "PROSECUTOR_ZERO_OBJECTIONS"
              );
              if (prosecutorFailed && result.prosecutor_objections.length === 0) {
                return (
                  <p className="text-sm text-overruled-red" role="status">
                    Prosecutor stage failed, returned a malformed response, or
                    had all objections rejected. An empty objection list here is
                    not a successful no-objection outcome.
                  </p>
                );
              }
              if (result.prosecutor_objections.length === 0) {
                return (
                  <p className="text-sm text-slate-gray">
                    {zeroSuccess
                      ? "No objections raised."
                      : "No objections raised."}
                  </p>
                );
              }
              return (
                <ul className="space-y-2 text-sm">
                  {result.prosecutor_objections.map((o) => (
                    <li
                      key={o.objection_id}
                      className="rounded border border-paper-line p-2"
                    >
                      <strong>{o.objection_type}:</strong> {o.explanation}
                    </li>
                  ))}
                </ul>
              );
            })()}
          </section>

          <ValidationWarnings
            warnings={(result.validation_warnings ?? []).filter(
              (w) => !w.code.startsWith("REVISION_")
            )}
          />

          <ClaimDocket
            claims={result.claims}
            verdicts={result.judge_verdict}
            objections={result.prosecutor_objections}
            sources={result.retrieved_sources}
            evidenceCatalog={result.evidence_catalog}
          />

          <FinalRuling
            finalAnswer={result.final_answer}
            validationWarnings={result.validation_warnings}
            validationStatus={result.final_ruling_validation_status}
          />
        </>
      )}
    </div>
  );
}
