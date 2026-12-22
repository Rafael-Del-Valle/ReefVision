import { test, expect } from "@playwright/test";
import { writeFile } from "node:fs/promises";
import path from "node:path";
import { startFirstStudyServer } from "./firstStudyServer";
import { openProjectTool, workspaceTab } from "./workspaceNavigation";
import { detectorStill } from "./ordinaryDetectorFixture";
import { checkAdvancedStudyAccess } from "./firstStudyAdvancedAccess";

test.skip(
  !process.env.REEFVISION_FIRST_POSE_UI,
  "Opt in to start an isolated backend and desktop frontend.",
);
test("a new researcher prepares native ReefPose from ordinary source files", async ({
  page,
}) => {
  test.setTimeout(480000);
  page.setDefaultTimeout(10000);
  const server = await startFirstStudyServer("pose", {
    outputRoot: process.env.REEFVISION_FIRST_STUDY_OUTPUT,
  });
  const started = Date.now();
  const actions: { kind: string; label: string; at: number }[] = [];
  await page.exposeFunction(
    "observeStudyAction",
    (kind: string, label: string) =>
      actions.push({ kind, label, at: Date.now() - started }),
  );
  const configured: { field: string; value: string; at: number }[] = [];
  await page.exposeFunction(
    "observeStudyField",
    (field: string, value: string) =>
      configured.push({ field, value, at: Date.now() - started }),
  );
  await page.addInitScript(() => {
    document.addEventListener(
      "click",
      (event) => {
        const el = (event.target as Element).closest(
          "button,a,label,summary,select,input,svg,[role=tab]",
        );
        if (el)
          void (
            window as unknown as {
              observeStudyAction: (kind: string, label: string) => void;
            }
          ).observeStudyAction(
            el.getAttribute("role") || el.tagName,
            el.getAttribute("aria-label") ||
              el.textContent?.trim().slice(0, 90) ||
              "",
          );
      },
      true,
    );
  });
  await page.addInitScript(() =>
    document.addEventListener(
      "change",
      (e) => {
        const field = e.target;
        if (!(
          field instanceof HTMLInputElement ||
          field instanceof HTMLSelectElement ||
          field instanceof HTMLTextAreaElement
        ))
          return;
        const label =
          field.getAttribute("aria-label") ||
          Array.from(field.labels ?? [])
            .map((l) => l.childNodes[0]?.textContent?.trim())
            .filter(Boolean)
            .join(" ") ||
          field.type;
        const value =
          field instanceof HTMLInputElement && field.type === "file"
            ? Array.from(field.files ?? [])
                .map((f) => f.name)
                .join(", ")
            : field.value;
        void (
          window as unknown as {
            observeStudyField: (field: string, value: string) => void;
          }
        ).observeStudyField(label, value);
      },
      true,
    ),
  );
  let stage = "home";
  const milestones: { name: string; elapsed: number; clicks: number }[] = [];
  const mark = async (name: string) => {
    stage = name;
    milestones.push({
      name,
      elapsed: Date.now() - started,
      clicks: actions.length,
    });
    await page.screenshot({
      path: path.join(
        server.evidenceDir,
        name.replace(/[^a-z0-9]+/gi, "-") + ".png",
      ),
    });
  };
  try {
    await page.goto(server.url);
    const welcome = page.getByRole("dialog", { name: /Welcome/ });
    const newProject = page.getByRole("button", {
      name: "New project",
      exact: true,
    });
    await newProject.waitFor({ state: "attached" });
    if (await welcome.isVisible())
      await welcome.getByRole("button", { name: "Create a project" }).click();
    else await newProject.click();
    const create = page.getByRole("dialog", { name: "Create project" });
    await create.getByLabel("Project name").fill("First native landmark study");
    if (await create.getByLabel("Study focus").count()) {
      await create.getByLabel("Study focus").selectOption("pose");
      await create.getByLabel("Research goal").selectOption("train");
      await create.getByLabel("Use guided study").check();
    }
    await create.getByRole("button", { name: "Create project" }).click();
    stage = "project created";
    await page.screenshot({
      path: path.join(server.evidenceDir, "01-project.png"),
    });
    await openProjectTool(page, "Media", "Images & annotation");
    const sources = [0, 1, 2, 3].map((i) => ({
      ...detectorStill(i).file,
      name: [
        "training-source.png",
        "validation-source.png",
        "held-out-source.png",
        "inference-source.png",
      ][i],
    }));
    await page.getByLabel("Import files").setInputFiles(sources);
    await expect(page.getByText("4 files processed")).toBeVisible();
    stage = "ordinary sources imported";
    if (
      process.env.REEFVISION_FIRST_STUDY_BASELINE &&
      stage === "ordinary sources imported"
    ) {
      await openProjectTool(page, "Annotation", "Classes");
      const form = page.locator("form").filter({
        has: page.getByRole("heading", { name: "Add annotation class" }),
      });
      await form
        .getByRole("textbox", { name: "Name", exact: true })
        .fill("Controlled specimen");
      await form
        .getByRole("button", { name: "Add class", exact: true })
        .click();
      await expect(
        page.getByText("Controlled specimen", { exact: true }).first(),
      ).toBeVisible();
    }
    await openProjectTool(page, "Annotation", "ReefPose keypoints");
    await expect(
      page.getByRole("heading", { name: "Anatomical skeleton designer" }),
    ).toBeVisible();
    await page.screenshot({
      path: path.join(server.evidenceDir, "02-pose-entry.png"),
    });
    await mark("Imported four independent ordinary images");
    const guided = page.getByRole("region", { name: "First ReefPose study" });
    if (await guided.count()) {
      await guided
        .getByLabel("New study animal class")
        .fill("Controlled specimen");
      await guided
        .getByRole("button", { name: "Add study animal class" })
        .click();
    }
    const anatomy = page.locator("#pose-anatomy");
    await anatomy.getByLabel("Template name").fill("Two fiducial corners");
    for (const [i, name] of ["Anterior", "Posterior"].entries()) {
      await anatomy.getByRole("button", { name: "Add landmark" }).click();
      await anatomy
        .getByLabel("Stable landmark ID")
        .nth(i)
        .fill(name.toLowerCase());
      await anatomy.getByLabel("Anatomical name").nth(i).fill(name);
    }
    await anatomy.getByRole("button", { name: "Save template" }).click();
    await expect(anatomy.getByText("Saved revision 1")).toBeVisible();
    await mark("Anatomical template saved");
    const galleryToggle = page.getByText(
      "Open a gallery still for pose review",
      { exact: true },
    );
    await galleryToggle.click();
    async function openStill(i: number) {
      await page
        .getByRole("combobox", { name: "Gallery image", exact: true })
        .selectOption({ label: sources[i].name });
      await page
        .getByRole("button", { name: "Open still in pose editor" })
        .click();
      await expect(
        page
          .locator("#pose-media-source")
          .getByRole("combobox", { name: "Video", exact: true })
          .locator("option:checked"),
      ).toContainText(sources[i].name);
    }
    async function markLandmarks(i: number) {
      const editor = page.getByRole("region", {
        name: "Pose annotation editor",
      });
      await expect(editor).toBeVisible();
      const geom = detectorStill(i).box;
      for (const [name, x, y] of [
        ["Anterior", geom.x_min, geom.y_min],
        ["Posterior", geom.x_max, geom.y_max],
      ] as const) {
        await editor
          .getByRole("button", { name: "Place " + name, exact: true })
          .click();
        const image = editor.locator("svg image");
        await image.scrollIntoViewIfNeeded();
        const r = await image.boundingBox();
        if (!r) throw Error("Source pixels unavailable");
        await page.mouse.click(
          r.x + (x * r.width) / 96,
          r.y + (y * r.height) / 96,
        );
      }
      await editor.getByRole("button", { name: "Save pose" }).click();
      await expect(
        editor.getByRole("status").filter({ hasText: /Saved revision/ }),
      ).toBeVisible();
    }
    if (process.env.REEFVISION_FIRST_STUDY_BASELINE) {
      await openStill(0);
      await page
        .locator("#pose-media-source")
        .getByRole("button", { name: "Extract review frames" })
        .click();
      const tracks = page.locator("#pose-edit-tracks");
      await tracks
        .getByRole("combobox", { name: "Identity class", exact: true })
        .selectOption({ label: "Controlled specimen" });
      await tracks
        .getByRole("combobox", { name: "Status", exact: true })
        .selectOption("verified");
      await tracks
        .getByRole("button", { name: "Add keyframe at frame 0" })
        .click();
      await tracks
        .getByRole("button", { name: "Save track", exact: true })
        .click();
      await markLandmarks(0);
      await mark("Landmarks saved on first source");
      await mark("First verified source landmarks saved");
      await page
        .getByRole("button", { name: "Create pose acquisition round" })
        .click();
      await expect(
        page
          .getByText(
            /No eligible video tracks|No canonical temporal pose observations/,
          )
          .first(),
      ).toBeVisible();
      await expect(
        page.getByRole("button", { name: "Freeze verified training dataset" }),
      ).toHaveCount(0);
      await mark("Baseline manual cohort freeze unavailable");
      return;
    }
    await expect(guided).toBeVisible();
    for (const [i, role] of [
      "training",
      "validation",
      "evaluation",
    ].entries()) {
      await openStill(i);
      await expect(guided.getByText(new RegExp(sources[i].name))).toBeVisible();
      await guided
        .getByRole("button", { name: "Prepare source pixels for annotation" })
        .click();
      await guided
        .getByRole("button", { name: "Use full source for one animal" })
        .click();
      await guided
        .getByRole("button", { name: "Start manual animal track" })
        .click();
      await markLandmarks(i);
      if (i === 0) await mark("Landmarks saved on first source");
      await guided
        .getByLabel("Recording or specimen group")
        .fill("recording-" + i);
      await guided.getByLabel("Individual animal ID").fill("animal-" + i);
      await guided.getByLabel("Independent cohort role").selectOption(role);
      await guided
        .getByLabel("Reviewed by", { exact: true })
        .fill("Study reviewer");
      await guided.getByLabel(/I verified these landmarks/).check();
      await guided
        .getByRole("button", { name: "Verify and freeze reviewed poses" })
        .click();
      await expect(
        guided.getByText("Frozen " + role + " cohort", { exact: false }),
      ).toBeVisible();
      await mark("Verified and froze " + role);
    }
    await checkAdvancedStudyAccess(page, "pose", server.evidenceDir);
    await guided
      .getByRole("button", { name: "Frozen cohorts and training" })
      .click();
    await guided
      .getByText("Train and compare a native ReefPose candidate")
      .click();
    const continuation = guided.locator("#first-study-pose-continuation");
    await continuation
      .getByLabel("Validation dataset")
      .selectOption({ index: 1 });
    await continuation
      .getByLabel("Evaluation dataset")
      .selectOption({ index: 1 });
    await continuation.getByLabel("Epochs").fill("1");
    await continuation.getByLabel("Training device").selectOption("cpu");
    await continuation
      .getByRole("button", { name: "Queue native training" })
      .click();
    await expect(continuation.getByText(/^Training succeeded/)).toBeVisible({
      timeout: 180000,
    });
    await mark("Scratch CPU training succeeded");
    await continuation
      .getByRole("button", { name: "Register and compare on held-out truth" })
      .click();
    await expect(continuation.getByText(/^Comparison succeeded/)).toBeVisible({
      timeout: 120000,
    });
    await expect(
      continuation.getByRole("table", { name: "Held-out localization" }),
    ).toBeVisible();
    await mark("Independent evaluation displayed");
    await writeFile(
      path.join(server.evidenceDir, "visible-held-out-report.txt"),
      await continuation.innerText(),
    );
    const downloadPromise = page.waitForEvent("download");
    await guided
      .getByRole("link", { name: "Download frozen review package" })
      .first()
      .click();
    const download = await downloadPromise;
    await download.saveAs(
      path.join(server.evidenceDir, "reviewed-package.zip"),
    );
    const checkpointDownload = page.waitForEvent("download");
    await continuation
      .getByRole("link", { name: "Download native ReefPose checkpoint" })
      .click();
    const checkpoint = path.join(server.evidenceDir, "exported-native-best.pt");
    await (await checkpointDownload).saveAs(checkpoint);
    await openStill(3);
    await guided
      .getByRole("button", { name: "Native model and inference" })
      .click();
    await guided
      .getByRole("button", { name: "Open native inference controls" })
      .click();
    await expect(
      page.getByRole("combobox", { name: "Tracking model", exact: true }),
    ).toBeFocused();
    await page
      .getByRole("button", { name: /Run pose|Run native ReefPose/ })
      .click();
    await expect(
      page
        .getByRole("table")
        .filter({
          has: page.getByRole("columnheader", {
            name: "Observations",
            exact: true,
          }),
        })
        .getByRole("cell", { name: "completed", exact: true })
        .first(),
    ).toBeVisible({ timeout: 100000 });
    await mark("New source inference completed");
    await writeFile(
      path.join(server.evidenceDir, "visible-unseen-source-run.txt"),
      await page
        .getByRole("table")
        .filter({
          has: page.getByRole("columnheader", {
            name: "Observations",
            exact: true,
          }),
        })
        .innerText(),
    );
    await server.restart();
    await page.reload();
    const reopen = page.getByRole("button", {
      name: "Open First native landmark study",
      exact: true,
    });
    const workspaces = page.getByRole("tablist", {
      name: "Workspaces",
      exact: true,
    });
    await expect(reopen.or(workspaces)).toBeVisible();
    if (await reopen.isVisible()) await reopen.click();
    await openProjectTool(page, "Annotation", "ReefPose keypoints");
    await guided
      .getByRole("button", { name: "Frozen cohorts and training" })
      .click();
    await guided
      .getByText("Train and compare a native ReefPose candidate")
      .click();
    await expect(guided.getByText(/^Comparison succeeded/)).toBeVisible();
    await mark("Independent result reopened after service restart");
    await page
      .getByRole("combobox", { name: "Current project" })
      .selectOption({ label: "All projects" });
    await page
      .getByRole("button", { name: "New project", exact: true })
      .click();
    const importProject = page.getByRole("dialog", { name: "Create project" });
    await importProject
      .getByLabel("Project name")
      .fill("Imported native study");
    await importProject.getByLabel("Study focus").selectOption("pose");
    await importProject.getByLabel("Research goal").selectOption("import");
    await importProject.getByLabel("Use guided study").check();
    await importProject.getByRole("button", { name: "Create project" }).click();
    const overview = page.getByRole("region", { name: "Guided study" }).first();
    async function followNext(name: string, count: number) {
      await workspaceTab(page, "Overview").click();
      await expect(
        overview.getByText(count + " of 4 steps complete", { exact: true }),
      ).toBeVisible({ timeout: 20000 });
      await overview
        .locator(".rv-study-next")
        .getByRole("button", { name, exact: true })
        .click();
    }
    await followNext("Open model registration", 0);
    await guided
      .getByLabel("Native ReefPose checkpoint (.pt)")
      .setInputFiles(checkpoint);
    await guided
      .getByRole("button", { name: "Register native ReefPose checkpoint" })
      .click();
    await expect(guided.getByText(/Registered native model/)).toBeVisible({
      timeout: 45000,
    });
    await mark("Exported checkpoint registered in new native project");
    await followNext("Import recordings", 1);
    await guided.getByLabel("Import ordinary pose images").setInputFiles({
      ...detectorStill(4).file,
      name: "new-external-source.png",
    });
    await expect(guided.getByText(/^1 imported/)).toBeVisible();
    await page
      .getByText("Open a gallery still for pose review", { exact: true })
      .click();
    await page
      .getByRole("combobox", { name: "Gallery image", exact: true })
      .selectOption({ label: "new-external-source.png" });
    await page
      .getByRole("button", { name: "Open still in pose editor" })
      .click();
    await expect(
      page
        .locator("#pose-media-source")
        .getByRole("combobox", { name: "Video", exact: true })
        .locator("option:checked"),
    ).toContainText("new-external-source.png");
    await followNext("Review checkpoint landmarks", 2);
    await guided
      .getByRole("button", { name: "Open native inference controls" })
      .click();
    await expect(
      page.getByText("Anterior → Posterior", { exact: false }),
    ).toBeVisible();
    await page
      .getByRole("button", { name: "Use checkpoint landmark order" })
      .click();
    await page.getByRole("button", { name: "Save landmark schema" }).click();
    const importedInference = page.getByRole("button", {
      name: /Run pose|Run native ReefPose/,
    });
    await followNext("Begin inference", 3);
    await guided
      .getByRole("button", { name: "Open native inference controls" })
      .click();
    await expect(importedInference).toBeEnabled();
    await importedInference.click();
    const importedTable = page.getByRole("table").filter({
      has: page.getByRole("columnheader", {
        name: "Observations",
        exact: true,
      }),
    });
    await expect(
      importedTable.getByRole("cell", { name: "completed", exact: true }),
    ).toBeVisible({ timeout: 100000 });
    await writeFile(
      path.join(server.evidenceDir, "visible-imported-model-run.txt"),
      await importedTable.innerText(),
    );
    await mark("Imported model completed inference on new independent source");

    await workspaceTab(page, "Overview").click();
    await expect(
      overview.getByText("4 of 4 steps complete", { exact: true }),
    ).toBeVisible({ timeout: 20000 });
    await mark("Native import overview counts all four stages");
    await server.restart();
    await page.reload();
    const reopenImport = page.getByRole("button", {
      name: "Open Imported native study",
      exact: true,
    });
    await expect(reopenImport.or(workspaces)).toBeVisible();
    if (await reopenImport.isVisible()) await reopenImport.click();
    await workspaceTab(page, "Overview").click();
    await expect(
      overview.getByText("4 of 4 steps complete", { exact: true }),
    ).toBeVisible({ timeout: 20000 });
    await writeFile(
      path.join(server.evidenceDir, "visible-restored-import-overview.txt"),
      await overview.innerText(),
    );
    await mark("Native import overview and choice restored after restart");
  } finally {
    await page.screenshot({
      path: path.join(server.evidenceDir, "last-visible-screen.png"),
    });
    await writeFile(
      path.join(server.evidenceDir, "journey.json"),
      JSON.stringify(
        {
          stage,
          milestones,
          configured,
          actions,
          elapsedMs: Date.now() - started,
          visible: await page.locator("body").innerText(),
        },
        null,
        2,
      ),
    );
    await server.close();
  }
});
