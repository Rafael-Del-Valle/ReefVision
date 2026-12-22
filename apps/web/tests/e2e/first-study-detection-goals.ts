import { expect, type Page } from "@playwright/test";
import { join } from "node:path";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { detectorStill } from "./ordinaryDetectorFixture";

export async function exerciseDetectorGoals(
  page: Page,
  evidenceDir: string,
  checkpoint: string,
  manifestSha256: string,
) {
  const guide = () => page.getByRole("region", { name: "Guided study" });
  const action = (name: string) =>
    guide().getByRole("button", { name, exact: true }).first().click();
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  const clickGroup = (name: string) =>
    page
      .getByRole("tab", { name, exact: true })
      .and(page.locator("[data-workspace-group]"))
      .click();
  await clickGroup("Overview");
  await expect(guide()).toHaveCount(1);
  await expect(
    guide().getByText("9 of 9 steps complete", { exact: true }).first(),
  ).toBeVisible({ timeout: 15000 });
  await page.screenshot({
    path: join(evidenceDir, "07b-reopened-study-checklist.png"),
  });
  await action("Export dataset");
  await expect(
    page.getByText("Manifest checksum: " + manifestSha256),
  ).toBeVisible();
  await button("Export YOLO dataset").click();
  const zipLink = page.getByRole("link", { name: "Download zip", exact: true });
  await expect(zipLink).toBeVisible({ timeout: 30000 });
  const transfer = page.waitForEvent("download");
  await zipLink.click();
  const zipped = await transfer;
  expect(zipped.suggestedFilename()).toMatch(/\.zip$/i);
  const zipPath = join(evidenceDir, "frozen-detector-dataset.zip");
  await zipped.saveAs(zipPath);
  const archive = await readFile(zipPath);
  expect(archive.readUInt32LE(0)).toBe(0x04034b50);
  await zipLink.scrollIntoViewIfNeeded();
  await page.screenshot({
    path: join(evidenceDir, "07c-frozen-yolo-export.png"),
  });
  await clickGroup("Overview");
  await action("Change study goal");
  await guide().getByLabel("Research goal").selectOption("improve");
  await action("Save study choices");
  await action("Open active learning");
  const workflow = page.getByLabel("Acquisition workflow");
  await expect(workflow).toHaveValue("detect");
  const parent = page.getByLabel("Frozen training parent");
  const incumbent = page.getByLabel("Incumbent checkpoint");
  await expect(incumbent.locator("option:checked")).toContainText(
    "First square detector best",
  );
  await expect(parent.locator("option:checked")).toContainText(
    "Reviewed field groups",
  );
  await page.screenshot({
    path: join(evidenceDir, "08-improve-saved-checkpoint.png"),
  });
  const parentId = await parent.inputValue();
  await page.getByLabel("Round name").fill("Inspect one unseen square");
  await page.getByLabel("Review budget").fill("1");
  await expect(
    page.getByLabel("Require proposals from the incumbent"),
  ).toBeChecked();
  await button("Create round").click();
  const round = page.getByRole("region", { name: "Guided model learning" });
  await expect(round).toContainText("1 selected");
  await round
    .getByText("Checkpoint and dataset provenance", { exact: true })
    .click();
  await expect(round.getByText(parentId, { exact: true })).toBeVisible();
  const checkpointDigest = createHash("sha256")
    .update(await readFile(checkpoint))
    .digest("hex");
  await expect(
    round.getByText(checkpointDigest, { exact: true }),
  ).toBeVisible();
  await button("Open Review Queue").click();
  const openImage = button("Open image");
  await expect(openImage).toHaveCount(1);
  await openImage.click();
  const acquired = page.getByTestId("annotation-editor");
  const poolImage = detectorStill(15).file.name;
  await expect(
    acquired.getByRole("heading", { name: poolImage, exact: true }),
  ).toBeVisible();
  await expect(
    acquired.locator("[data-testid^=prediction-row-]").first(),
  ).toBeVisible();
  await expect(
    acquired
      .getByTestId("annotation-canvas")
      .locator("[data-testid^=annotation-]"),
  ).toHaveCount(0);
  await page.screenshot({
    path: join(evidenceDir, "08b-acquired-photo-in-review.png"),
  });
  await acquired
    .getByRole("button", { name: "Back to Review Queue", exact: true })
    .click();

  await page
    .getByRole("combobox", { name: "Current project", exact: true })
    .selectOption("");
  await button("New project").click();
  const dialog = page.getByRole("dialog", { name: "Create project" });
  await dialog.getByLabel("Project name").fill("Apply an imported detector");
  const enable = dialog.getByLabel("Use guided study");
  if (!(await enable.isChecked())) await enable.check();
  await dialog.getByLabel("Study focus").selectOption("detect");
  await dialog.getByLabel("Research goal").selectOption("import");
  await dialog
    .getByRole("button", { name: "Create project", exact: true })
    .click();
  await action("Open model registration");
  const upload = page.getByLabel("Checkpoint file");
  await expect(upload).toBeVisible();
  const fields = upload.locator("xpath=ancestor::form[1]");
  await fields
    .getByRole("combobox", { name: /^Purpose/ })
    .selectOption("detector");
  await fields
    .getByRole("combobox", { name: /^Provider/ })
    .selectOption("ultralytics");
  await upload.setInputFiles(checkpoint);
  const trust = fields.getByRole("checkbox", { name: /I trust the source/i });
  const submit = fields.getByRole("button", {
    name: "Register Existing Model",
    exact: true,
  });
  await expect(trust).not.toBeChecked();
  await expect(submit).toBeDisabled();
  await trust.check();
  await submit.click();
  const hash = checkpointDigest;
  const inspected = page.getByRole("region", {
    name: "Registered checkpoint inspection",
  });
  await expect(inspected.getByText(hash, { exact: true })).toBeVisible({
    timeout: 35000,
  });
  await expect(
    inspected.getByRole("table", { name: "Inspected class mapping" }),
  ).toContainText("Square");
  await page.screenshot({
    path: join(evidenceDir, "09-import-digest-and-class.png"),
  });
  await action("Import images");
  const media = detectorStill(17);
  await page
    .getByLabel("Import files", { exact: true })
    .setInputFiles(media.file);
  await action("Begin inference");
  const card = page.getByRole("article", { name: new RegExp(media.file.name) });
  await card.getByRole("button", { name: "Annotate", exact: true }).click();
  const editor = page.getByTestId("annotation-editor");
  await editor.getByLabel("Deployment confidence").fill("0");
  await editor.getByLabel("Deployment device").selectOption("cpu");
  await editor.getByRole("button", { name: "Run model on this image" }).click();
  await expect(editor.getByText(/Model job succeeded/)).toBeVisible({
    timeout: 60000,
  });
  const proposals = editor.locator("[data-testid^=prediction-row-]");
  await expect(proposals.first()).toBeVisible();
  await page.screenshot({
    path: join(evidenceDir, "10-imported-detector-inference.png"),
  });
  const provisionalCount = await proposals.count();
  await expect(
    editor
      .getByTestId("annotation-canvas")
      .locator("[data-testid^=annotation-]"),
  ).toHaveCount(0);
  await editor
    .getByRole("button", { name: "Back to gallery", exact: true })
    .click();
  await clickGroup("Overview");
  await expect(
    guide().getByText("4 of 4 steps complete", { exact: true }),
  ).toBeVisible({ timeout: 15000 });
  return {
    datasetExport: {
      filename: zipped.suggestedFilename(),
      bytes: archive.length,
      sha256: createHash("sha256").update(archive).digest("hex"),
      frozenManifestSha256: manifestSha256,
    },
    improvementEntry:
      "Guided detection, the registered model and exact frozen parent were already selected in Active learning",
    repeatedAcquisitionSelections: 0,
    guidedAcquisition: {
      name: "Inspect one unseen square",
      requested: 1,
      selected: 1,
      trainingParentId: parentId,
      incumbentSha256: checkpointDigest,
      reviewedImageOpened: poolImage,
      verifiedBoxes: 0,
      endpoint:
        "Opened the ranked image in the review queue with its incumbent proposals pending",
    },
    registeredOriginalSha256: hash,
    explicitTrustChecked: true,
    inferenceProposals: provisionalCount,
    acceptedTruth: 0,
    importStepsCompleted: 4,
  };
}
