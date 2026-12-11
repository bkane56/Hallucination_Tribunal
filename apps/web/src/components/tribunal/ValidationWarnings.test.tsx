import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ValidationWarnings } from "@/components/tribunal/ValidationWarnings";

describe("ValidationWarnings", () => {
  it("renders nothing when warnings are empty", () => {
    const { container } = render(<ValidationWarnings warnings={[]} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("shows count and expandable details for multiple warnings", async () => {
    render(
      <ValidationWarnings
        warnings={[
          {
            code: "UNKNOWN_CHUNK_ID",
            message: "Dropped citation entry not present in authorized evidence",
            chunk_id: "fake-1",
            claim_id: "c1",
          },
          {
            code: "UNAUTHORIZED_CHUNK_ID",
            message: "Dropped citation present in catalog but not authorized",
            chunk_id: "other-agent",
          },
        ]}
      />
    );

    expect(screen.getByLabelText("Validation Warnings")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Validation Warnings \(2\)/ })
    ).toBeInTheDocument();
    expect(screen.queryByText("UNKNOWN_CHUNK_ID")).not.toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: /Validation Warnings \(2\)/ })
    );

    expect(screen.getByText("UNKNOWN_CHUNK_ID")).toBeInTheDocument();
    expect(screen.getByText("UNAUTHORIZED_CHUNK_ID")).toBeInTheDocument();
    expect(screen.getByText(/claim_id: c1/)).toBeInTheDocument();
    expect(screen.getByText(/chunk_id: fake-1/)).toBeInTheDocument();
    expect(screen.queryByText(/body of confidential/i)).not.toBeInTheDocument();
  });
});
