import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ContradictionBanner } from "@/components/tribunal/ContradictionBanner";

const sources = [
  {
    chunk_id: "chunk-1",
    document_id: "doc-1",
    filename: "policy.md",
    page_number: 1,
    section_title: null,
    text: "External APIs may be used after approval.",
    similarity_score: 0.9,
  },
];

const contradiction = {
  claim_id: "c1",
  claim_text: "External APIs are banned.",
  explanation: "Policy permits APIs after approval.",
  supporting_sources: ["chunk-1"],
};

describe("ContradictionBanner", () => {
  it.each([
    ["undefined count and list", undefined, undefined],
    ["null count (historical)", null, []],
    ["zero count", 0, []],
  ])("renders nothing for %s", (_name, count, list) => {
    const { container } = render(
      <ContradictionBanner count={count} contradictions={list} sources={sources} />
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("renders an alert with heading text, claim, reasoning and resolved evidence", () => {
    render(
      <ContradictionBanner count={1} contradictions={[contradiction]} sources={sources} />
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveAccessibleName(/Contradiction alert: 1 claim is contradicted/);
    expect(alert).toHaveTextContent("External APIs are banned.");
    expect(alert).toHaveTextContent("Policy permits APIs after approval.");
    expect(alert).toHaveTextContent("Evidence: policy.md");
    // Non-color cue: explicit text and a heavier border class.
    expect(alert.className).toContain("border-2");
  });

  it("pluralizes and lists every contradiction", () => {
    render(
      <ContradictionBanner
        count={2}
        contradictions={[
          contradiction,
          { ...contradiction, claim_id: "c2", claim_text: "No review is needed." },
        ]}
        sources={sources}
      />
    );
    expect(screen.getByRole("alert")).toHaveAccessibleName(/2 claims are contradicted/);
    expect(screen.getAllByText("Contradicted claim:")).toHaveLength(2);
  });

  it("falls back to the list length when the count is absent", () => {
    render(<ContradictionBanner contradictions={[contradiction]} sources={sources} />);
    expect(screen.getByRole("alert")).toHaveAccessibleName(/1 claim is contradicted/);
  });

  it("still reports the count when no detail list is present", () => {
    render(<ContradictionBanner count={3} contradictions={null} sources={sources} />);
    expect(screen.getByRole("alert")).toHaveAccessibleName(/3 claims are contradicted/);
    expect(screen.queryByText("Contradicted claim:")).not.toBeInTheDocument();
  });

  it("resolves evidence from the catalog and reports unresolved or ambiguous references", () => {
    render(
      <ContradictionBanner
        count={3}
        contradictions={[
          { ...contradiction, claim_id: "a", supporting_sources: ["cat-1"] },
          { ...contradiction, claim_id: "b", supporting_sources: ["missing-chunk"] },
          { ...contradiction, claim_id: "c", supporting_sources: ["dup.md"] },
        ]}
        sources={[
          { ...sources[0], chunk_id: "x1", filename: "dup.md" },
          { ...sources[0], chunk_id: "x2", filename: "dup.md" },
        ]}
        evidenceCatalog={{
          items: {
            "cat-1": {
              chunk_id: "cat-1",
              document_id: "doc-9",
              filename: "catalog-policy.md",
              text: "Catalog text.",
              origins: ["judge"],
              query_ids: [],
              scores: [],
            },
          },
        }}
      />
    );
    expect(screen.getByText(/catalog-policy\.md/)).toBeInTheDocument();
    expect(screen.getByText(/could not be resolved/)).toBeInTheDocument();
    expect(screen.getByText(/Ambiguous evidence reference/)).toBeInTheDocument();
  });
});
