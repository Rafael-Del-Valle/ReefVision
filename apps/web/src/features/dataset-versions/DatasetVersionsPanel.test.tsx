import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as client from "../../api/client";
import { DatasetVersionsPanel } from "./DatasetVersionsPanel";

vi.mock("../../api/client", async (load) => ({
  ...(await load<typeof import("../../api/client")>()),
  getDatasetVersions: vi.fn(),
  getExports: vi.fn(),
  getDatasetVersionManifest: vi.fn(),
  previewDatasetVersion: vi.fn(),
}));
const version: client.DatasetVersionRecord = {
  id: "verified-masks",
  name: "Mask cohort",
  version_number: 1,
  status: "complete",
  image_count: 16,
  annotation_count: 0,
  mask_annotation_count: 16,
  manifest_sha256: "b".repeat(64),
  warnings_json: [],
  project_id: "field",
  notes: null,
  parent_version_id: null,
  requested_split_method: "group_random",
  resolved_split_method: "group_random",
  eligible_annotation_statuses_json: ["reviewed"],
  requested_ratios_json: null,
  achieved_ratios_json: null,
  split_seed: 11,
  reuse_parent_assignments: false,
  missing_group_key_count: 0,
  class_map_json: [],
  created_by: "researcher",
  reefvision_version: "2.0.0",
  schema_version: "1",
  error_message: null,
  created_at: "2026-11-29T12:00:00Z",
  completed_at: "2026-11-29T12:00:00Z",
};
function setup(initialVersionId?: string) {
  const onTrainDataset = vi.fn();
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <DatasetVersionsPanel
        project={{ id: "field" } as client.Project}
        initialVersionId={initialVersionId}
        onTrainDataset={onTrainDataset}
      />
    </QueryClientProvider>,
  );
  return onTrainDataset;
}
beforeEach(() => {
  vi.mocked(client.getDatasetVersions).mockResolvedValue([version]);
  vi.mocked(client.getExports).mockResolvedValue([]);
  vi.mocked(client.getDatasetVersionManifest).mockResolvedValue({
    dataset_version_id: version.id,
    manifest_sha256: version.manifest_sha256,
    manifest_json: { class_map: [], items: [] },
  });
});
describe("dataset version handoff", () => {
  it("opens the guide's selected version for export even when a newer version is listed first", async () => {
    vi.mocked(client.getDatasetVersions).mockResolvedValue([
      {
        ...version,
        id: "newer",
        name: "Latest unrelated study",
        version_number: 2,
      },
      version,
    ]);
    setup(version.id);
    expect(
      await screen.findByRole("heading", { name: "v1 - Mask cohort" }),
    ).toBeVisible();
    expect(
      screen.getByRole("button", { name: "Export YOLO dataset" }),
    ).toBeEnabled();
    expect(
      screen.queryByRole("heading", { name: /Latest unrelated study/ }),
    ).toBeNull();
  });
  it("shows both geometry types before handing the specific frozen version to Training", async () => {
    const handoff = setup();
    const card = await screen.findByRole("button", { name: /Mask cohort/ });
    expect(card).toHaveTextContent("0 boxes · 16 masks");
    fireEvent.click(
      await screen.findByRole("button", { name: "Train with this version" }),
    );
    expect(handoff).toHaveBeenCalledWith(version.id, "segment");
  });
  it("shows mask-only class support and identifies outdated preview counts after an edit", async () => {
    vi.mocked(client.previewDatasetVersion).mockResolvedValue({
      requested_split_method: "group_random",
      resolved_split_method: "group_random",
      eligible_image_count: 16,
      eligible_annotation_count: 0,
      eligible_mask_annotation_count: 16,
      missing_group_key_count: 0,
      warnings: [],
      split_summary: [
        {
          split: "train",
          image_count: 12,
          annotation_count: 0,
          mask_annotation_count: 12,
        },
      ],
      per_class_counts: [
        {
          label_class_id: "c",
          class_name: "Fan coral",
          class_index: 0,
          count: 0,
          mask_count: 16,
        },
      ],
      images: [],
    });
    setup();
    fireEvent.click(screen.getByRole("button", { name: "Preview snapshot" }));
    const heading = await screen.findByRole("heading", {
      name: "Snapshot summary",
    });
    const preview = heading.closest(".version-preview-card") as HTMLElement;
    expect(
      within(preview).getByText("Fan coral: 0 boxes · 16 masks"),
    ).toBeVisible();
    fireEvent.change(screen.getByLabelText("Train ratio"), {
      target: { value: "0.6" },
    });
    expect(within(preview).getByRole("status")).toHaveTextContent(
      "Preview again",
    );
  });
});
