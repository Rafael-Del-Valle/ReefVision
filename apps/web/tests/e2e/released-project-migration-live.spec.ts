import { expect } from "@playwright/test";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { test } from "./spatialDesktop";
import { openProjectTool } from "./workspaceNavigation";
import { generatedZipMembers } from "./reproducibilityPackageFixture";

test("reopens release annotations and downloads the original frozen dataset after migration", async ({
  desktop: { page, web },
}, info) => {
  const receipt = process.env.REEFVISION_MIGRATED_FIXTURE_RECEIPT;
  test.skip(
    !receipt,
    "Supply the receipt for the generated 1.0.3 project opened in a disposable profile",
  );
  const reference = JSON.parse(await readFile(receipt!, "utf8"));
  expect(reference.revision).toBe("0037");
  await page.goto(web);
  const dismiss = page.getByRole("button", {
    name: "Don't show on startup",
    exact: true,
  });
  await page.addLocatorHandler(dismiss, () => dismiss.click());
  await page
    .getByRole("button", { name: "Open " + reference.project, exact: true })
    .click();
  await openProjectTool(page, "Media", "Images & annotation");
  await page
    .getByRole("article", { name: /legacy-frame.png/ })
    .getByRole("button", { name: "Annotate", exact: true })
    .click();
  const box = page.getByTestId("annotation-" + reference.annotation.id);
  for (const [key, value] of Object.entries({
    x: 10,
    y: 5,
    width: 20,
    height: 20,
  }))
    await expect(box).toHaveAttribute(key, String(value));
  await page
    .getByRole("button", { name: "Back to gallery", exact: true })
    .click();
  await openProjectTool(page, "Media", "Dataset versions");
  await page.getByRole("button", { name: /Legacy reviewed snapshot/ }).click();
  await expect(
    page.getByText("Manifest checksum: " + reference.manifest_sha256),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "Export YOLO dataset", exact: true })
    .click();
  const exported = page.waitForEvent("download");
  await page.getByRole("link", { name: "Download zip", exact: true }).click();
  await (await exported).saveAs(info.outputPath("legacy-dataset.zip"));
  const files = generatedZipMembers(
    await readFile(info.outputPath("legacy-dataset.zip")),
  );
  const original = [...files.entries()].find(([key]) => key.endsWith(".png"));
  expect(original).toBeDefined();
  expect(createHash("sha256").update(original![1]()).digest("hex")).toBe(
    reference.source_sha256,
  );
});
