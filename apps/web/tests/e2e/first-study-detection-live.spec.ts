import { expect, test, type Locator } from "@playwright/test";
import { createHash } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { detectorStill } from "./ordinaryDetectorFixture";
import { startFirstStudyServer } from "./firstStudyServer";
import { exerciseDetectorGoals } from "./first-study-detection-goals";
import { checkAdvancedStudyAccess } from "./firstStudyAdvancedAccess";

test("first detector study from an empty profile using researcher controls", async ({
  playwright,
}) => {
  test.skip(
    process.env.REEFVISION_FIRST_STUDY_DETECT !== "1",
    "Opt-in real local detector fit",
  );
  test.setTimeout(480_000);
  const app = await startFirstStudyServer("detection");
  const project = "First detector study";
  const version = "Reviewed field groups";
  const revised = process.env.REEFVISION_FIRST_STUDY_REVISED === "1";
  const started = performance.now();
  const actions: { kind: string; label: string; ms: number; phase: string }[] =
    [];
  const evidence: Record<string, unknown> = {
    revised,
    project,
    version,
    actions,
  };
  let phase = "Create project";
  const launchBrowser = () =>
    playwright.chromium.launchPersistentContext(
      join(app.evidenceDir, "browser-profile"),
      {
        viewport: { width: 1440, height: 960 },
        executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH,
        headless: true,
      },
    );
  let context = await launchBrowser();
  let page = context.pages()[0];
  page.setDefaultTimeout(12000);
  const save = async () =>
    writeFile(
      join(app.evidenceDir, "detect-study.json"),
      JSON.stringify(evidence, null, 2),
    );
  const act = async (
    kind: string,
    label: string,
    work: () => Promise<unknown>,
  ) => {
    evidence.currentAction = label;
    await work();
    actions.push({
      kind,
      label,
      ms: Math.round(performance.now() - started),
      phase,
    });
    await save();
  };
  const click = (l: Locator, label: string, kind = "click") =>
    act(kind, label, () => l.click());
  const fill = (l: Locator, value: string, label: string) =>
    act("field", label, () => l.fill(value));
  const select = (
    l: Locator,
    value: string | { index: number },
    label: string,
  ) => act("field", label, () => l.selectOption(value));
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  const field = (name: string) => page.getByLabel(name);
  const guide = () =>
    page.getByRole("region", { name: "Guided study" }).first();
  const guidedAction = async (name: string) => {
    const next = guide().getByRole("button", { name, exact: true }).first();
    await expect(next).toBeVisible({ timeout: 15000 });
    await click(next, name, "navigation");
  };
  const tool = async (group: string, leaf: string) => {
    for (const [label, tab] of [
      [
        group,
        page
          .getByRole("tab", { name: group, exact: true })
          .and(page.locator("[data-workspace-group]")),
      ],
      [
        leaf,
        page
          .getByRole("tablist", { name: group, exact: true })
          .getByRole("tab", { name: leaf, exact: true }),
      ],
    ] as const) {
      if ((await tab.getAttribute("aria-selected")) !== "true")
        await click(tab, label, "navigation");
    }
  };
  const shot = async (name: string, anchor?: Locator) => {
    if (anchor) await anchor.scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(app.evidenceDir, name + ".png") });
    await save();
  };
  const input = (index: number) => detectorStill(index);
  const stills = Array.from({ length: 10 }, (_, i) => input(i));
  const editor = () => page.getByTestId("annotation-editor");
  const card = (name: string) =>
    page.getByRole("article", { name: new RegExp(name.replace(".", "\\.")) });
  const draw = async (frame: ReturnType<typeof detectorStill>) => {
    const canvas = editor().getByTestId("annotation-canvas");
    await click(
      editor().getByRole("button", { name: "Box tool", exact: true }),
      "Box tool",
    );
    await canvas.scrollIntoViewIfNeeded();
    const coords = await canvas.evaluate((el, box) => {
      const matrix = el.querySelector("g")?.getScreenCTM();
      if (!matrix) throw Error("Missing source-to-screen transform");
      return [
        [box.x_min, box.y_min],
        [box.x_max, box.y_max],
      ].map(([x, y]) => {
        const p = new DOMPoint(x, y).matrixTransform(matrix);
        return { x: p.x, y: p.y };
      });
    }, frame.box);
    await act("pointer gesture", "Draw reviewed reference", async () => {
      await page.mouse.move(coords[0].x, coords[0].y);
      await page.mouse.down();
      await page.mouse.move(coords[1].x, coords[1].y, { steps: 6 });
      await page.mouse.up();
    });
    await expect(canvas.locator("[data-testid^=annotation-]")).toHaveCount(1);
    await select(
      editor().getByLabel("Annotation status"),
      "reviewed",
      "Mark image reviewed",
    );
    await click(
      editor().getByRole("button", { name: "Save now" }),
      "Save reviewed annotation",
    );
    await expect(editor().getByTestId("annotation-save-state")).toHaveText(
      "Saved",
    );
  };
  const comparisonPanel = async () => {
    await tool("Models", "Model Hub");
    for (const title of [
      "Evaluation and scientific comparison",
      "Static-image human–model comparison",
    ]) {
      const summary = page.getByText(title, { exact: true });
      if ((await summary.locator("..").getAttribute("open")) === null)
        await click(summary, title);
    }
    return page
      .getByText("Static-image human–model comparison", { exact: true })
      .locator("..");
  };
  try {
    await page.goto(app.url);
    await expect(
      page.getByRole("heading", { name: "No projects yet" }),
    ).toBeVisible();
    await click(button("Create project"), "Create project dialog");
    const dialog = page.getByRole("dialog", { name: "Create project" });
    await fill(dialog.getByLabel("Project name"), project, "Project name");
    if (revised) {
      const choose = dialog.getByLabel("Use guided study");
      if (!(await choose.isChecked())) await click(choose, "Use guided study");
      await expect(dialog.getByLabel("Study focus")).toHaveValue("detect");
      await expect(dialog.getByLabel("Research goal")).toHaveValue("train");
    }
    await click(
      dialog.getByRole("button", { name: "Create project", exact: true }),
      "Create study",
    );
    const importSources = async () =>
      act("upload", "Import ten source images", () =>
        field("Import files").setInputFiles(stills.map((i) => i.file)),
      );
    if (revised) {
      await guidedAction("Import images");
      await importSources();
      await guidedAction("Define classes");
    } else await tool("Annotation", "Classes");
    const cls = page.locator("form").filter({
      has: page.getByRole("heading", { name: "Add annotation class" }),
    });
    await fill(
      cls.getByRole("textbox", { name: "Name", exact: true }),
      "Square",
      "Class name",
    );
    await click(
      cls.getByRole("button", { name: "Add class", exact: true }),
      "Add class",
    );
    phase = "Import and review";
    await tool("Media", "Images & annotation");
    if (!revised) await importSources();
    for (const [index, frame] of stills.entries()) {
      const row = card(frame.file.name);
      await click(
        row.getByText("Image details", { exact: true }),
        "Open image details",
      );
      await fill(
        row.getByLabel("Group key", { exact: true }),
        "Survey " + Math.floor(index / 2),
        "Group key",
      );
      await click(
        row.getByRole("button", { name: "Save metadata", exact: true }),
        "Save group key",
      );
      await click(
        row.getByRole("button", { name: "Annotate", exact: true }),
        "Open image editor",
      );
      await draw(frame);
      if (!index)
        await shot(
          "01-reviewed-box",
          editor().getByTestId("annotation-canvas"),
        );
      await click(
        editor().getByRole("button", { name: "Back to gallery", exact: true }),
        "Return to gallery",
      );
    }
    phase = "Quality control";
    if (revised) await guidedAction("Run quality checks");
    else await tool("Annotation", "Quality control");
    await click(button("Run quality control"), "Run project quality control");
    await expect(
      page.getByRole("heading", { name: "succeeded", exact: true }),
    ).toBeVisible({ timeout: 30000 });
    await shot("02a-project-quality");
    phase = "Freeze reviewed groups";
    if (revised) await guidedAction("Prepare dataset version");
    else await tool("Media", "Dataset versions");
    await fill(field("Version name"), version, "Version name");
    // Five groups of two form 3/1/1 independent cohorts.
    for (const [label, value] of [
      ["Train ratio", "0.6"],
      ["Validation ratio", "0.2"],
      ["Test ratio", "0.2"],
    ]) {
      if ((await field(label).inputValue()) !== value)
        await fill(field(label), value, label);
    }
    await click(button("Preview snapshot"), "Preview split");
    await expect(
      page.getByRole("heading", { name: "Snapshot summary" }),
    ).toBeVisible();
    await shot(
      "02-partition-preview",
      page.getByRole("heading", { name: "Snapshot summary" }),
    );
    await click(button("Create immutable version"), "Freeze version");
    const checksum = page.getByText(/Manifest checksum: [0-9a-f]{64}/);
    await expect(checksum).toBeVisible();
    evidence.manifestSha256 = (await checksum.innerText()).match(
      /[0-9a-f]{64}/,
    )![0];
    await shot("03-frozen-membership", checksum);
    if (revised) {
      const frozen = page.getByRole("region", {
        name: "Frozen partition review",
      });
      await click(
        frozen.getByText("Object classes by split"),
        "Inspect class support",
      );
      await expect(frozen.getByRole("row", { name: /Square/ })).toHaveText(
        /Square6 boxes.*2 boxes.*2 boxes/,
      );
      await shot("03b-frozen-classes", frozen);
    }
    phase = "Configure and train";
    if (revised) {
      await click(
        button("Train with this version"),
        "Train with this version",
        "navigation",
      );
      const plan = page.getByRole("region", { name: "Plan training" });
      await expect(
        plan.getByLabel("Reviewed dataset").locator("option:checked"),
      ).toContainText(version);
      await expect(plan.getByLabel("Study task")).toHaveValue("detect");
      await select(
        plan.getByLabel("Training budget"),
        "check",
        "Short training budget",
      );
      await shot("03c-proposed-training", plan);
      await click(
        plan.getByRole("button", { name: "Create draft with these settings" }),
        "Create recommended draft",
      );
    } else {
      await tool("Models", "Training");
      await click(button("New draft"), "Create training draft");
      await select(
        field("Frozen dataset"),
        { index: 1 },
        "Choose frozen version",
      );
    }
    await expect(
      field("Frozen dataset").locator("option:checked"),
    ).toContainText(version);
    if (revised)
      await checkAdvancedStudyAccess(page, "detect", app.evidenceDir);
    const nameField = field("Run name");
    await fill(nameField, "First square detector", "Run name");
    const basic = page.locator("article").filter({
      has: page.getByRole("heading", { name: "Basic settings", exact: true }),
    });
    for (const [label, value] of [
      ["Epochs", "3"],
      ["Batch size", "2"],
      ["Image size (px)", "96"],
    ])
      if (
        (await basic.getByLabel(label, { exact: true }).inputValue()) !== value
      )
        await fill(basic.getByLabel(label, { exact: true }), value, label);
    if ((await basic.getByLabel("Device").inputValue()) !== "cpu")
      await select(basic.getByLabel("Device"), "cpu", "CPU device");
    evidence.trainingSettings = {
      epochs: await basic.getByLabel("Epochs", { exact: true }).inputValue(),
      batch: await basic.getByLabel("Batch size", { exact: true }).inputValue(),
      pixels: await basic
        .getByLabel("Image size (px)", { exact: true })
        .inputValue(),
      device: await basic.getByLabel("Device").inputValue(),
    };
    const modelSelection = page.locator("article").filter({
      has: page.getByRole("heading", { name: "Task-first model selection" }),
    });
    const task = modelSelection.getByLabel(/^Task/);
    if ((await task.inputValue()) !== "detect")
      await select(task, "detect", "Object detection");
    const preset = modelSelection.getByLabel("Model size or preset");
    if ((await preset.inputValue()) !== "ultralytics/yolo11/detect/n") {
      await select(
        modelSelection.getByLabel(/^Architecture/),
        "YOLO11",
        "Architecture",
      );
      await select(preset, "ultralytics/yolo11/detect/n", "Nano detector");
    }
    await click(button("Start training"), "Start training");
    const reg = button("Register best detector");
    await expect(reg).toBeEnabled({ timeout: 180000 });
    await shot("04-completed-training", reg);
    await click(reg, "Register trained checkpoint");
    await expect(page.getByText(/Best model registered as/)).toBeVisible({
      timeout: 30000,
    });
    const privateCheckpoint = join(app.evidenceDir, "trained-best.pt");
    if (revised) {
      const downloadStarted = performance.now();
      const download = page.waitForEvent("download", { timeout: 20000 });
      await page.getByRole("link", { name: /Best checkpoint/ }).click();
      await (await download).saveAs(privateCheckpoint);
      evidence.supplementaryCheckpointDownload = {
        clicks: 1,
        elapsedMs: Math.round(performance.now() - downloadStarted),
        sha256: createHash("sha256")
          .update(await readFile(privateCheckpoint))
          .digest("hex"),
      };
    }
    if (revised) {
      phase = "Held-out checkpoint evaluation";
      const panel = page.getByRole("region", {
        name: "Evaluate registered checkpoint",
      });
      await expect(panel).toBeVisible();
      const split = panel.getByRole("combobox", { name: /split|partition/i });
      if ((await split.inputValue()) !== "test")
        await select(split, "test", "Reserved test partition");
      await click(
        panel.getByRole("button", { name: "Score frozen split" }),
        "Score held-out checkpoint",
      );
      await expect(
        panel.getByRole("heading", { name: "Held-out result" }),
      ).toBeVisible({ timeout: 90000 });
      evidence.evaluationText = await panel.innerText();
      await expect(panel.getByRole("status")).toContainText(
        /test · completed · 2 frozen images/,
      );
      const metrics = await panel.locator("dl").innerText();
      expect(metrics).toMatch(
        /Box AP50[\s\S]*Precision[\s\S]*Recall[\s\S]*Count MAE/,
      );
      evidence.checkpointMetrics = metrics;
      await shot("05-frozen-test-evaluation", panel);
      await click(
        panel.getByRole("button", { name: "Predict on new images" }),
        "Predict on new images",
        "navigation",
      );
    } else {
      phase = "Held-out count evaluation";
      const cmp = await comparisonPanel();
      await select(
        cmp.getByLabel("Reviewed reference dataset"),
        { index: 1 },
        "Frozen test reference",
      );
      await expect(
        cmp.getByLabel("Reference images").locator("option:checked"),
      ).toHaveText(/Reviewed test split \(2\)/);
      await select(
        cmp.getByLabel("Primary detector"),
        { index: 1 },
        "Registered detector",
      );
      await click(
        cmp.getByText("Inference and agreement settings", { exact: true }),
        "Open evaluation settings",
      );
      await select(cmp.getByLabel("Device"), "cpu", "CPU comparison");
      await click(
        cmp.getByRole("button", { name: "Run count comparison" }),
        "Run frozen test comparison",
      );
      const report = page.getByRole("region", {
        name: "Static count comparison result",
      });
      await expect(report).toBeVisible({ timeout: 90000 });
      evidence.evaluationText = await report.innerText();
      const download = page.waitForEvent("download");
      await click(
        report.getByRole("link", { name: "Download evidence JSON" }),
        "Export evaluation",
      );
      const exportFile = join(app.evidenceDir, "held-out-result.json");
      await (await download).saveAs(exportFile);
      const raw = await readFile(exportFile);
      evidence.reportSha256 = createHash("sha256").update(raw).digest("hex");
      const measured = JSON.parse(raw.toString()).snapshot;
      expect(measured.evaluation_status).toBe("held_out");
      expect(measured.results[0].images).toHaveLength(2);
      for (const row of measured.results[0].images) {
        expect(row.status).toBe("inferred");
        expect(row.counts[0].reference).toBe(1);
      }
      await shot("05-frozen-test-evaluation", report);
      await tool("Media", "Images & annotation");
    }
    phase = "Run external image inference";
    const heldOut = input(15);
    await act("upload", "Import unseen image", () =>
      field("Import files").setInputFiles(heldOut.file),
    );
    await click(
      card(heldOut.file.name).getByRole("button", {
        name: "Annotate",
        exact: true,
      }),
      "Open unseen image",
    );
    const eligible = editor().getByLabel("Trained or imported model");
    await expect(eligible.locator("option:checked")).toHaveText(
      "First square detector best",
    );
    await fill(
      editor().getByLabel("Deployment confidence"),
      "0",
      "Proposal visibility threshold",
    );
    await select(
      editor().getByLabel("Deployment device"),
      "cpu",
      "CPU inference",
    );
    await click(
      editor().getByRole("button", { name: "Run model on this image" }),
      "Run new image inference",
    );
    await expect(editor().getByText(/Model job succeeded/)).toBeVisible({
      timeout: 60000,
    });
    const predictions = editor().locator("[data-testid^=prediction-row-]");
    await expect(predictions.first()).toBeVisible();
    evidence.pendingProposals = await predictions.count();
    await shot("06-real-inference", predictions.first());
    phase = "Restart and reopen";
    await context.close();
    await app.restart();
    context = await launchBrowser();
    page = context.pages()[0];
    page.setDefaultTimeout(12000);
    await page.goto(app.url);
    await click(button("Open " + project), "Reopen project");
    await tool("Media", "Dataset versions");
    await expect(
      page.getByText("Manifest checksum: " + evidence.manifestSha256),
    ).toBeVisible();
    if (revised) {
      await tool("Models", "Training");
      const runs = page.getByRole("tab", { name: "Runs", exact: true });
      if ((await runs.getAttribute("aria-selected")) !== "true")
        await click(runs, "Training runs", "navigation");
      const savedRun = page.getByRole("button", {
        name: /First square detector.*completed/i,
      });
      await click(savedRun, "Reopen completed detector run");
      await expect(
        page.getByRole("heading", { name: "Held-out result" }),
      ).toBeVisible({ timeout: 25000 });
      const reopened = page.getByRole("region", {
        name: "Evaluate registered checkpoint",
      });
      await expect(reopened.getByRole("status")).toContainText(
        /test · completed · 2 frozen images/,
      );
      expect(await reopened.locator("dl").innerText()).toEqual(
        evidence.checkpointMetrics,
      );
    } else {
      const savedPanel = await comparisonPanel();
      await select(
        savedPanel.getByLabel("Saved count comparison"),
        { index: 1 },
        "Reopen comparison",
      );
      await expect(
        page.getByRole("region", { name: "Static count comparison result" }),
      ).toBeVisible();
    }
    await tool("Media", "Images & annotation");
    await click(
      card(heldOut.file.name).getByRole("button", {
        name: "Annotate",
        exact: true,
      }),
      "Reopen inferred still",
    );
    await expect(
      editor().locator("[data-testid^=prediction-row-]"),
    ).toHaveCount(Number(evidence.pendingProposals));
    await expect(
      editor()
        .getByTestId("annotation-canvas")
        .locator("[data-testid^=annotation-]"),
    ).toHaveCount(0);
    await shot("07-cold-readback", editor());
    evidence.coreElapsedMs = Math.round(performance.now() - started);
    if (revised) {
      phase = "Other research goals";
      await editor()
        .getByRole("button", { name: "Back to gallery", exact: true })
        .click();
      evidence.otherGoals = await exerciseDetectorGoals(
        page,
        app.evidenceDir,
        privateCheckpoint,
        String(evidence.manifestSha256),
      );
    }
    evidence.status = "passed";
  } catch (error) {
    evidence.status = "failed";
    evidence.phase = phase;
    evidence.error = String(error);
    await writeFile(
      join(app.evidenceDir, "visible-state.txt"),
      await page
        .locator("body")
        .innerText()
        .catch(() => "Page closed"),
    );
    await page
      .screenshot({ path: join(app.evidenceDir, "failure.png") })
      .catch(() => {});
    throw error;
  } finally {
    evidence.elapsedMs = Math.round(performance.now() - started);
    await save();
    await context.close();
    await app.close();
  }
});
