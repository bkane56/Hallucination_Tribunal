import { describe, expect, it } from "vitest";
import {
  formatReliability,
  formatShare,
  formatValidationStatus,
  isDistributionRecorded,
  looksLikeChunkId,
  resolveSupportingEvidence,
  verdictColor,
} from "@/lib/utils";
import type { EvidenceCatalog, RetrievedSource } from "@/lib/types";

const policyA: RetrievedSource = {
  chunk_id: "chunk-a",
  document_id: "doc-1",
  filename: "policy.md",
  page_number: 1,
  section_title: null,
  text: "Chunk A text.",
  similarity_score: 0.9,
};

const policyB: RetrievedSource = {
  chunk_id: "chunk-b",
  document_id: "doc-2",
  filename: "policy.md",
  page_number: 2,
  section_title: null,
  text: "Chunk B text.",
  similarity_score: 0.8,
};

const uniqueFile: RetrievedSource = {
  chunk_id: "chunk-u",
  document_id: "doc-3",
  filename: "unique-policy.md",
  page_number: 1,
  section_title: null,
  text: "Unique text.",
  similarity_score: 0.7,
};

const catalog: EvidenceCatalog = {
  items: {
    "judge-only": {
      chunk_id: "judge-only",
      document_id: "doc-j",
      filename: "judge.md",
      page_number: 3,
      section_title: null,
      text: "Judge-only evidence.",
      origins: ["judge"],
      query_ids: ["q1"],
      scores: [],
    },
  },
};

describe("verdictColor", () => {
  it("returns teal styling for Supported", () => {
    expect(verdictColor("Supported")).toContain("verdict-teal");
  });

  it("returns amber styling for Partially Supported", () => {
    expect(verdictColor("Partially Supported")).toContain("objection-amber");
  });

  it("returns red styling for Unsupported", () => {
    expect(verdictColor("Unsupported")).toContain("overruled-red");
  });

  it("returns default styling for unknown verdict", () => {
    expect(verdictColor("Unknown")).toContain("charcoal");
  });
});

describe("formatReliability", () => {
  it("formats numeric scores as percentages", () => {
    expect(formatReliability(0.78)).toBe("78%");
  });

  it("returns Not Applicable unchanged", () => {
    expect(formatReliability("Not Applicable")).toBe("Not Applicable");
  });

  it("returns string scores unchanged", () => {
    expect(formatReliability("0.75")).toBe("0.75");
  });
});

describe("looksLikeChunkId", () => {
  it("treats opaque ids as chunk-id-like", () => {
    expect(looksLikeChunkId("chunk-a")).toBe(true);
    expect(looksLikeChunkId("unknown-xyz")).toBe(true);
  });

  it("treats filenames with extensions as legacy filenames", () => {
    expect(looksLikeChunkId("policy.md")).toBe(false);
    expect(looksLikeChunkId("report.pdf")).toBe(false);
  });
});

describe("resolveSupportingEvidence", () => {
  it("resolves exact chunk_id matches first", () => {
    const result = resolveSupportingEvidence(
      [policyA, policyB],
      ["chunk-b"],
      null
    );
    expect(result.status).toBe("resolved");
    expect(result.evidence.map((e) => e.chunk_id)).toEqual(["chunk-b"]);
  });

  it("resolves catalog-only Judge evidence when Witness sources lack the chunk", () => {
    const result = resolveSupportingEvidence(
      [policyA],
      ["judge-only"],
      catalog
    );
    expect(result.status).toBe("resolved");
    expect(result.evidence[0]?.chunk_id).toBe("judge-only");
    expect(result.evidence[0]?.filename).toBe("judge.md");
  });

  it("preserves unique legacy filename matches", () => {
    const result = resolveSupportingEvidence(
      [uniqueFile, policyA],
      ["unique-policy.md"],
      null
    );
    expect(result.status).toBe("resolved");
    expect(result.evidence.map((e) => e.chunk_id)).toEqual(["chunk-u"]);
  });

  it("returns ambiguous when duplicate filenames cannot be disambiguated", () => {
    const result = resolveSupportingEvidence(
      [policyA, policyB],
      ["policy.md"],
      null
    );
    expect(result.status).toBe("ambiguous");
    expect(result.evidence).toEqual([]);
  });

  it("does not fall back to filename for unknown chunk-id-like refs", () => {
    const result = resolveSupportingEvidence(
      [uniqueFile],
      ["unknown-chunk-id"],
      null
    );
    expect(result.status).toBe("unavailable");
    expect(result.evidence).toEqual([]);
  });

  it("returns unavailable for empty supporting sources", () => {
    expect(resolveSupportingEvidence([policyA], [], null).status).toBe(
      "unavailable"
    );
  });
});

describe("isDistributionRecorded", () => {
  it("is false for absent, null and empty distributions", () => {
    expect(isDistributionRecorded(undefined)).toBe(false);
    expect(isDistributionRecorded(null)).toBe(false);
    expect(isDistributionRecorded({})).toBe(false);
  });

  it("is true for a computed all-zero distribution", () => {
    expect(isDistributionRecorded({ Supported: 0, Contradicted: 0 })).toBe(true);
  });
});

describe("formatShare", () => {
  it("formats shares as percentages with at most one decimal", () => {
    expect(formatShare(0)).toBe("0%");
    expect(formatShare(0.5)).toBe("50%");
    expect(formatShare(0.4286)).toBe("42.9%");
    expect(formatShare(1)).toBe("100%");
  });
});

describe("formatValidationStatus", () => {
  it("maps recorded statuses and never infers one", () => {
    expect(formatValidationStatus("validated")).toBe("Validated");
    expect(formatValidationStatus(null)).toBe("Validation status not recorded");
    expect(formatValidationStatus(undefined)).toBe("Validation status not recorded");
    expect(formatValidationStatus("")).toBe("Validation status not recorded");
    expect(formatValidationStatus("unknown")).toBe("Validation status not recorded");
  });
});
