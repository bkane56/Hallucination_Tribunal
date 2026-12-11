import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TribunalPanel } from "@/components/tribunal/TribunalPanel";
import { api } from "@/lib/api/client";

vi.mock("@/lib/api/client", () => ({
  api: {
    askTribunal: vi.fn(),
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
    expect(await screen.findByRole("status")).toHaveTextContent(
      /Conservative fallback applied/
    );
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
});
