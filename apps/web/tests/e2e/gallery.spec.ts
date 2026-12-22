import { mountBuiltApp } from "./mountBuiltApp";
import { openProjectTool } from "./workspaceNavigation";
import { expect, test } from "@playwright/test";

const project = {
  id: "project-1",
  name: "CPT Coral Study",
  slug: "cpt-coral-study",
  description: "Octocoral imagery",
  storage_root: "projects/project-1",
  default_annotation_type: "bbox",
  created_at: "2026-07-08T00:00:00Z",
  updated_at: "2026-07-08T00:00:00Z",
  archived_at: null,
  label_classes: [],
};

const image = {
  id: "image-1",
  project_id: project.id,
  original_filename: "swiftia-frame.png",
  managed_path: "projects/project-1/images/originals/image-1.png",
  thumbnail_path: null,
  sha256: "a".repeat(64),
  width_px: 1600,
  height_px: 1200,
  file_size_bytes: 2048,
  media_type: "image/png",
  import_source: "trial/swiftia-frame.png",
  capture_timestamp: null,
  group_key: null,
  metadata_json: {},
  annotation_status: "unannotated",
  annotation_revision: 0,
  annotation_count: 0,
  created_at: "2026-07-08T00:00:00Z",
  updated_at: "2026-07-08T00:00:00Z",
};

test("imports an image and updates leakage-group metadata", async ({
  page,
}) => {
  let imported = false;
  let updated = false;

  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.pathname.endsWith("/health")) {
      await route.fulfill({ json: { status: "ok", version: "1.0.1" } });
      return;
    }
    if (
      url.pathname.endsWith("/project-summaries") &&
      request.method() === "GET"
    ) {
      await route.fulfill({
        json: [
          {
            id: project.id,
            name: project.name,
            slug: project.slug,
            description: project.description,
            storage_root: project.storage_root,
            default_annotation_type: project.default_annotation_type,
            created_at: project.created_at,
            updated_at: project.updated_at,
            archived_at: project.archived_at,
            label_class_count: project.label_classes.length,
            active_label_class_count: project.label_classes.length,
          },
        ],
      });
      return;
    }
    if (
      url.pathname.endsWith(`/projects/${project.id}`) &&
      request.method() === "GET"
    ) {
      await route.fulfill({ json: project });
      return;
    }
    if (url.pathname.endsWith(`/projects/${project.id}/images`)) {
      await route.fulfill({
        json: {
          items: imported
            ? [
                {
                  ...image,
                  ...(updated
                    ? {
                        group_key: "source-01",
                        annotation_status: "reviewed",
                        annotation_revision: 1,
                      }
                    : {}),
                },
              ]
            : [],
          total: imported ? 1 : 0,
          page: 1,
          page_size: 24,
          pages: imported ? 1 : 0,
        },
      });
      return;
    }
    if (
      url.pathname.endsWith(`/projects/${project.id}/imports/images`) &&
      request.method() === "POST"
    ) {
      imported = true;
      await route.fulfill({
        json: {
          project_id: project.id,
          successful: [
            {
              filename: "swiftia-frame.png",
              relative_path: "swiftia-frame.png",
              status: "successful",
              detail: null,
              image_id: image.id,
              duplicate_image_id: null,
              thumbnail_job_id: "job-1",
            },
          ],
          duplicates: [],
          unsupported: [],
          failed: [],
        },
      });
      return;
    }
    if (
      url.pathname.endsWith(`/images/${image.id}`) &&
      request.method() === "PATCH"
    ) {
      updated = true;
      await route.fulfill({
        json: {
          ...image,
          group_key: "source-01",
          annotation_status: "reviewed",
          annotation_revision: 1,
        },
      });
      return;
    }
    await route.abort();
  });

  await mountBuiltApp(page);

  await page.getByRole("button", { name: /CPT Coral Study/ }).click();

  await openProjectTool(page, "Media", "Images & annotation");
  await expect(
    page.getByRole("heading", { name: "Project gallery" }),
  ).toBeVisible();

  const filters = page.locator("form.gallery-filters");
  const filename = filters.getByPlaceholder("Search filenames");
  for (const width of [1440, 1100, 700, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    await filename.fill("reef-field");
    await expect
      .poll(() =>
        filters.evaluate((form) => form.scrollWidth - form.clientWidth),
      )
      .toBeLessThanOrEqual(1);
    await filters.getByRole("button", { name: "Clear", exact: true }).click();
    await expect(filename).toHaveValue("");
  }

  await page.getByLabel("Import files").setInputFiles({
    name: "swiftia-frame.png",
    mimeType: "image/png",
    buffer: Buffer.from("fixture image bytes"),
  });

  await expect(page.getByText("1 files processed")).toBeVisible();
  await expect(
    page.getByLabel("Image workbench").getByRole("heading", {
      name: "swiftia-frame.png",
    }),
  ).toBeVisible();
  await page.getByText("Image details").click();
  await page.getByPlaceholder("e.g. source-image-001").fill("source-01");
  await page.getByLabel("Image status").selectOption("reviewed");
  await page.getByRole("button", { name: "Save metadata" }).click();
  await expect(page.getByPlaceholder("e.g. source-image-001")).toHaveValue(
    "source-01",
  );
});
