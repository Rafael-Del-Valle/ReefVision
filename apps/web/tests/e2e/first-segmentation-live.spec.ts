import { expect, test, type Page } from "@playwright/test";
import { readFile, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import { generatedZipMembers } from "./reproducibilityPackageFixture";
import path from "node:path";
import { startFirstStudyServer } from "./firstStudyServer";
import { makeFirstSegmentationImages } from "./firstSegmentationImages";
import { checkAdvancedStudyAccess } from "./firstStudyAdvancedAccess";

test("complete the first segmentation study through the desktop controls", async ({
  browser,
}) => {
  test.skip(
    process.env.REEFVISION_FIRST_STUDY_SEGMENT !== "1",
    "Requires the complete pinned local ML runtime",
  );
  test.setTimeout(900_000);
  const revised = process.env.REEFVISION_FIRST_STUDY_VARIANT !== "baseline";
  const app = await startFirstStudyServer("segmentation");
  let context = await browser.newContext({
    viewport: { width: 1440, height: 960 },
    acceptDownloads: true,
  });
  let page = await context.newPage();
  page.setDefaultTimeout(12_000);
  const capture = async (name: string) =>
    page.screenshot({ path: path.join(app.evidenceDir, name + ".png") });
  const actions: { kind: string; label: string; at: string }[] = [];
  const log = (kind: string, label: string) =>
    actions.push({ kind, label, at: new Date().toISOString() });
  const btn = (name: string) => page.getByRole("button", { name, exact: true });
  const sel = (name: string) =>
    page.getByRole("combobox", { name, exact: true });
  const click = async (el: ReturnType<Page["locator"]>, label: string) => {
    await el.click();
    log("click", label);
  };
  const choose = async (
    el: ReturnType<Page["locator"]>,
    value: string,
    caption: string,
  ) => {
    await el.selectOption(value);
    log("select", caption);
  };
  const fill = async (
    el: ReturnType<Page["locator"]>,
    value: string,
    caption: string,
  ) => {
    await el.fill(value);
    log("entry", caption);
  };
  const nav = async (group: string, leaf: string) => {
    const g = page
      .getByRole("tab", { name: group, exact: true })
      .and(page.locator("[data-workspace-group]"));
    if ((await g.getAttribute("aria-selected")) !== "true")
      await click(g, group);
    const l = page.getByRole("tab", { name: leaf, exact: true });
    if ((await l.getAttribute("aria-selected")) !== "true")
      await click(l, leaf);
    log("section", leaf);
  };
  const study = "First mask study",
    version = "Reviewed generated fields";
  try {
    const frames = await makeFirstSegmentationImages(
      path.join(app.evidenceDir, "raw"),
    );
    await writeFile(
      path.join(app.evidenceDir, "raw-provenance.json"),
      JSON.stringify(
        {
          origin:
            "Deterministic, independently generated RGB fields with one visible rectangle per image. One new image is reserved for inference. Only raw PNGs are imported.",
          images: frames.map(({ filename, sha256 }) => ({ filename, sha256 })),
        },
        null,
        2,
      ),
    );
    await page.goto(app.url);
    const welcome = page.getByRole("dialog", { name: /Welcome to ReefVision/ });
    const dismiss = welcome
      .getByRole("button", { name: /Don't show on startup|Get started/ })
      .first();
    await page.addLocatorHandler(dismiss, async () =>
      click(dismiss, "Dismiss welcome"),
    );
    await expect(btn("New project")).toBeVisible();
    await capture("01-empty");
    await click(btn("New project"), "New project");
    const create = page.getByRole("dialog", { name: "Create project" });
    await fill(
      create.getByRole("textbox", { name: "Project name" }),
      study,
      "Name the study",
    );
    if (revised) {
      await create.getByRole("checkbox", { name: "Use guided study" }).check();
      log("choice", "Use guided study");
      await choose(
        create.getByRole("combobox", { name: "Study focus" }),
        "segment",
        "Segment individual objects",
      );
      await choose(
        create.getByRole("combobox", { name: "Research goal" }),
        "train",
        "Train from scratch",
      );
    }
    await click(
      create.getByRole("button", { name: "Create project", exact: true }),
      "Create project",
    );
    const guide = () =>
      page.getByRole("region", { name: "Guided study" }).last();
    const guideAction = async (name: string) => {
      await click(
        guide().getByRole("button", { name, exact: true }).first(),
        name,
      );
      log("section", name);
    };
    const importImages = async () => {
      await page
        .getByLabel("Import files", { exact: true })
        .setInputFiles(frames.map((f) => f.file));
      log("file selection", "Import 17 raw images");
      await expect(
        page.getByRole("article", {
          name: new RegExp("^" + frames[0].filename.replace(".", "[.]") + ","),
        }),
      ).toBeVisible();
    };
    if (revised) {
      await guideAction("Import images");
      await importImages();
      await guideAction("Define classes");
    } else await nav("Annotation", "Classes");
    const form = page.locator("form").filter({
      has: page.getByRole("heading", { name: "Add annotation class" }),
    });
    await fill(
      form.getByRole("textbox", { name: "Name", exact: true }),
      "Test colony",
      "Name annotation class",
    );
    await click(
      form.getByRole("button", { name: "Add class" }),
      "Create class",
    );
    await expect(
      page.getByText("Test colony", { exact: true }).first(),
    ).toBeVisible();
    await nav("Media", "Images & annotation");
    if (!revised) await importImages();
    for (const [index, frame] of frames.slice(0, -1).entries()) {
      const card = page.getByRole("article", {
        name: new RegExp("^" + frame.filename.replace(".", "[.]") + ","),
      });
      await click(
        card.getByRole("button", { name: "Annotate", exact: true }),
        "Open source " + frame.filename,
      );
      const picker = page.getByTestId("open-polygon-tool");
      await click(picker, "Draw a polygon");
      const canvas = page.getByTestId("polygon-mask-layer");
      await expect(canvas).toBeVisible();
      await canvas.scrollIntoViewIfNeeded();
      const rect = await canvas.boundingBox();
      expect(rect).toBeTruthy();
      for (const [x, y] of frame.points) {
        await canvas.click({
          position: {
            x: (rect!.width * x) / frame.width,
            y: (rect!.height * y) / frame.width,
          },
        });
        log("vertex", "Outline " + frame.filename);
      }
      await click(canvas.getByTestId("polygon-draft-point-0"), "Close polygon");
      await choose(
        sel("Annotation status"),
        "reviewed",
        "Mark source reviewed",
      );
      if (await btn("Save now").isEnabled())
        await click(btn("Save now"), "Save reviewed polygon");
      if (index === 0) await capture("02-reviewed-polygon");
      await click(btn("Close editor"), "Return to image collection");
      await expect(card).toContainText(/reviewed/i);
    }
    if (revised) {
      await guideAction("Run quality checks");
      await click(btn("Run quality control"), "Run project quality control");
      await guideAction("Prepare dataset version");
    } else await nav("Media", "Dataset versions");
    await fill(
      page.getByRole("textbox", { name: "Version name" }),
      version,
      "Name immutable version",
    );
    await choose(
      sel("Split method"),
      "random",
      "Independent generated images use seeded image-level splitting",
    );
    await click(btn("Preview snapshot"), "Preview split");
    await expect(btn("Create immutable version")).toBeEnabled();
    await capture("03-preview-splits");
    await click(btn("Create immutable version"), "Freeze reviewed version");
    await expect(
      page.getByRole("button", { name: new RegExp("v1.*" + version) }).first(),
    ).toBeVisible();
    if (revised) {
      const review = page.getByRole("region", {
        name: "Frozen partition review",
      });
      await expect(review).toBeVisible();
      await writeFile(
        path.join(app.evidenceDir, "frozen-partitions.txt"),
        await review.ariaSnapshot(),
      );
      await capture("03b-frozen-partitions");
      await guideAction("Configure training");
      await expect(
        page.getByRole("region", { name: "Plan training" }),
      ).toContainText("192 px");
      await capture("04a-recommendation");
      await click(
        btn("Create draft with these settings"),
        "Apply architecture, dataset and resource recommendation",
      );
      await expect(sel("Task")).toHaveValue("segment");
      await checkAdvancedStudyAccess(page, "segment", app.evidenceDir);
      await expect(
        page.getByRole("spinbutton", { name: "Image size (px)", exact: true }),
      ).toHaveValue("192");
      await expect(
        page.getByRole("spinbutton", { name: "Epochs", exact: true }),
      ).toHaveValue("25");
      if (process.env.REEFVISION_FIRST_STUDY_EPOCHS)
        await fill(
          page.getByRole("spinbutton", { name: "Epochs", exact: true }),
          process.env.REEFVISION_FIRST_STUDY_EPOCHS,
          "Investigator-selected epochs",
        );
    } else {
      await nav("Models", "Training");
      await click(btn("New draft"), "Create training draft");
      await expect(
        page.getByRole("heading", { name: "Basic settings" }),
      ).toBeVisible();
      const dataset = sel("Frozen dataset");
      await dataset.selectOption({ label: "v1 · " + version });
      log("select", "Frozen dataset");
      await choose(
        sel("Task"),
        "segment",
        "Instance segmentation architecture",
      );
      const preset = sel("Model size or preset");
      const recommended = preset
        .getByRole("option", { name: /yolo11n|yolo11.*nano/i })
        .first();
      const family = sel("Architecture");
      if (await family.getByRole("option", { name: /yolo11/i }).count()) {
        await family.selectOption({
          label: (
            await family
              .getByRole("option", { name: /yolo11/i })
              .first()
              .innerText()
          ).trim(),
        });
        log("select", "Architecture family");
      }
      if (await recommended.count()) {
        await preset.selectOption({
          label: (await recommended.innerText()).trim(),
        });
        log("select", "Architecture size");
      }
      const epochs = process.env.REEFVISION_FIRST_STUDY_EPOCHS ?? "25";
      await fill(
        page.getByRole("spinbutton", { name: "Epochs", exact: true }),
        epochs,
        "Training epochs",
      );
      await fill(
        page.getByRole("spinbutton", { name: "Batch size", exact: true }),
        "4",
        "Training batch",
      );
      await fill(
        page.getByRole("spinbutton", { name: "Image size (px)", exact: true }),
        "192",
        "Training input resolution",
      );
      await choose(sel("Device"), "cuda", "Local GPU");
    }
    await capture("04-training-settings");
    await click(btn("Start training"), "Start scratch training");
    await expect(
      page.getByRole("tab", { name: "Runs", exact: true }),
    ).toHaveAttribute("aria-selected", "true");
    await capture("05-training-progress");
    await expect(
      page.getByText("completed", { exact: true }).first(),
    ).toBeVisible({ timeout: 600_000 });
    await capture("06-completed-run");
    await click(
      btn("Register best segmenter"),
      "Register the completed mask checkpoint",
    );
    await expect(page.getByText(/Best model registered as/)).toBeVisible();
    if (revised) {
      await click(
        btn("Score frozen split"),
        "Score registered checkpoint on validation",
      );
      await expect(
        page.getByRole("heading", { name: "Held-out result" }),
      ).toBeVisible({ timeout: 120_000 });
    } else {
      await click(
        page
          .getByRole("tablist", { name: "Training sections" })
          .getByRole("tab", { name: "Models", exact: true }),
        "Find evaluation in training Models",
      );
      const data = sel("Segmentation holdout dataset");
      await data.selectOption({ index: 1 });
      log("select", "Frozen holdout");
      const candidate = sel("Candidate segmenter");
      await candidate.selectOption({ index: 1 });
      log("select", "Registered candidate");
      await click(btn("Queue held-out evaluation"), "Score the held-out split");
      await expect(
        page.getByText("Candidate mask AP50", { exact: true }),
      ).toBeVisible({ timeout: 120_000 });
    }
    await capture("07-independent-evaluation");
    await writeFile(
      path.join(app.evidenceDir, "evaluation-visible.txt"),
      await page.locator("body").ariaSnapshot(),
    );
    if (revised) {
      await click(
        btn("Predict on new images"),
        "Open Gallery with the registered segmenter",
      );
    } else await nav("Media", "Images & annotation");
    const fresh = frames.at(-1)!;
    const card = page.getByRole("article", {
      name: new RegExp("^" + fresh.filename.replace(".", "[.]") + ","),
    });
    await card.getByRole("checkbox", { name: "Select image" }).check();
    log("select", "New inference photo");
    const ai = page.getByRole("region", { name: "Model inference controls" });
    if (revised)
      await expect(
        ai.getByRole("combobox", { name: "Inference task", exact: true }),
      ).toHaveValue("segmenter");
    else {
      await ai
        .getByRole("combobox", { name: "Inference task", exact: true })
        .selectOption("segmenter");
      log("select", "Mask inference");
    }
    const model = ai.getByRole("combobox", {
      name: "Instance segmentation model",
      exact: true,
    });
    await expect(model).not.toHaveValue("");
    await ai
      .getByRole("spinbutton", { name: "Confidence threshold", exact: true })
      .fill("0.01");
    log("entry", "Predeclared low proposal threshold");
    await click(
      ai.getByRole("button", {
        name: "Run model on selected images",
        exact: true,
      }),
      "Predict on a new unlabelled image",
    );
    await expect(ai.locator("[data-job-status=succeeded]")).toBeVisible({
      timeout: 120_000,
    });
    await capture("08-new-image-inference");
    await writeFile(
      path.join(app.evidenceDir, "inference-visible.txt"),
      await ai.ariaSnapshot(),
    );
    await click(
      card.getByRole("button", { name: "Annotate", exact: true }),
      "Inspect predictions on the unseen image",
    );
    const proposals = page
      .locator("section")
      .filter({
        has: page.getByRole("heading", {
          name: "Prediction proposals",
          exact: true,
        }),
      })
      .last();
    await expect(
      proposals
        .getByText("No pending proposals for the current filters.")
        .or(proposals.getByTestId(/^prediction-row-/).first()),
    ).toBeVisible();
    await expect(proposals.getByText(/^\d+ pending$/)).toBeVisible();
    if (revised) {
      await choose(
        proposals.getByRole("combobox", { name: "Sort predictions" }),
        "confidence-desc",
        "Inspect highest-confidence polygon",
      );
      const proposalRow = proposals.getByTestId(/^prediction-row-/).first();
      const rowKey = await proposalRow.getAttribute("data-testid");
      expect(rowKey).toMatch(/^prediction-row-.+/);
      const outline = page
        .getByTestId(rowKey!.replace("prediction-row-", "proposal-polygon-"))
        .and(page.locator("polygon"));
      await click(proposalRow, "Highlight the displayed polygon");
      await expect(outline).toBeVisible();
      const points = (await outline.getAttribute("points")) ?? "";
      const coordinates = points
        .trim()
        .split(/[\s,]+/)
        .map(Number);
      expect(coordinates.length).toBeGreaterThanOrEqual(6);
      expect(coordinates.length % 2).toBe(0);
      expect(
        coordinates.every(
          (n) => Number.isFinite(n) && n >= 0 && n <= fresh.width,
        ),
      ).toBe(true);
      await writeFile(
        path.join(app.evidenceDir, "visible-proposal-contour.json"),
        JSON.stringify(
          {
            original: fresh.filename,
            width: fresh.width,
            height: fresh.width,
            confidenceText: await proposalRow.innerText(),
            svgPoints: points,
          },
          null,
          2,
        ),
      );
      await capture("08c-source-pixel-outline");
    }
    await capture("08b-unseen-image-review");
    await writeFile(
      path.join(app.evidenceDir, "predictions-visible.txt"),
      await proposals.ariaSnapshot(),
    );
    await context.close();
    await app.restart();
    context = await browser.newContext({
      viewport: { width: 1440, height: 960 },
    });
    page = await context.newPage();
    await page.goto(app.url);
    const intro = page.getByRole("button", {
      name: "Don't show on startup",
      exact: true,
    });
    await page.addLocatorHandler(intro, async () =>
      click(intro, "Dismiss welcome after restart"),
    );
    await click(
      btn("Open " + study),
      "Reopen study after a full backend restart",
    );
    if (revised) {
      await expect(
        guide().getByText("Inference complete.", { exact: true }),
      ).toBeVisible();
      await capture("09a-resumed-guide");
      await nav("Models", "Training");
      await click(
        page
          .getByRole("tablist", { name: "Training sections" })
          .getByRole("tab", { name: "Runs", exact: true }),
        "Recover registered checkpoint with its score",
      );
      await expect(
        page.getByRole("heading", { name: "Held-out result" }),
      ).toBeVisible();
    } else {
      await nav("Models", "Training");
      await click(
        page
          .getByRole("tablist", { name: "Training sections" })
          .getByRole("tab", { name: "Models", exact: true }),
        "Recover registered model and evaluation",
      );
      const saved = sel("Segmentation evaluation history");
      await expect(
        saved.getByRole("option", { name: /completed/ }),
      ).toBeAttached();
      await saved.selectOption({ index: 1 });
      log("select", "Restore score");
      await expect(
        page.getByText("Candidate mask AP50", { exact: true }),
      ).toBeVisible();
    }
    await capture("09-fresh-process");
    await writeFile(
      path.join(app.evidenceDir, "reopened-visible.txt"),
      await page.locator("body").ariaSnapshot(),
    );
    if (revised) {
      // The checkpoint link and ZIP download are the same controls exposed to a researcher.
      const download = async (
        link: ReturnType<Page["locator"]>,
        name: string,
      ) => {
        const [file] = await Promise.all([
          page.waitForEvent("download", { timeout: 45_000 }),
          link.click(),
        ]);
        log("download", name);
        const output = path.join(app.evidenceDir, name);
        await file.saveAs(output);
        return readFile(output);
      };
      const best = await download(
        page.getByRole("link", { name: /^Best checkpoint/ }),
        "downloaded-best.pt",
      );
      expect(best.length).toBeGreaterThan(0);
      await click(
        btn("Export Results Package"),
        "Open the results-package controls",
      );
      const dialog = page.getByRole("dialog", {
        name: "Export Results Package",
      });
      await expect(
        dialog.getByRole("combobox", { name: "Model checkpoints" }),
      ).toHaveValue("best");
      await click(
        dialog.getByRole("button", {
          name: "Export Results Package",
          exact: true,
        }),
        "Build the verified results package",
      );
      await expect(dialog.getByText(/SHA-256 inventory verified/)).toBeVisible({
        timeout: 60_000,
      });
      const zipped = await download(
        dialog.getByRole("link", { name: "Download Results Package" }),
        "downloaded-results.zip",
      );
      const members = generatedZipMembers(zipped);
      const checkpoint = [...members.keys()].find((name) =>
        name.endsWith("/best.pt"),
      );
      expect(checkpoint).toBeTruthy();
      const sha = (b: Buffer) => createHash("sha256").update(b).digest("hex");
      expect(sha(members.get(checkpoint!)!())).toBe(sha(best));
      expect(
        [...members.keys()].some((name) => name.endsWith("/results.csv")),
      ).toBeTruthy();
      expect(
        [...members.keys()].some((name) => name.endsWith(".xlsx")),
      ).toBeTruthy();
      await writeFile(
        path.join(app.evidenceDir, "export-receipt.json"),
        JSON.stringify(
          {
            best_sha256: sha(best),
            best_bytes: best.length,
            zip_sha256: sha(zipped),
            zip_bytes: zipped.length,
            matching_best_member: checkpoint,
            members: [...members.keys()],
          },
          null,
          2,
        ),
      );
      await capture("10-verified-results-package");
    }
  } catch (error) {
    await capture("failure");
    await writeFile(
      path.join(app.evidenceDir, "failure.txt"),
      String(error) + "\n" + (await page.locator("body").ariaSnapshot()),
    );
    throw error;
  } finally {
    await writeFile(
      path.join(app.evidenceDir, "actions.json"),
      JSON.stringify(actions, null, 2),
    );
    await context.close();
    await app.close();
  }
});
