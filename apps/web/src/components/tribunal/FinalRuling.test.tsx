import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FinalRuling } from "@/components/tribunal/FinalRuling";

describe("FinalRuling", () => {
  it("treats validation fallback as conservative fallback notice", () => {
    render(
      <FinalRuling
        finalAnswer="Insufficient evidence response."
        validationWarnings={[
          {
            code: "REVISION_VALIDATION_FALLBACK",
            message: "Validation failed; not necessarily documentary insufficiency",
          },
        ]}
      />
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      /Conservative fallback applied/
    );
    expect(screen.getByText("REVISION_VALIDATION_FALLBACK")).toBeInTheDocument();
  });

  it("renders the final answer without revision notices when none exist", () => {
    render(<FinalRuling finalAnswer="Grounded final answer." />);
    expect(screen.getByText("Final Ruling")).toBeInTheDocument();
    expect(screen.getByText("Grounded final answer.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Revision notices")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("shows revision notices for REVISION_ warnings", () => {
    render(
      <FinalRuling
        finalAnswer="Corrected answer."
        validationWarnings={[
          {
            code: "REVISION_NEW_CLAIM",
            message: "Removed an ungrounded claim",
          },
          {
            code: "REVISION_CORRECTION_APPLIED",
            message: "Applied bounded correction",
          },
          {
            code: "UNKNOWN_CHUNK_ID",
            message: "Should not appear under Final Ruling",
          },
        ]}
      />
    );
    expect(screen.getByLabelText("Revision notices")).toBeInTheDocument();
    expect(screen.getByText("REVISION_NEW_CLAIM")).toBeInTheDocument();
    expect(screen.getByText("REVISION_CORRECTION_APPLIED")).toBeInTheDocument();
    expect(screen.queryByText("UNKNOWN_CHUNK_ID")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("shows conservative fallback notice when fallback warning is present", () => {
    render(
      <FinalRuling
        finalAnswer="Conservative Final Ruling (validated supported information only):"
        validationWarnings={[
          {
            code: "REVISION_CONSERVATIVE_FALLBACK",
            message: "Applied conservative supported-only fallback (O4)",
          },
        ]}
      />
    );
    expect(screen.getByRole("status")).toHaveTextContent(/Conservative fallback applied/);
    expect(screen.getByText("REVISION_CONSERVATIVE_FALLBACK")).toBeInTheDocument();
  });

  it("presents successful correction without outstanding defect codes", () => {
    render(
      <FinalRuling
        finalAnswer="Corrected grounded answer."
        validationWarnings={[
          {
            code: "REVISION_CORRECTION_APPLIED",
            message:
              "Initial revision contained ungrounded or invalid content that failed validation; bounded correction was applied successfully and resolved those defects",
          },
        ]}
      />
    );
    expect(screen.getByText("REVISION_CORRECTION_APPLIED")).toBeInTheDocument();
    expect(screen.queryByText("REVISION_NEW_CLAIM")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it.each([
    ["validated", "Validated"],
    ["validated_after_correction", "Validated after bounded correction"],
    ["conservative_fallback", "Conservative fallback applied"],
    ["revision_validation_failed", "Revision validation failed"],
    ["judge_citation_validation_failed", "Judge citation validation failed"],
    ["claim_extraction_failed", "Claim extraction failed"],
  ])("shows recorded validation status %s", (status, label) => {
    render(<FinalRuling finalAnswer="Answer." validationStatus={status} />);
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      `Final Ruling validation: ${label}.`
    );
    expect(screen.getByText(/Reported separately from claim/, { exact: false })).toBeInTheDocument();
  });

  it.each([
    ["absent", undefined],
    ["null", null],
    ["unrecognized", "something_new"],
  ])("does not infer validation from missing warnings when status is %s", (_n, status) => {
    render(<FinalRuling finalAnswer="Answer." validationWarnings={[]} validationStatus={status} />);
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      "Validation status not recorded"
    );
    expect(screen.queryByText(/^Validated/)).not.toBeInTheDocument();
  });

  it("keeps specific failure notices alongside a failed status", () => {
    render(
      <FinalRuling
        finalAnswer="The Tribunal could not validate the revised answer after correction."
        validationStatus="revision_validation_failed"
        validationWarnings={[
          {
            code: "REVISION_CONSERVATIVE_FALLBACK",
            message: "Final Revision validation failed after bounded correction.",
          },
        ]}
      />
    );
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      "Revision validation failed"
    );
    expect(
      screen.getByText("Final Revision validation failed after bounded correction.")
    ).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/Conservative fallback applied/);
  });
});
