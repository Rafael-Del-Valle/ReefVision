import { expect, test } from "@playwright/test";
import { writeFile } from "node:fs/promises";
import path from "node:path";
import { startFirstStudyServer } from "./firstStudyServer";
import { makeFirstSegmentationImages } from "./firstSegmentationImages";

test("a new mask study brings in an existing COCO outline and requires review", async ({
  page,
}) => {
  test.skip(
    process.env.REEFVISION_FIRST_STUDY_ANNOTATIONS !== "1",
    "Local import and scientific review journey",
  );
  test.setTimeout(180000);
  const app = await startFirstStudyServer("annotations");
  try {
    const [frame] = await makeFirstSegmentationImages(
      path.join(app.evidenceDir, "source"),
    );
    const file = path.join(app.evidenceDir, "coral-outlines.json");
    const [p1, , p3] = frame.points;
    await writeFile(
      file,
      JSON.stringify({
        images: [{ id: 1, file_name: frame.filename, width: 192, height: 192 }],
        categories: [{ id: 1, name: "Colony" }],
        annotations: [
          {
            id: 1,
            image_id: 1,
            category_id: 1,
            bbox: [p1[0], p1[1], p3[0] - p1[0], p3[1] - p1[1]],
            iscrowd: 0,
            segmentation: [frame.points.flat()],
          },
        ],
      }),
    );
    await page.goto(app.url);
    const welcome = page.getByRole("button", {
      name: "Don't show on startup",
      exact: true,
    });
    await page.addLocatorHandler(welcome, async () => {
      await welcome.click();
    });
    await page
      .getByRole("button", { name: "New project", exact: true })
      .click();
    const dialog = page.getByRole("dialog", { name: "Create project" });
    await dialog.getByLabel("Project name").fill("Import colony outlines");
    await dialog.getByLabel("Study focus").selectOption("segment");
    await dialog
      .getByRole("button", { name: "Create project", exact: true })
      .click();
    const guide = page.getByRole("region", {
      name: "Guided study",
      exact: true,
    });
    await guide
      .getByRole("button", { name: "Import images", exact: true })
      .click();
    await page
      .getByLabel("Import files", { exact: true })
      .setInputFiles(frame.file);
    await expect(page.getByText("1 imported", { exact: true })).toBeVisible();
    await guide.getByRole("button", { name: "Study overview" }).click();
    await guide
      .getByRole("button", { name: "Import existing annotations" })
      .click();
    await expect(
      page.getByRole("heading", {
        name: "Import annotations (CoralNet, COCO, YOLO)",
      }),
    ).toBeVisible();
    await page
      .getByLabel("Import annotations", { exact: true })
      .setInputFiles(file);
    await expect(
      page.getByText("1 editable masks imported", { exact: true }),
    ).toBeVisible();
    await page.screenshot({
      path: path.join(app.evidenceDir, "import-report.png"),
    });
    await guide.getByRole("button", { name: "Study overview" }).click();
    await expect(
      guide.getByRole("button", {
        name: "Open annotation editor",
        exact: true,
      }),
    ).toBeVisible();
    await guide.getByText("Study checklist", { exact: true }).click();
    await expect(
      guide.getByText("0 reviewed · 0 positive", { exact: true }),
    ).toBeVisible();
    await page.screenshot({
      path: path.join(app.evidenceDir, "unreviewed-checklist.png"),
    });
  } finally {
    await app.close();
  }
});
