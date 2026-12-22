import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "../../api/client";
import { FirstStudyTraining } from "./FirstStudyTraining";
vi.mock("../../api/client", async (original) => ({
  ...(await original<typeof api>()),
  runTrainingPreflight: vi.fn(),
  createTrainingDraft: vi.fn(),
  getModels: vi.fn(),
}));
const version = {
  id: "frozen",
  project_id: "p",
  name: "Reef transects",
  status: "complete",
  image_count: 22,
  annotation_count: 0,
  mask_annotation_count: 26,
} as unknown as api.DatasetVersionRecord;
function entry(task: string, state = "Available") {
  return {
    category: "architecture",
    catalog_id: "nano-" + task,
    installation_state: state,
    task,
    provider: "ultralytics",
    trainable: true,
    architecture_reference:
      task === "segment" ? "yolo11n-seg.yaml" : "yolo11n.yaml",
    display_name: task === "segment" ? "YOLO11n-seg" : "YOLO11n",
    model_size: "nano",
  } as api.ModelCatalogEntry;
}
const pf = {
  status: "ready",
  warnings: [],
  blockers: [],
  dataset: {
    split_counts: { train: 16, validation: 4, test: 2 },
    training_long_edge_median_px: 192,
  },
  resource_snapshot: {
    cuda_available: true,
    cuda_devices: [{ name: "Verified GPU", vram_total_gb: 12 }],
  },
} as unknown as api.TrainingPreflight;
const onDraft = vi.fn();
let qc: QueryClient;
function show(
  task: "segment" | "detect" = "segment",
  model?: string,
  entries = [entry("segment"), entry("detect")],
) {
  render(
    <QueryClientProvider client={qc}>
      <FirstStudyTraining
        projectId="p"
        versions={[version]}
        entries={entries}
        firstStudy={{ task, datasetVersionId: "frozen", initialModelId: model }}
        onDraft={onDraft}
      />
    </QueryClientProvider>,
  );
}
beforeEach(() => {
  vi.resetAllMocks();
  qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  vi.mocked(api.runTrainingPreflight).mockResolvedValue(pf);
  vi.mocked(api.getModels).mockResolvedValue([]);
  vi.mocked(api.createTrainingDraft).mockResolvedValue({
    id: "draft",
  } as api.TrainingDraft);
});
afterEach(() => {
  cleanup();
  qc.clear();
});
describe("first image study", () => {
  it("uses the frozen split, runtime and mask architecture only on explicit confirmation", async () => {
    show();
    await screen.findByText(/16 training.*4 validation.*2 test/i);
    expect(screen.getByText(/Verified GPU/)).toBeVisible();
    expect(api.createTrainingDraft).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole("button", { name: "Create draft with these settings" }),
    );
    await waitFor(() =>
      expect(api.createTrainingDraft).toHaveBeenCalledWith(
        "p",
        expect.objectContaining({
          task: "segment",
          dataset_version_id: "frozen",
          catalog_model_id: "nano-segment",
          initial_checkpoint_source: "scratch",
          device: "cuda",
          training_config: expect.objectContaining({
            epochs: 25,
            batch: 4,
            imgsz: 192,
          }),
        }),
      ),
    );
    expect(onDraft).toHaveBeenCalled();
  });
  it("uses available CPU and caps batch at frozen training size", async () => {
    vi.mocked(api.runTrainingPreflight).mockResolvedValue({
      ...pf,
      dataset: { ...pf.dataset, split_counts: { train: 1, validation: 2 } },
      resource_snapshot: { cuda_available: false, cuda_devices: [] },
    });
    show("detect");
    await screen.findByText(/1 training.*2 validation/i);
    fireEvent.click(
      screen.getByRole("button", { name: "Create draft with these settings" }),
    );
    await waitFor(() =>
      expect(api.createTrainingDraft).toHaveBeenCalledWith(
        "p",
        expect.objectContaining({
          catalog_model_id: "nano-detect",
          device: "cpu",
          training_config: expect.objectContaining({ batch: 1 }),
        }),
      ),
    );
  });
  it("preserves a task-matched registered seed and reports a missing or incompatible seed", async () => {
    vi.mocked(api.getModels).mockResolvedValue([
      {
        id: "seed",
        project_id: "p",
        task: "segment",
        purpose: "segmenter",
        provider_name: "ultralytics",
        display_name: "Reviewed mask model",
        sha256: "a".repeat(64),
      } as api.ModelRegistration,
    ]);
    show("segment", "seed");
    await screen.findByText(/Reviewed mask model/);
    await screen.findByText(/16 training/);
    fireEvent.click(
      screen.getByRole("button", { name: "Create draft with these settings" }),
    );
    await waitFor(() =>
      expect(api.createTrainingDraft).toHaveBeenCalledWith(
        "p",
        expect.objectContaining({
          initial_checkpoint_source: "registered_model",
          initial_checkpoint_model_id: "seed",
          catalog_model_id: null,
        }),
      ),
    );
  });
  it("shows the reason when the requested model is incompatible", async () => {
    show("segment", "absent");
    await screen.findByText(/checkpoint.*unavailable|compatible.*checkpoint/i);
    expect(
      screen.getByRole("button", { name: "Create draft with these settings" }),
    ).toBeDisabled();
    expect(api.createTrainingDraft).not.toHaveBeenCalled();
  });
});
