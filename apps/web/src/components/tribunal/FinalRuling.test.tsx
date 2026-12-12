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
});
