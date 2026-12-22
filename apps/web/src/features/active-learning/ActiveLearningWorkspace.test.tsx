import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Project } from "../../api/client";
import * as clientApi from "../../api/client";
import { ActiveLearningWorkspace } from "./ActiveLearningWorkspace";
import * as activeApi from "./activeLearningApi";

vi.mock("../../api/client", async () => {
  const actual =
    await vi.importActual<typeof import("../../api/client")>(
      "../../api/client",
    );
  return {
    ...actual,
    getDatasetVersions: vi.fn(),
    getModels: vi.fn(),
    getTrainingRuns: vi.fn(),
  };
});

vi.mock("./activeLearningApi", async () => {
  const actual = await vi.importActual<typeof import("./activeLearningApi")>(
    "./activeLearningApi",
  );
  return {
    ...actual,
    getActiveLearningRounds: vi.fn(),
    getActiveLearningFeedback: vi.fn(),
    request: vi.fn(),
    createActiveLearningRound: vi.fn(),
  };
});

vi.mock("../advanced-providers/AdvancedProviderWorkspace", () => ({
  AdvancedProviderWorkspace: () => <div>Advanced providers</div>,
}));

vi.mock("../interoperability/InteroperabilityWorkspace", () => ({
  InteroperabilityWorkspace: () => <div>Interoperability</div>,
}));

vi.mock("../workflow-graphs/WorkflowGraphWorkspace", () => ({
  WorkflowGraphWorkspace: () => <div>Workflow graphs</div>,
}));

const project: Project = {
  id: "project-1",
  name: "Coral active learning",
  slug: "coral-active-learning",
  description: null,
  storage_root: "projects/project-1",
  default_annotation_type: "bbox",
  georeference_height_offset_m: 0,
  georeference_height_evidence: null,
  created_at: "2026-08-08T00:00:00Z",
  updated_at: "2026-08-08T00:00:00Z",
  archived_at: null,
  label_classes: [],
};

function renderWorkspace(
  onOpenReviewQueue = vi.fn(),
  onOpenTrainingDraft = vi.fn(),
  onOpenPredictionWorkspace = vi.fn(),
  queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  }),
) {
  return render(
    <QueryClientProvider client={queryClient}>
      <ActiveLearningWorkspace
        project={project}
        onOpenReviewQueue={onOpenReviewQueue}
        onOpenTrainingDraft={onOpenTrainingDraft}
        onOpenPredictionWorkspace={onOpenPredictionWorkspace}
      />
    </QueryClientProvider>,
  );
}

