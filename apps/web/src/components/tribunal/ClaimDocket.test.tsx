import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ClaimDocket } from "@/components/tribunal/ClaimDocket";

const claims = [
  {
    claim_id: "c1",
    claim_text: "Approval is required.",
    claim_type: "factual",
    cited_sources: [],
    extracted_from_sentence: "Approval is required for external APIs.",
  },
];

const verdicts = [
  {
    claim_id: "c1",
    verdict: "Supported" as const,
    confidence: 0.92,
    explanation: "Directly supported by policy.",
    supporting_sources: ["chunk-1"],
    recommended_revision: null,
  },
];

const sources = [
  {
    chunk_id: "chunk-1",
    document_id: "doc-1",
    filename: "policy.md",
    page_number: 1,
    section_title: null,
    text: "Approval is required for external APIs.",
    similarity_score: 0.9,
  },
];

const legacyVerdicts = [
  {
    claim_id: "c1",
    verdict: "Supported" as const,
    confidence: 0.92,
    explanation: "Legacy filename cite.",
    supporting_sources: ["policy.md"],
    recommended_revision: null,
  },
];

describe("ClaimDocket", () => {
  it("renders claim docket table headers", () => {
    render(
      <ClaimDocket
        claims={claims}
        verdicts={verdicts}
        objections={[]}
        sources={sources}
      />
    );
    expect(screen.getByText("Claim Docket")).toBeInTheDocument();
    expect(screen.getByText("Claim")).toBeInTheDocument();
    expect(screen.getByText("Verdict")).toBeInTheDocument();
  });

  it("resolves evidence by chunk_id", () => {
    render(
      <ClaimDocket
        claims={claims}
        verdicts={verdicts}
        objections={[]}
        sources={sources}
      />
    );
    expect(screen.getByText("policy.md")).toBeInTheDocument();
  });

  it("falls back to filename for legacy supporting_sources", () => {
    render(
      <ClaimDocket
        claims={claims}
        verdicts={legacyVerdicts}
        objections={[]}
        sources={sources}
      />
    );
    expect(screen.getByText("policy.md")).toBeInTheDocument();
  });

  it("shows ambiguous evidence when duplicate filenames collide", () => {
    const duplicateSources = [
      ...sources,
      {
        chunk_id: "chunk-2",
        document_id: "doc-2",
        filename: "policy.md",
        page_number: 2,
        section_title: null,
        text: "Other chunk.",
        similarity_score: 0.8,
      },
    ];
    render(
      <ClaimDocket
        claims={claims}
        verdicts={legacyVerdicts}
        objections={[]}
        sources={duplicateSources}
      />
    );
    expect(screen.getByText("Ambiguous evidence")).toBeInTheDocument();
  });

  it("does not treat unknown chunk ids as clickable evidence", () => {
    const unknownVerdicts = [
      {
        ...verdicts[0],
        supporting_sources: ["missing-chunk-id"],
      },
    ];
    render(
      <ClaimDocket
        claims={claims}
        verdicts={unknownVerdicts}
        objections={[]}
        sources={sources}
      />
    );
    const cells = screen.getAllByRole("cell");
    expect(cells.some((c) => c.textContent === "—")).toBe(true);
    expect(screen.queryByText("policy.md")).not.toBeInTheDocument();
  });

  it("resolves catalog-only Judge evidence", () => {
    const catalogVerdicts = [
      {
        ...verdicts[0],
        supporting_sources: ["judge-only"],
      },
    ];
    render(
      <ClaimDocket
        claims={claims}
        verdicts={catalogVerdicts}
        objections={[]}
        sources={sources}
        evidenceCatalog={{
          items: {
            "judge-only": {
              chunk_id: "judge-only",
              document_id: "doc-j",
              filename: "judge.md",
              page_number: 1,
              section_title: null,
              text: "Judge text.",
              origins: ["judge"],
              query_ids: ["q"],
              scores: [],
            },
          },
        }}
      />
    );
    expect(screen.getByText("judge.md")).toBeInTheDocument();
  });

  it("expands row details on click", async () => {
    render(
      <ClaimDocket
        claims={claims}
        verdicts={verdicts}
        objections={[]}
        sources={sources}
      />
    );
    await userEvent.click(screen.getByText("Approval is required."));
    expect(screen.getByText(/Original sentence/)).toBeInTheDocument();
  });

  it("shows empty state when no claims", () => {
    render(<ClaimDocket claims={[]} verdicts={[]} objections={[]} sources={[]} />);
    expect(screen.getByText(/No factual claims/)).toBeInTheDocument();
  });

  it("emphasizes Contradicted rows with text and border cues, not color alone", () => {
    render(
      <ClaimDocket
        claims={claims}
        verdicts={[
          {
            claim_id: "c1",
            verdict: "Contradicted" as const,
            confidence: 0.8,
            explanation: "Directly conflicts with policy.",
            supporting_sources: ["chunk-1"],
            recommended_revision: null,
          },
        ]}
        objections={[]}
        sources={sources}
      />
    );
    const row = screen.getByText("Approval is required.").closest("tr");
    expect(row).toHaveAttribute("data-contradicted", "true");
    expect(screen.getByText("Contradicted:")).toBeInTheDocument();
    expect(screen.getByText("Contradicted")).toBeInTheDocument();
    expect(screen.getByText("Approval is required.").className).toContain("border-l-4");
  });

  it("separates the Contradicted prefix from the claim text with whitespace", () => {
    render(
      <ClaimDocket
        claims={claims}
        verdicts={[
          {
            claim_id: "c1",
            verdict: "Contradicted" as const,
            confidence: 0.8,
            explanation: "Directly conflicts with policy.",
            supporting_sources: ["chunk-1"],
            recommended_revision: null,
          },
        ]}
        objections={[]}
        sources={sources}
      />
    );
    const cell = screen.getByText("Approval is required.");
    expect(cell.textContent).toBe("Contradicted: Approval is required.");
  });

  it("does not emphasize non-contradicted rows", () => {
    render(
      <ClaimDocket claims={claims} verdicts={verdicts} objections={[]} sources={sources} />
    );
    const row = screen.getByText("Approval is required.").closest("tr");
    expect(row).not.toHaveAttribute("data-contradicted");
    expect(screen.queryByText("Contradicted:")).not.toBeInTheDocument();
  });
});
