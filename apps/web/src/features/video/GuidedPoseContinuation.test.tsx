import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { GuidedPoseContinuation } from "./GuidedPoseContinuation";
import * as api from "./poseActiveLearningApi";

vi.mock("./poseActiveLearningApi", async () => ({
  ...(await vi.importActual<typeof import("./poseActiveLearningApi")>(
    "./poseActiveLearningApi",
  )),
  getGuidedPoseRound: vi.fn(),
  advanceGuidedPoseRound: vi.fn(),
}));
vi.mock("./videoApi", () => ({ getTrackingModels: vi.fn(async () => []) }));

it("opens the selected active-learning round when first-study training is also visible", async () => {
  const { focusStudyTarget } = await import("../active-learning/GuidedStages");
  const dataset = {
    id: "frozen",
    project_id: "study",
    source_round_id: "round",
  } as api.PoseTrainingDataset;
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <GuidedPoseContinuation
        id="first-study-pose-continuation"
        dataset={dataset}
        datasets={[dataset]}
      />
      <GuidedPoseContinuation
        id="pose-continuation"
        dataset={dataset}
        datasets={[dataset]}
      />
    </QueryClientProvider>,
  );
  const panels = container.querySelectorAll("details");
  expect(panels).toHaveLength(2);
  focusStudyTarget("pose-continuation");
  expect(panels[1]).toHaveFocus();
  expect(panels[0]).not.toHaveAttribute("open");
});

it("explains the native architecture and keeps advanced scientific thresholds available", async () => {
  const dataset = {
    id: "training",
    project_id: "project",
    source_round_id: "round",
    item_count: 2,
  } as api.PoseTrainingDataset;
  vi.mocked(api.getGuidedPoseRound).mockResolvedValue({
    round_id: "round",
    training_job_id: null,
    training_run_id: null,
    training_status: null,
    validation_dataset_id: null,
    evaluation_dataset_id: null,
    candidate_model_id: null,
    comparison_job_id: null,
    comparison_status: null,
    active_model_id: null,
    promotion_gate: null,
    report: null,
    decisions: [],
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <GuidedPoseContinuation dataset={dataset} datasets={[dataset]} />
    </QueryClientProvider>,
  );
  fireEvent.click(
    screen.getByText("Train and compare a native ReefPose candidate"),
  );
  expect(await screen.findByText(/ReefPose-S estimates/)).toBeInTheDocument();
  expect(screen.getByText(/2 reviewed poses/)).toBeInTheDocument();
  const advanced = screen.getByText(
    "Advanced training and evaluation settings",
  );
  expect(advanced.closest("details")).not.toHaveAttribute("open");
  fireEvent.click(advanced);
  expect(screen.getByLabelText("Batch size")).toHaveValue(2);
  expect(screen.getByLabelText("Minimum PCK at 0.1")).toBeVisible();
});

it("keeps a measured zero-PCK candidate ineligible for activation after reopening and allows retention", async () => {
  const dataset = {
    id: "d",
    project_id: "p",
    source_round_id: "r",
    pose_schema_id: "anatomy",
    pose_schema_content_hash: "hash",
  } as api.PoseTrainingDataset;
  const state: api.GuidedPoseState = {
    round_id: "r",
    training_job_id: "j",
    training_run_id: "run",
    training_status: "succeeded",
    validation_dataset_id: "v",
    evaluation_dataset_id: "e",
    candidate_model_id: "new",
    comparison_job_id: "cmp",
    comparison_status: "succeeded",
    active_model_id: "prior",
    decisions: [],
    promotion_gate: {
      eligible: false,
      policy: "reefpose-heldout-localization-v1",
      blockers: ["PCK at 0.1 is below the preregistered minimum"],
    },
    report: {
      report_sha256: "hash",
      exclusions: [],
      warnings: [],
      models: [
        {
          model_id: "new",
          display_name: "Candidate",
          checkpoint_sha256: "digest",
          metrics: {
            matched_visible_count: 8,
            visible_reference_count: 16,
            mean_euclidean_error: 50.96,
            nme: 1.2,
            pck: { "0.1": 0 },
          },
        },
      ],
    },
  };
  vi.mocked(api.getGuidedPoseRound).mockResolvedValue(state);
  vi.mocked(api.advanceGuidedPoseRound).mockResolvedValue({
    ...state,
    decisions: [
      {
        id: "receipt",
        action: "retain",
        reason: "Inadequate localization",
        reviewed_by: "Researcher A",
      },
    ],
  });
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <GuidedPoseContinuation dataset={dataset} datasets={[dataset]} />
    </QueryClientProvider>,
  );
  fireEvent.click(
    screen.getByText("Train and compare a native ReefPose candidate"),
  );
  await screen.findByText(/Promotion criteria failed/);
  fireEvent.change(screen.getByLabelText("Researcher"), {
    target: { value: "Researcher A" },
  });
  fireEvent.change(screen.getByLabelText("Decision reason"), {
    target: { value: "Inadequate localization" },
  });
  expect(
    screen.getByRole("button", { name: "Activate candidate" }),
  ).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Retain current model" }));
  await waitFor(() =>
    expect(api.advanceGuidedPoseRound).toHaveBeenCalledWith("r", "decision", {
      action: "retain",
      expected_active_model_id: "prior",
      reviewed_by: "Researcher A",
      reason: "Inadequate localization",
    }),
  );
});
