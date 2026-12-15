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

  const fallbackWarning = {
    code: "REVISION_CONSERVATIVE_FALLBACK",
    message: "Specific explanation supplied by the Tribunal.",
  };

  it("presents a recorded conservative fallback once, without repeating the status wording", () => {
    render(
      <FinalRuling
        finalAnswer="Conservative Final Ruling."
        validationStatus="conservative_fallback"
        validationWarnings={[fallbackWarning]}
      />
    );
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      "Conservative fallback applied"
    );
    expect(screen.getAllByText(/Conservative fallback applied/)).toHaveLength(1);
    expect(screen.getByRole("status")).toHaveTextContent(
      "This Final Ruling is not the unverified Witness draft; see revision notices below."
    );
    expect(screen.getByRole("status")).not.toHaveTextContent(/Conservative fallback applied/);
    expect(screen.getByText(fallbackWarning.message)).toBeInTheDocument();
  });

  it.each([
    ["revision_validation_failed", "Revision validation failed", "Final Revision validation failed after bounded correction."],
    ["judge_citation_validation_failed", "Judge citation validation failed", "The Judge could not produce valid citations."],
    ["claim_extraction_failed", "Claim extraction failed", "Claim extraction failed; no claims could be adjudicated."],
  ])("shows %s with its specific notice and no generic fallback banner", (status, label, message) => {
    render(
      <FinalRuling
        finalAnswer="The Tribunal could not produce a validated ruling."
        validationStatus={status}
        validationWarnings={[{ code: "REVISION_CONSERVATIVE_FALLBACK", message }]}
      />
    );
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(label);
    expect(screen.queryByText(/Conservative fallback applied/)).not.toBeInTheDocument();
    expect(screen.queryByText(/not the unverified Witness draft/)).not.toBeInTheDocument();
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "The specific cause is listed in the revision notices below."
    );
    expect(screen.getByLabelText("Revision notices")).toBeInTheDocument();
  });

  it("omits the cause pointer for a failure status without revision notices", () => {
    render(<FinalRuling finalAnswer="Answer." validationStatus="revision_validation_failed" />);
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      "Revision validation failed"
    );
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Revision notices")).not.toBeInTheDocument();
  });

  it.each(["validated", "validated_after_correction"])(
    "shows no supplementary note for successful status %s",
    (status) => {
      render(
        <FinalRuling
          finalAnswer="Grounded answer."
          validationStatus={status}
          validationWarnings={[
            {
              code: "REVISION_CORRECTION_APPLIED",
              message: "Bounded correction was applied successfully.",
            },
          ]}
        />
      );
      expect(screen.queryByRole("status")).not.toBeInTheDocument();
      expect(screen.queryByText(/Conservative fallback applied/)).not.toBeInTheDocument();
      expect(screen.getByText("REVISION_CORRECTION_APPLIED")).toBeInTheDocument();
    }
  );

  it("lets a recorded status take precedence over a contradictory legacy fallback warning", () => {
    render(
      <FinalRuling
        finalAnswer="Grounded answer."
        validationStatus="validated"
        validationWarnings={[fallbackWarning]}
      />
    );
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      "Validated"
    );
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getByText(fallbackWarning.message)).toBeInTheDocument();
  });

  it.each([
    ["absent", undefined],
    ["null", null],
    ["unrecognized", "something_new"],
  ])("keeps the legacy fallback banner when structured status is %s", (_n, status) => {
    render(
      <FinalRuling
        finalAnswer="Conservative Final Ruling."
        validationStatus={status}
        validationWarnings={[fallbackWarning]}
      />
    );
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      "Validation status not recorded"
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "Conservative fallback applied. This Final Ruling is not the unverified Witness draft; see revision notices below."
    );
    expect(screen.getByText(fallbackWarning.message)).toBeInTheDocument();
  });

  it("does not treat inherited object keys as a recorded status", () => {
    render(<FinalRuling finalAnswer="Answer." validationStatus="constructor" />);
    expect(screen.getByText(/Final Ruling validation:/).parentElement).toHaveTextContent(
      "Validation status not recorded"
    );
  });
});
