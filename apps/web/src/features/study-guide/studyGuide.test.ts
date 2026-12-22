import { describe, expect, it } from "vitest";
import { studySteps, type StudyEvidence } from "./studySteps";

const empty = {
  media_count: 0,
  label_count: 0,
  schema_count: 0,
  reviewed_count: 0,
  positive_count: 0,
  split_counts: {},
  findings: 0,
} as StudyEvidence;
describe("research guide", () => {
  it("asks for the next missing scientific requirement after restart", () => {
    const steps = studySteps(
      { task: "segment", intent: "train" },
      { ...empty, media_count: 7, label_count: 1, reviewed_count: 7 },
    );
    expect(steps.find((s) => !s.done)?.key).toBe("review");
  });
  it("does not require training or a frozen snapshot to apply an imported model", () => {
    const steps = studySteps(
      { task: "detect", intent: "import" },
      {
        ...empty,
        media_count: 3,
        label_count: 1,
        model_id: "m",
        inference_status: "failed",
      },
    );
    expect(steps.map((s) => s.key)).toEqual([
      "model",
      "media",
      "labels",
      "inference",
    ]);
    expect(steps.find((s) => !s.done)?.key).toBe("inference");
    expect(steps.find((s) => s.key === "inference")?.detail).toMatch(
      /training history is unknown/i,
    );
  });
  it("keeps a completed training job and explicit registration distinct", () => {
    const steps = studySteps(
      { task: "detect", intent: "train" },
      { ...empty, train_status: "completed" },
    );
    expect(steps.find((s) => s.key === "train")?.done).toBe(true);
    expect(steps.find((s) => s.key === "model")?.done).toBe(false);
  });
  it("guides imported native models through their own confirmed landmark order", () => {
    const choice = { task: "pose", intent: "import" } as const;
    const evidence = {
      ...empty,
      model_id: "selected",
      media_count: 1,
      label_count: 1,
      schema_count: 2,
      model_schema_confirmed: false,
    };
    const steps = studySteps(choice, evidence);
    expect(steps.map((s) => s.key)).toEqual([
      "model",
      "media",
      "labels",
      "inference",
    ]);
    expect(steps.find((s) => !s.done)?.title).toBe(
      "Confirm checkpoint anatomy",
    );
    expect(
      studySteps(choice, { ...evidence, model_schema_confirmed: true }).find(
        (s) => !s.done,
      )?.key,
    ).toBe("inference");
  });
});
