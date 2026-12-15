import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TribunalPanel } from "@/components/tribunal/TribunalPanel";
import { api } from "@/lib/api/client";

vi.mock("@/lib/api/client", () => ({
  api: {
    askTribunal: vi.fn(),
    listDocuments: vi.fn(),
  },
}));

const baseResult = {
  tribunal_result_id: "t1",
  question: "test",
  final_answer: "Final ruling text",
  overall_verdict: "Supported",
  reliability_score: 0.9,
  retrieved_sources: [
    {
      chunk_id: "c1",
      document_id: "d1",
      filename: "policy.md",
      text: "Approval required.",
      similarity_score: 0.9,
    },
  ],
  witness_answer: { answer_text: "Witness text", citations: [] },
  claims: [
    {
      claim_id: "claim-1",
      claim_text: "Approval required.",
      claim_type: "factual",
      cited_sources: [],
      extracted_from_sentence: "Approval required.",
    },
  ],
  prosecutor_objections: [],
  judge_verdict: [
    {
      claim_id: "claim-1",
      verdict: "Supported" as const,
      confidence: 0.9,
      explanation: "Supported",
      supporting_sources: ["policy.md"],
      recommended_revision: null,
    },
  ],
  created_at: new Date().toISOString(),
};

describe("TribunalPanel", () => {
  beforeEach(() => {
    vi.mocked(api.askTribunal).mockReset();
    vi.mocked(api.listDocuments).mockReset();
    vi.mocked(api.listDocuments).mockResolvedValue({
      documents: [
        {
          document_id: "doc-a",
          filename: "policy.md",
          file_type: "md",
          chunk_count: 1,
          status: "indexed",
          created_at: new Date().toISOString(),
          updated_at: new Date().toISOString(),
        },
      ],
    });
  });

  it("runs tribunal and shows final ruling", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({ ...baseResult });
    render(<TribunalPanel />);
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "Are external APIs allowed?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));
    expect(await screen.findByText("Final Ruling")).toBeInTheDocument();
    expect(screen.getByText("Final ruling text")).toBeInTheDocument();
    expect(screen.getByText("Claim Docket")).toBeInTheDocument();
  });

  it("does not show Validation Warnings for legacy results without the field", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({ ...baseResult });
    render(<TribunalPanel />);
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "legacy?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));
    expect(await screen.findByText("Final Ruling")).toBeInTheDocument();
    expect(screen.queryByLabelText("Validation Warnings")).not.toBeInTheDocument();
  });

  it("does not show Validation Warnings when the array is empty", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({
      ...baseResult,
      validation_warnings: [],
    });
    render(<TribunalPanel />);
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "empty warnings?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));
    expect(await screen.findByText("Final Ruling")).toBeInTheDocument();
    expect(screen.queryByLabelText("Validation Warnings")).not.toBeInTheDocument();
  });

  it("surfaces multiple validation warnings from the API response", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({
      ...baseResult,
      validation_warnings: [
        {
          code: "UNKNOWN_CHUNK_ID",
          message: "Dropped witness_citations entry not present in authorized evidence",
          chunk_id: "fabricated",
        },
        {
          code: "UNAUTHORIZED_CHUNK_ID",
          message: "Dropped supporting_sources entry present in catalog but not authorized",
          claim_id: "claim-1",
          chunk_id: "judge-only",
        },
      ],
    });
    render(<TribunalPanel />);
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "warnings?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));

    expect(
      await screen.findByRole("button", { name: /Validation Warnings \(2\)/ })
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: /Validation Warnings \(2\)/ })
    );
    expect(screen.getByText("UNKNOWN_CHUNK_ID")).toBeInTheDocument();
    expect(screen.getByText("UNAUTHORIZED_CHUNK_ID")).toBeInTheDocument();
    expect(screen.getByText(/chunk_id: fabricated/)).toBeInTheDocument();
    expect(screen.getByText(/claim_id: claim-1/)).toBeInTheDocument();
  });

  it("distinguishes prosecutor failure from successful no-objection", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({
      ...baseResult,
      prosecutor_objections: [],
      validation_warnings: [
        {
          code: "PROSECUTOR_LLM_FAILED",
          message: "Prosecutor LLM failed after retry: TimeoutError",
        },
      ],
    });
    render(<TribunalPanel />);
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "prosecutor fail?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));
    expect(
      await screen.findByText(/Prosecutor stage failed, returned a malformed response/)
    ).toBeInTheDocument();
    expect(screen.queryByText("No objections raised.")).not.toBeInTheDocument();
  });

  it("does not treat wholly rejected objections as no-objection success", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({
      ...baseResult,
      prosecutor_objections: [],
      validation_warnings: [
        {
          code: "PROSECUTOR_ALL_OBJECTIONS_REJECTED",
          message: "none valid",
        },
      ],
    });
    render(<TribunalPanel />);
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "rejected?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));
    expect(
      await screen.findByText(/all objections rejected/)
    ).toBeInTheDocument();
    expect(screen.queryByText("No objections raised.")).not.toBeInTheDocument();
  });

  it("sends undefined document_ids for all-documents mode by default", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({ ...baseResult });
    render(<TribunalPanel />);
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "scope all?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));
    await screen.findByText("Final Ruling");
    expect(api.askTribunal).toHaveBeenCalledWith("scope all?", undefined);
  });

  it("sends empty document_ids when no-documents mode is selected", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({ ...baseResult });
    render(<TribunalPanel />);
    await userEvent.click(screen.getByLabelText("Select no documents"));
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "scope none?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));
    await screen.findByText("Final Ruling");
    expect(api.askTribunal).toHaveBeenCalledWith("scope none?", []);
  });

  it("sends selected document ids when selection mode is used", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({ ...baseResult });
    render(<TribunalPanel />);
    await userEvent.click(screen.getByLabelText("Search selected documents"));
    await userEvent.click(await screen.findByLabelText("Select policy.md"));
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "scope selected?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));
    await screen.findByText("Final Ruling");
    expect(api.askTribunal).toHaveBeenCalledWith("scope selected?", ["doc-a"]);
  });

  it("shows revision fallback notice under Final Ruling", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({
      ...baseResult,
      final_answer: "Conservative Final Ruling (validated supported information only):",
      validation_warnings: [
        {
          code: "REVISION_CONSERVATIVE_FALLBACK",
          message: "Applied conservative supported-only fallback (O4)",
        },
      ],
    });
    render(<TribunalPanel />);
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "fallback?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));
    expect(
      await screen.findByText(/Conservative fallback applied\. This Final Ruling/)
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Revision notices")).toBeInTheDocument();
    expect(screen.getByText("REVISION_CONSERVATIVE_FALLBACK")).toBeInTheDocument();
    expect(screen.queryByLabelText("Validation Warnings")).not.toBeInTheDocument();
  });

  it("keeps general warnings in the panel and revision warnings only under Final Ruling", async () => {
    vi.mocked(api.askTribunal).mockResolvedValue({
      ...baseResult,
      validation_warnings: [
        {
          code: "UNKNOWN_CHUNK_ID",
          message: "Dropped witness citation",
          chunk_id: "fabricated",
        },
        {
          code: "REVISION_CORRECTION_APPLIED",
          message:
            "Initial revision contained ungrounded content; correction resolved those defects",
        },
      ],
    });
    render(<TribunalPanel />);
    await userEvent.type(
      screen.getByLabelText("Question for the tribunal"),
      "dedupe?"
    );
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));

    expect(
      await screen.findByRole("button", { name: /Validation Warnings \(1\)/ })
    ).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: /Validation Warnings \(1\)/ })
    );
    expect(screen.getByText("UNKNOWN_CHUNK_ID")).toBeInTheDocument();

    const revisionNotices = screen.getByLabelText("Revision notices");
    expect(revisionNotices).toHaveTextContent("REVISION_CORRECTION_APPLIED");
    expect(revisionNotices).not.toHaveTextContent("UNKNOWN_CHUNK_ID");
    expect(screen.getAllByText("REVISION_CORRECTION_APPLIED")).toHaveLength(1);
  });

  async function runTribunalWith(result: Record<string, unknown>) {
    vi.mocked(api.askTribunal).mockResolvedValue(result as never);
    render(<TribunalPanel />);
    await userEvent.type(screen.getByLabelText("Question for the tribunal"), "scoring?");
    await userEvent.click(screen.getByRole("button", { name: "Run Tribunal" }));
    await screen.findByText("Final Ruling");
  }

  const computedDistribution = {
    Supported: 1,
    "Partially Supported": 0,
    Unsupported: 0,
    Contradicted: 1,
    "Not Enough Evidence": 2,
  };

  it("shows Claim Support Score, disclosure, distribution and share for new results", async () => {
    await runTribunalWith({
      ...baseResult,
      overall_verdict: "Partially Supported",
      reliability_score: 0.45,
      verdict_distribution: computedDistribution,
      unverified_share: 0.5,
      material_contradiction_count: 0,
      material_contradictions: [],
      overall_verdict_policy_version: "v2_distribution_aggregate_v1",
      reliability_scoring_version: "legacy_v1_mean",
      final_ruling_validation_status: "validated",
    });
    expect(screen.getByText("Claim Support Score")).toBeInTheDocument();
    expect(screen.queryByText("Reliability Score")).not.toBeInTheDocument();
    expect(
      screen.getByText(
        "Heuristic based on adjudicated claims. Does not measure factual accuracy, answer completeness, or question relevance."
      )
    ).toBeInTheDocument();
    const breakdown = screen.getByLabelText("Claim support breakdown");
    expect(breakdown).toHaveTextContent("Insufficient Evidence Share: 50%");
    expect(breakdown).toHaveTextContent("Overall verdict policy: v2_distribution_aggregate_v1");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      "Validated"
    );
  });

  it("shows a contradiction banner even when the overall verdict is Partially Supported", async () => {
    await runTribunalWith({
      ...baseResult,
      overall_verdict: "Partially Supported",
      reliability_score: 0.5,
      verdict_distribution: { ...computedDistribution, "Not Enough Evidence": 0 },
      unverified_share: 0,
      material_contradiction_count: 1,
      material_contradictions: [
        {
          claim_id: "claim-1",
          claim_text: "Approval is not required.",
          explanation: "Policy requires approval.",
          supporting_sources: ["c1"],
        },
      ],
      overall_verdict_policy_version: "v2_distribution_aggregate_v1",
    });
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Approval is not required.");
    expect(alert).toHaveTextContent("Evidence: policy.md");
    expect(screen.getAllByText("Partially Supported").length).toBeGreaterThan(0);
  });

  it("renders historical responses without additive fields as not recorded", async () => {
    await runTribunalWith({ ...baseResult });
    expect(screen.getByText("Claim Support Score")).toBeInTheDocument();
    expect(screen.getByText("90%")).toBeInTheDocument();
    const breakdown = screen.getByLabelText("Claim support breakdown");
    expect(breakdown).toHaveTextContent(
      "Verdict distribution not recorded for this historical result."
    );
    expect(breakdown).toHaveTextContent("Insufficient Evidence Share: Not recorded");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      "Validation status not recorded"
    );
  });

  it("does not treat a premature policy stamp or null count as computed metadata", async () => {
    await runTribunalWith({
      ...baseResult,
      overall_verdict_policy_version: "v2_distribution_aggregate_v1",
      verdict_distribution: {},
      material_contradiction_count: null,
      unverified_share: null,
    });
    const breakdown = screen.getByLabelText("Claim support breakdown");
    expect(breakdown).not.toHaveTextContent("v2_distribution_aggregate_v1");
    expect(breakdown).toHaveTextContent("not recorded");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("presents a failed Final Revision separately from claim support", async () => {
    await runTribunalWith({
      ...baseResult,
      final_answer: "The Tribunal could not validate the revised answer after correction.",
      verdict_distribution: { ...computedDistribution, Contradicted: 0, "Not Enough Evidence": 0, Unsupported: 0 },
      unverified_share: 0,
      material_contradiction_count: 0,
      overall_verdict_policy_version: "v2_distribution_aggregate_v1",
      final_ruling_validation_status: "revision_validation_failed",
      validation_warnings: [
        {
          code: "REVISION_CONSERVATIVE_FALLBACK",
          message: "Final Revision validation failed after bounded correction.",
        },
      ],
    });
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      "Revision validation failed"
    );
    expect(
      screen.getByText("Final Revision validation failed after bounded correction.")
    ).toBeInTheDocument();
    // Claim-support metrics are unaffected by Final Revision status.
    expect(screen.getByLabelText("Claim support breakdown")).toHaveTextContent(
      "Insufficient Evidence Share: 0%"
    );
  });

  it("does not display completeness or relevance assessments", async () => {
    await runTribunalWith({ ...baseResult });
    expect(screen.queryByText(/relevance score|completeness score/i)).not.toBeInTheDocument();
  });
});
