import { chromium, expect, test } from "@playwright/test";
import { writeFile } from "node:fs/promises";
import path from "node:path";
import { startFirstStudyServer } from "./firstStudyServer";
import { makeFirstSegmentationImages } from "./firstSegmentationImages";

test("register a trusted detector, infer and resume the guide after a process restart", async () => {
  const checkpoint = process.env.REEFVISION_FIRST_STUDY_IMPORT_CHECKPOINT;
  test.skip(
    !checkpoint,
    "Requires a trusted checkpoint trained in the qualification study",
  );
  test.setTimeout(240000);
  const app = await startFirstStudyServer("import-model");
  const launch = () =>
    chromium.launchPersistentContext(
      path.join(app.evidenceDir, "browser-profile"),
      {
        headless: true,
        viewport: { width: 1440, height: 960 },
        executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH,
      },
    );
  let context = await launch();
  let page = await context.newPage();
  const guide = () =>
    page.getByRole("region", { name: "Guided study", exact: true });
  const actions: { action: string; time: string }[] = [];
  const record = (action: string) =>
    actions.push({ action, time: new Date().toISOString() });
  const click = async (
    locator: import("@playwright/test").Locator,
    action: string,
  ) => {
    await locator.click();
    record(action);
  };
  const capture = async (name: string) =>
    page.screenshot({ path: path.join(app.evidenceDir, name + ".png") });
  try {
    const [image] = await makeFirstSegmentationImages(
      path.join(app.evidenceDir, "raw"),
    );
    await page.goto(app.url);
    record("Start on empty launcher");
    const intro = page.getByRole("button", {
      name: "Don't show on startup",
      exact: true,
    });
    await page.addLocatorHandler(intro, async () =>
      click(intro, "Dismiss welcome"),
    );
    await click(
      page.getByRole("button", { name: "New project", exact: true }),
      "New project",
    );
    const form = page.getByRole("dialog", { name: "Create project" });
    await form.getByLabel("Project name").fill("Imported detector study");
    record("Enter project name");
    await form.getByLabel("Research goal").selectOption("import");
    record("Select model import goal");
    await capture("01-project-creation");
    await click(
      form.getByRole("button", { name: "Create project", exact: true }),
      "Create project",
    );
    await click(
      guide().getByRole("button", {
        name: "Open model registration",
        exact: true,
      }),
      "Open registration from guide",
    );
    const registration = page
      .locator("details")
      .filter({
        has: page.getByRole("heading", { name: "Import a local checkpoint" }),
      })
      .filter({ has: page.getByLabel("Checkpoint file") })
      .first();
    await registration.getByLabel("Checkpoint file").setInputFiles(checkpoint!);
    record("Choose existing trained file");
    const approve = registration.getByRole("checkbox", {
      name: /I trust the source/,
    });
    await expect(
      registration.getByRole("button", {
        name: "Register Existing Model",
        exact: true,
      }),
    ).toBeDisabled();
    await approve.check();
    record("Approve trusted qualification file");
    await click(
      registration.getByRole("button", {
        name: "Register Existing Model",
        exact: true,
      }),
      "Register checkpoint",
    );
    await expect(
      page.getByRole("heading", { name: /Checkpoint registered/ }),
    ).toBeVisible({ timeout: 60000 });
    await click(
      guide().getByRole("button", { name: "Import images", exact: true }),
      "Import images from guide",
    );
    await page
      .getByLabel("Import files", { exact: true })
      .setInputFiles(image.file);
    record("Choose independent image");
    await expect(
      guide().getByRole("button", { name: "Begin inference", exact: true }),
    ).toBeVisible();
    await click(
      guide().getByRole("button", { name: "Begin inference", exact: true }),
      "Open inference controls",
    );
    await page
      .getByRole("article")
      .filter({ hasText: image.filename })
      .getByLabel("Select image")
      .check();
    record("Select source image");
    await click(
      page.getByRole("button", {
        name: "Run model on selected images",
        exact: true,
      }),
      "Approve batch inference",
    );
    await expect(page.locator("[data-job-status=succeeded]")).toBeVisible({
      timeout: 60000,
    });
    await capture("02-inference");
    await context.close();
    await app.restart();
    context = await launch();
    page = await context.newPage();
    await page.goto(app.url);
    await click(
      page.getByRole("button", {
        name: "Open Imported detector study",
        exact: true,
      }),
      "Reopen after restart",
    );
    await expect(
      guide().getByText("Inference complete.", { exact: true }),
    ).toBeVisible();
    await click(
      guide().getByText("Study checklist", { exact: true }),
      "Inspect resumed checklist",
    );
    await capture("03-resumed-checklist");
    await click(
      guide().getByRole("button", { name: "Change study goal" }),
      "Change study goal",
    );
    await guide().getByLabel("Research goal").selectOption("improve");
    record("Select improve existing model");
    await click(
      guide().getByRole("button", { name: "Save study choices" }),
      "Save new goal",
    );
    await click(
      guide()
        .getByRole("button", { name: "Open active learning", exact: true })
        .first(),
      "Continue to active learning",
    );
    await expect(
      page.getByRole("tab", { name: "Active learning", exact: true }),
    ).toHaveAttribute("aria-selected", "true");
    await capture("04-improve-entry");
  } catch (err) {
    await capture("failure");
    await writeFile(
      path.join(app.evidenceDir, "failure.txt"),
      String(err) + "\n" + (await page.locator("body").ariaSnapshot()),
    );
    throw err;
  } finally {
    await writeFile(
      path.join(app.evidenceDir, "actions.json"),
      JSON.stringify(actions, null, 2),
    );
    await context.close();
    await app.close();
  }
});
