import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { request, type JobRecord } from "../../api/client";
import { queueSegmentationEvaluation } from "./segmentationEvaluationApi";
import { RunHoldoutEvaluation } from "./RunHoldoutEvaluation";
vi.mock("../../api/client", () => ({ request: vi.fn() }));
vi.mock("./segmentationEvaluationApi", () => ({
  queueSegmentationEvaluation: vi.fn(),
}));
let client: QueryClient;
const predict = vi.fn(),
  history =
    "/projects/p/learning/checkpoint-evaluations?candidate_model_id=m&dataset_version_id=v";
const saved = {
  id: "score",
  status: "completed",
  split: "validation",
  image_count: 2,
  candidate_metrics: {
    mask_map50: 0,
    precision: 0,
    recall: 0,
    mean_absolute_count_error: 1,
  },
  blockers: ["Low mask AP50"],
};
function show(task: "segment" | "detect" = "segment") {
  render(
    <QueryClientProvider client={client}>
      <RunHoldoutEvaluation
        projectId="p"
        modelId="m"
        datasetVersionId="v"
        task={task}
        onPredict={predict}
      />
    </QueryClientProvider>,
  );
}
beforeEach(() => {
  vi.resetAllMocks();
  client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
});
afterEach(() => {
  cleanup();
  client.clear();
});
it("restores a recorded solo score and preserves measured zero", async () => {
  vi.mocked(request).mockResolvedValue([saved]);
  show();
  await screen.findByRole("heading", { name: "Held-out result" });
  expect(screen.getAllByText("0.000")).toHaveLength(3);
  expect(screen.getByText(/confidence cutoff of 0.25/)).toBeVisible();
  expect(screen.getByText(/2 frozen images/)).toBeVisible();
  expect(queueSegmentationEvaluation).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("button", { name: "Predict on new images" }),
  );
  expect(predict).toHaveBeenCalledWith("m");
});
it("scores the explicit split without changing the active model", async () => {
  vi.mocked(request).mockResolvedValue([]);
  vi.mocked(queueSegmentationEvaluation).mockResolvedValue({
    id: "score",
    status: "queued",
  } as JobRecord);
  show();
  fireEvent.change(screen.getByRole("combobox", { name: "Evaluation split" }), {
    target: { value: "test" },
  });
  fireEvent.click(
    await screen.findByRole("button", { name: "Score frozen split" }),
  );
  await waitFor(() =>
    expect(queueSegmentationEvaluation).toHaveBeenCalledWith(
      "p",
      expect.objectContaining({
        split: "test",
        candidate_model_id: "m",
        dataset_version_id: "v",
        incumbent_model_id: null,
      }),
    ),
  );
  expect(predict).not.toHaveBeenCalled();
});
it("uses the existing box evaluator for detector checkpoints", async () => {
  vi.mocked(request).mockImplementation(async (path) =>
    path === history ? [] : { id: "evaluation" },
  );
  show("detect");
  fireEvent.click(screen.getByRole("button", { name: "Score frozen split" }));
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      "/projects/p/learning/evaluations",
      expect.objectContaining({
        method: "POST",
        body: expect.stringContaining('"candidate_model_id":"m"'),
      }),
    ),
  );
  expect(queueSegmentationEvaluation).not.toHaveBeenCalled();
});
