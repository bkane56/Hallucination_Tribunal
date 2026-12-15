import path from "path";
import { test, expect } from "@playwright/test";

const mockTribunalResult = {
  question: "What does the policy say about external LLM APIs?",
  witness_answer: {
    answer_text: "External LLM APIs require written approval from the security team.",
  },
  prosecutor_objections: [
    {
      objection_id: "obj-1",
      claim_id: "claim-1",
      objection_type: "unsupported",
      explanation: "Needs stronger citation.",
    },
  ],
  judge_verdict: [
    {
      claim_id: "claim-1",
      verdict: "SUSTAINED",
      confidence: 0.82,
      explanation: "Supported by policy text.",
      supporting_sources: ["sample-policy.md"],
    },
  ],
  claims: [
    {
      claim_id: "claim-1",
      claim_text: "External LLM APIs require written approval.",
    },
  ],
  retrieved_sources: [
    {
      chunk_id: "chunk-1",
      filename: "sample-policy.md",
      text: "External LLM APIs require written approval from the security team.",
    },
  ],
  final_answer: "External LLM APIs require written approval from the security team.",
  overall_verdict: "SUSTAINED",
  reliability_score: 0.82,
};

test("upload document on corpus page", async ({ page }) => {
  await page.route("**/documents", async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({ json: { documents: [] } });
      return;
    }
    await route.continue();
  });

  await page.route("**/documents/upload", async (route) => {
    await route.fulfill({
      json: {
        document_id: "doc-1",
        filename: "sample-policy.md",
        status: "indexed",
        chunk_count: 2,
      },
    });
  });

  await page.goto("/corpus");
  await page.getByRole("button", { name: "Choose File" }).click();
  await page
    .getByLabel("Choose document file")
    .setInputFiles(path.join(__dirname, "fixtures/sample-policy.md"));

  await expect(page.getByRole("status")).toContainText("Indexed sample-policy.md");
});

test("ask tribunal and review claim docket", async ({ page }) => {
  await page.route("**/tribunal/ask", async (route) => {
    await route.fulfill({ json: mockTribunalResult });
  });

  await page.goto("/tribunal");
  await page
    .getByLabel("Question for the tribunal")
    .fill("What does the policy say about external LLM APIs?");
  await page.getByRole("button", { name: "Run Tribunal" }).click();

  await expect(page.getByText("Tribunal Verdict")).toBeVisible();
  await expect(page.getByText("SUSTAINED").first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "Claim Docket" })).toBeVisible();
  await expect(page.getByText("External LLM APIs require written approval.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Final Ruling" })).toBeVisible();
  // Historical-shaped response: additive fields are absent, so metadata reads as not recorded.
  await expect(page.getByText("Claim Support Score")).toBeVisible();
  await expect(
    page.getByText("Verdict distribution not recorded for this historical result.")
  ).toBeVisible();
  await expect(page.getByText(/Validation status not recorded/)).toBeVisible();
  // Next.js renders its own empty route announcer alert, so match by content.
  await expect(
    page.getByRole("alert").filter({ hasText: "Contradiction alert" })
  ).toHaveCount(0);
});

test("contradiction banner and distribution for a Phase F result", async ({ page }) => {
  const phaseFResult = {
    ...mockTribunalResult,
    overall_verdict: "Partially Supported",
    judge_verdict: [
      { ...mockTribunalResult.judge_verdict[0], verdict: "Supported" },
      {
        claim_id: "claim-2",
        verdict: "Contradicted",
        confidence: 0.8,
        explanation: "Policy permits external APIs after approval.",
        supporting_sources: ["chunk-1"],
      },
    ],
    claims: [
      ...mockTribunalResult.claims,
      { claim_id: "claim-2", claim_text: "External LLM APIs are banned." },
    ],
    overall_verdict_policy_version: "v2_distribution_aggregate_v1",
    verdict_distribution: {
      Supported: 1,
      "Partially Supported": 0,
      Unsupported: 0,
      Contradicted: 1,
      "Not Enough Evidence": 0,
    },
    unverified_share: 0,
    material_contradiction_count: 1,
    material_contradictions: [
      {
        claim_id: "claim-2",
        claim_text: "External LLM APIs are banned.",
        explanation: "Policy permits external APIs after approval.",
        supporting_sources: ["chunk-1"],
      },
    ],
    final_ruling_validation_status: "validated",
  };
  await page.route("**/tribunal/ask", async (route) => {
    await route.fulfill({ json: phaseFResult });
  });

  await page.goto("/tribunal");
  await page.getByLabel("Question for the tribunal").fill("Are external LLM APIs banned?");
  await page.getByRole("button", { name: "Run Tribunal" }).click();

  await expect(
    page.getByRole("alert").filter({ hasText: "Contradiction alert" })
  ).toContainText("Contradiction alert: 1 claim is");
  await expect(page.getByLabel("Claim support breakdown")).toContainText(
    "Insufficient Evidence Share: 0%"
  );
  await expect(page.locator("p", { hasText: "Final Ruling validation:" })).toContainText(
    "Validated"
  );
});
