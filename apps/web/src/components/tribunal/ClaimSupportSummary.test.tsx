import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  ClaimSupportBreakdown,
  ClaimSupportScoreCard,
} from "@/components/tribunal/ClaimSupportSummary";

const DISCLOSURE =
  "Heuristic based on adjudicated claims. Does not measure factual accuracy, answer completeness, or question relevance.";

const computed = {
  Supported: 2,
  "Partially Supported": 0,
  Unsupported: 1,
  Contradicted: 1,
  "Not Enough Evidence": 3,
};

describe("ClaimSupportScoreCard", () => {
  it("labels the score Claim Support Score with the required disclosure", () => {
    render(<ClaimSupportScoreCard score={0.45} />);
    expect(screen.getByText("Claim Support Score")).toBeInTheDocument();
    expect(screen.queryByText(/Reliability/)).not.toBeInTheDocument();
    expect(screen.getByText("45%")).toBeInTheDocument();
    expect(screen.getByText(DISCLOSURE)).toBeInTheDocument();
  });

  it("associates the disclosure with the score for assistive technology", () => {
    render(<ClaimSupportScoreCard score={0.45} />);
    const value = screen.getByText("45%");
    const describedBy = value.getAttribute("aria-describedby");
    expect(describedBy).toBeTruthy();
    expect(document.getElementById(describedBy as string)).toHaveTextContent(DISCLOSURE);
  });

  it("keeps the legacy Not Applicable value for empty results", () => {
    render(<ClaimSupportScoreCard score="Not Applicable" />);
    expect(screen.getByText("Not Applicable")).toBeInTheDocument();
    expect(screen.getByText(DISCLOSURE)).toBeInTheDocument();
  });

  it("does not claim completeness or relevance assessments", () => {
    render(<ClaimSupportScoreCard score={0.9} />);
    expect(screen.queryByText(/relevance score|completeness score/i)).not.toBeInTheDocument();
  });
});

describe("ClaimSupportBreakdown", () => {
  it("shows every verdict count including zeros and the Insufficient Evidence Share", () => {
    render(
      <ClaimSupportBreakdown
        verdictDistribution={computed}
        unverifiedShare={0.4286}
        overallVerdictPolicyVersion="v2_distribution_aggregate_v1"
      />
    );
    const region = screen.getByLabelText("Claim support breakdown");
    for (const [label, count] of Object.entries(computed)) {
      const term = within(region).getByText(label);
      expect(term.parentElement).toHaveTextContent(String(count));
    }
    expect(region).toHaveTextContent("Insufficient Evidence Share: 42.9%");
    expect(region).toHaveTextContent("Overall verdict policy: v2_distribution_aggregate_v1");
  });

  it("shows computed zero counts as zero for an empty result and share not applicable", () => {
    render(
      <ClaimSupportBreakdown
        verdictDistribution={{
          Supported: 0,
          "Partially Supported": 0,
          Unsupported: 0,
          Contradicted: 0,
          "Not Enough Evidence": 0,
        }}
        unverifiedShare={null}
        overallVerdictPolicyVersion="v2_distribution_aggregate_v1"
      />
    );
    const region = screen.getByLabelText("Claim support breakdown");
    expect(within(region).getByText("Supported").parentElement).toHaveTextContent("0");
    expect(region).toHaveTextContent("Not applicable (no adjudicated claims)");
    expect(region).not.toHaveTextContent("Not recorded");
  });

  it.each([
    ["absent", undefined],
    ["empty object", {}],
    ["null", null],
  ])("reports a %s distribution as not recorded, never as zeros", (_name, distribution) => {
    render(
      <ClaimSupportBreakdown
        verdictDistribution={distribution}
        unverifiedShare={null}
        overallVerdictPolicyVersion={null}
      />
    );
    const region = screen.getByLabelText("Claim support breakdown");
    expect(region).toHaveTextContent(
      "Verdict distribution not recorded for this historical result."
    );
    expect(within(region).queryByText("Supported")).not.toBeInTheDocument();
    expect(region).toHaveTextContent("Insufficient Evidence Share: Not recorded");
    expect(region).toHaveTextContent(
      "Distribution-based overall verdict aggregation was not recorded for this result."
    );
  });

  it("does not treat a premature policy stamp as proof when the distribution is absent", () => {
    render(
      <ClaimSupportBreakdown
        verdictDistribution={{}}
        unverifiedShare={undefined}
        overallVerdictPolicyVersion="v2_distribution_aggregate_v1"
      />
    );
    const region = screen.getByLabelText("Claim support breakdown");
    expect(region).not.toHaveTextContent("v2_distribution_aggregate_v1");
    expect(region).toHaveTextContent("was not recorded for this result");
  });

  it("renders a missing count within a recorded distribution as a dash, not zero", () => {
    render(
      <ClaimSupportBreakdown
        verdictDistribution={{ Supported: 1 }}
        unverifiedShare={0}
        overallVerdictPolicyVersion="v2_distribution_aggregate_v1"
      />
    );
    const region = screen.getByLabelText("Claim support breakdown");
    expect(within(region).getByText("Contradicted").parentElement).toHaveTextContent("\u2014");
    expect(region).toHaveTextContent("Insufficient Evidence Share: 0%");
  });
});
