import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";

import type { ModelRegistration } from "../../api/client";
import { EdgePoseReview } from "./EdgePoseReview";
import { ReefPoseExchange } from "./ReefPoseExchange";

afterEach(() => vi.restoreAllMocks());

function show(anatomy: unknown) {
  const model: ModelRegistration = {
    id: "candidate",
    project_id: "study",
    metadata_json: { reefpose_anatomy_schema: anatomy },
    purpose: "detector",
    display_name: "Marker control",
    source_filename: "control.pt",
    managed_path: "projects/study/models/control.pt",
    sha256: "a".repeat(64),
    file_size_bytes: 2468,
    framework: "reefpose",
    task: "pose",
    provider_name: "reefpose",
    provider_version: "1.0",
    class_map_json: { labels: ["animal"] },
    input_size_json: { width: 64, height: 64 },
    notes: null,
    created_at: "2026-12-13T00:00:00Z",
    updated_at: "2026-12-13T00:00:00Z",
  };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ReefPoseExchange model={model} />
    </QueryClientProvider>,
  );
  return userEvent.click(screen.getByText("Deploy ReefPose to Edge"));
}

it("requires a complete native anatomy before offering export", async () => {
  await show({ landmarks: [{ name: "Fin", landmark_id: "fin" }] });
  expect(
    screen.getByRole("button", { name: "Export ReefPose for Edge" }),
  ).toBeDisabled();
  expect(screen.getByRole("alert")).toHaveTextContent(
    "Recover the original checkpoint",
  );
});

it("keeps a deliberate zero threshold and surfaces the checkpoint error", async () => {
  const request = vi.spyOn(globalThis, "fetch").mockResolvedValue(
    new Response(JSON.stringify({ detail: "Checkpoint changed" }), {
      status: 409,
    }),
  );
  await show({
    landmarks: [{ name: "Fin", landmark_id: "fin" }],
    skeleton: [],
  });
  const threshold = screen.getByLabelText("Minimum landmark confidence");
  await userEvent.clear(threshold);
  await userEvent.type(threshold, "0");
  await userEvent.click(
    screen.getByRole("button", { name: "Export ReefPose for Edge" }),
  );
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Checkpoint changed",
  );
  expect(request).toHaveBeenCalledWith(
    expect.stringContaining("/projects/study/reefpose/models/candidate/edge"),
    expect.objectContaining({ method: "POST", body: '{"confidence":0}' }),
  );
});

it("preserves the distinction between a visible origin and a missing landmark", () => {
  const evidence = {
    image: {
      camera_id: "Camera A",
      utc: "2026-12-13T00:00:00Z",
      task: "pose",
      output_details: {
        skeleton: [[0, 1]],
        pose: {
          track_id: "local-1",
          landmarks: [
            {
              id: "a",
              name: "Arm",
              x: 0,
              y: 0,
              visible: true,
              visibility: 0.8,
              confidence: 0.5,
            },
            {
              id: "b",
              name: "Arm",
              x: null,
              y: null,
              visible: false,
              visibility: 0.1,
              confidence: 0.01,
            },
          ],
        },
      },
    },
  };
  const { container } = render(
    <>
      <EdgePoseReview evidence={evidence} />
      <svg>
        <EdgePoseReview overlay evidence={evidence} />
      </svg>
    </>,
  );
  expect(screen.getByText("Edge pose · unverified")).toBeVisible();
  expect(container).toHaveTextContent("Arm (a) 0.00, 0.00 px");
  expect(container).toHaveTextContent("Arm (b) Absent");
  expect(container).toHaveTextContent("Skeleton · a → b");
  expect(container.querySelectorAll("circle")).toHaveLength(1);
  expect(container.querySelectorAll("line")).toHaveLength(0);
});