describe("ActiveLearningWorkspace", () => {
  beforeEach(() => {
    vi.mocked(clientApi.getDatasetVersions).mockResolvedValue([]);
    vi.mocked(clientApi.getModels).mockResolvedValue([]);
    vi.mocked(activeApi.getActiveLearningRounds).mockResolvedValue([
      {
        id: "round-1",
        project_id: project.id,
        dataset_version_id: null,
        review_queue_id: "queue-1234567890",
        name: "Uncertain coral round",
        strategy: "uncertainty",
        status: "complete",
        requested_size: 1,
        selected_count: 1,
        model_ids_json: [],
        strategy_config_json: {},
        selection_manifest_json: {
          items: [
            {
              image_id: "image-1234567890",
              queue_item_id: "queue-item-1",
              rank_position: 1,
              score: 0.91,
              input_checksum: "a".repeat(64),
              reason_summary: "Low model confidence made this image uncertain.",
              score_breakdown: [{ signal: "low_mean_confidence" }],
              signal_values: { low_mean_confidence: 0.85 },
            },
          ],
        },
        selection_sha256: "b".repeat(64),
        feedback_summary_json: {
          feedback_dataset_version_id: "dataset-1234567890",
        },
        created_by: "local_user",
        created_at: "2026-08-08T00:00:00Z",
        completed_at: "2026-08-08T01:00:00Z",
      },
    ]);
    vi.mocked(activeApi.getActiveLearningFeedback).mockResolvedValue({
      round_id: "round-1",
      status: "complete",
      selected_count: 1,
      pending_count: 0,
      in_progress_count: 0,
      completed_count: 1,
      skipped_count: 0,
      completion_fraction: 1,
      prediction_review_counts: { detection_accepted: 1 },
      feedback_dataset_version_id: "dataset-1234567890",
      feedback_manifest_sha256: "c".repeat(64),
    });
  });

  it("explains the ten guided stages without treating setup as completed review", async () => {
    renderWorkspace();
    fireEvent.change(await screen.findByLabelText("Acquisition workflow"), {
      target: { value: "detect" },
    });
    const guide = await screen.findByRole("navigation", {
      name: "Guided study stages",
    });
    expect(guide.querySelectorAll("li")).toHaveLength(10);
    expect(guide.querySelector('[aria-current="step"]')).toHaveTextContent(
      "Select model",
    );
    expect(guide).toHaveTextContent("Approve or reject promotion");
    expect(guide).toHaveTextContent("Begin the next round");
  });

  it("keeps the acquisition setup across the Gallery handoff", async () => {
    const cache = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const gallery = vi.fn();
    vi.mocked(clientApi.getModels).mockResolvedValue([
      {
        id: "d",
        task: "detect",
        purpose: "detector",
        provider_name: "ultralytics",
        sha256: "d".repeat(64),
        display_name: "Known boxes",
      },
    ] as Awaited<ReturnType<typeof clientApi.getModels>>);
    const ui = renderWorkspace(vi.fn(), vi.fn(), gallery, cache);
    fireEvent.change(await screen.findByLabelText("Acquisition workflow"), {
      target: { value: "detect" },
    });
    await screen.findByRole("option", { name: /Known boxes/ });
    fireEvent.change(screen.getByLabelText("Incumbent checkpoint"), {
      target: { value: "d" },
    });
    fireEvent.click(
      screen.getByRole("button", {
        name: "Choose acquisition images in Gallery",
      }),
    );
    expect(gallery).toHaveBeenCalledWith("d");
    ui.unmount();
    renderWorkspace(vi.fn(), vi.fn(), gallery, cache);
    expect(await screen.findByLabelText("Incumbent checkpoint")).toHaveValue(
      "d",
    );
    expect(activeApi.createActiveLearningRound).not.toHaveBeenCalled();
  });

  it("keeps review current when completed queue items still need verification", async () => {
    const round = (await activeApi.getActiveLearningRounds(project.id))[0];
    vi.mocked(activeApi.getActiveLearningRounds).mockResolvedValue([
      {
        ...round,
        status: "open",
        strategy_config_json: {
          guided: {
            task: "detect",
            incumbent_model_id: "model",
            training_parent_version_id: "parent",
          },
        },
        feedback_summary_json: {},
      },
    ]);
    const feedback = await activeApi.getActiveLearningFeedback(round.id);
    vi.mocked(activeApi.getActiveLearningFeedback).mockResolvedValue({
      ...feedback,
      status: "open",
      completed_count: 1,
      reviewed_completed_image_count: 0,
    });
    renderWorkspace();
    const guide = await screen.findByRole("navigation", {
      name: "Guided study stages",
    });
    await waitFor(() =>
      expect(guide).toHaveTextContent("1 selected · 0 reviewed · 1 remaining"),
    );
    expect(guide.querySelector('[aria-current="step"]')).toHaveTextContent(
      "Review annotations",
    );
  });

  it("shows strategy guidance, acquisition reasons, and feedback dataset lineage", async () => {
    const open = vi.fn();
    renderWorkspace(open);

    expect(await screen.findByText("Active learning")).toBeInTheDocument();
    expect(screen.getByText("Input dataset")).toBeInTheDocument();
    expect(screen.getByText("Model filter")).toBeInTheDocument();
    expect(screen.getByText("Why these images?")).toBeInTheDocument();
    expect(
      await screen.findByText(
        "Low model confidence made this image uncertain.",
      ),
    ).toBeInTheDocument();
    expect(await screen.findByText("Feedback dataset")).toBeInTheDocument();
    expect(screen.getByText("Dataset manifest")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open Review Queue" }));
    expect(open).toHaveBeenCalledWith("queue-1234567890", undefined);
    expect(
      screen.getByRole("button", {
        name: "Complete round + snapshot feedback",
      }),
    ).toBeDisabled();
  });
  it("offers promotion only for an undeployed mask comparison after rollback", async () => {
    const previous = (await activeApi.getActiveLearningRounds(project.id))[0];
    const guide = {
      task: "segment" as const,
      incumbent_model_id: "incumbent",
      training_parent_version_id: "parent",
    };
    vi.mocked(activeApi.getActiveLearningRounds).mockResolvedValue([
      {
        ...previous,
        strategy_config_json: { guided: guide },
        feedback_summary_json: {
          guided_training: {
            ...guide,
            training_dataset_version_id: "prepared",
            training_manifest_sha256: "a".repeat(64),
            training_draft_id: "draft",
            feedback_dataset_version_id: "reviewed",
          },
        },
      },
    ]);
    vi.mocked(clientApi.getTrainingRuns).mockResolvedValue([]);
    vi.mocked(activeApi.request).mockResolvedValue({
      evaluation_ids: ["deployed", "unused"],
      deployment_ids: { deployed: "original-deployment" },
    });
    const cache = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    });
    for (const id of ["deployed", "unused"]) {
      cache.setQueryData(["guided-validation", project.id, id], {
        status: "completed",
        request_json: { candidate_model_id: "successor" },
        result_json: { promotion_eligible: true },
      });
    }
    renderWorkspace(vi.fn(), vi.fn(), vi.fn(), cache);
    await screen.findByText("Validation completed");
    expect(
      screen.queryByRole("button", { name: "Promote candidate" }),
    ).toBeNull();
    expect(
      screen.getByText(/This mask comparison was previously deployed/),
    ).toBeVisible();
    fireEvent.change(screen.getByLabelText("Validation comparison"), {
      target: { value: "unused" },
    });
    expect(
      await screen.findByRole("button", { name: "Promote candidate" }),
    ).toBeVisible();
  });

  it("reopens a prepared mask study, linked training and its recorded next-round decision", async () => {
    const previous = (await activeApi.getActiveLearningRounds(project.id))[0];
    const guide = {
      task: "segment" as const,
      incumbent_model_id: "seg-r0",
      training_parent_version_id: "seed",
    };
    vi.mocked(clientApi.getDatasetVersions).mockResolvedValue([
      { id: "seed", name: "Original", status: "complete", version_number: 1 },
      {
        id: "training-one",
        name: "Prepared study",
        status: "complete",
        version_number: 3,
      },
    ] as Awaited<ReturnType<typeof clientApi.getDatasetVersions>>);
    vi.mocked(clientApi.getModels).mockResolvedValue([
      {
        id: "seg-r0",
        display_name: "Starting masks",
        task: "segment",
        purpose: "segmenter",
        provider_name: "ultralytics",
        sha256: "a".repeat(64),
        metadata_json: {},
      },
      {
        id: "det-r0",
        display_name: "Starting boxes",
        task: "detect",
        purpose: "detector",
        provider_name: "ultralytics",
        sha256: "b".repeat(64),
        metadata_json: {},
      },
    ] as Awaited<ReturnType<typeof clientApi.getModels>>);
    vi.mocked(clientApi.getTrainingRuns).mockResolvedValue([]);
    vi.mocked(activeApi.request).mockResolvedValue({
      evaluation_ids: [],
      deployment_ids: {},
    });
    vi.mocked(activeApi.getActiveLearningRounds).mockResolvedValue([
      {
        ...previous,
        strategy_config_json: { guided: guide },
        feedback_summary_json: {
          guided_training: {
            ...guide,
            training_dataset_version_id: "training-one",
            training_manifest_sha256: "d".repeat(64),
            training_draft_id: "draft-one",
            feedback_dataset_version_id: "additions-one",
          },
          guided_decisions: [
            {
              model_id: "seg-r0",
              reviewer: "Researcher",
              reason: "Retained after validation",
              action: "retain",
            },
          ],
        },
      },
    ]);
    const open = vi.fn();
    renderWorkspace(vi.fn(), open);
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Open successor training draft",
      }),
    );
    expect(open).toHaveBeenCalledWith("draft-one");
    expect(
      screen.getByRole("button", { name: "Retain incumbent" }),
    ).toBeDisabled();
    fireEvent.click(
      screen.getByRole("button", { name: "Set up next acquisition round" }),
    );
    expect(screen.getByLabelText("Frozen training parent")).toHaveValue(
      "training-one",
    );
    expect(screen.getByLabelText("Incumbent checkpoint")).toHaveValue("seg-r0");
    expect(
      screen.queryByRole("option", { name: /Starting boxes/ }),
    ).not.toBeInTheDocument();
    expect(activeApi.createActiveLearningRound).not.toHaveBeenCalled();
    vi.mocked(activeApi.createActiveLearningRound).mockResolvedValue(previous);
    fireEvent.click(screen.getByRole("button", { name: "Create round" }));
    await waitFor(() =>
      expect(activeApi.createActiveLearningRound).toHaveBeenCalledWith(
        project.id,
        expect.objectContaining({
          model_ids: ["seg-r0"],
          guided: {
            task: "segment",
            previous_round_id: "round-1",
            training_parent_version_id: "training-one",
            incumbent_model_id: "seg-r0",
          },
        }),
      ),
    );
  });
});
