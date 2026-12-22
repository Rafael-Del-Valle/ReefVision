import { expect, type Page } from "@playwright/test";
import { join } from "node:path";
import {
  openDisclosure,
  openProjectTool,
  workspaceTab,
} from "./workspaceNavigation";
import {
  studyIntents,
  type StudyTask,
} from "../../src/features/study-guide/studySteps";

/** Optional control-access campaign, separate from the measured first-use journey. */
export async function checkAdvancedStudyAccess(
  studyPage: Page,
  task: StudyTask,
  output: string,
) {
  if (process.env.REEFVISION_FIRST_STUDY_ADVANCED !== "1") return;
  const projectName = await studyPage
    .getByRole("combobox", { name: "Current project" })
    .locator("option:checked")
    .innerText();
  const page = await studyPage.context().newPage();
  try {
    await page.goto(studyPage.url());
    await page
      .getByRole("button", { name: "Open " + projectName, exact: true })
      .click();
    const guide = page.getByRole("region", { name: "Guided study" });
    for (const intent of ["improve", "import", "train"] as const) {
      await workspaceTab(page, "Overview").click();
      await guide.getByRole("button", { name: "Change study goal" }).click();
      await guide.getByLabel("Research goal").selectOption(intent);
      await guide.getByRole("button", { name: "Save study choices" }).click();
      await expect(
        guide.getByText(studyIntents[intent], { exact: false }).first(),
      ).toBeVisible();
      if (task === "pose") {
        await openProjectTool(page, "Annotation", "ReefPose keypoints");
        const native = page.getByRole("region", {
          name: "First ReefPose study",
        });
        await native
          .getByRole("button", { name: "Frozen cohorts and training" })
          .click();
        await openDisclosure(
          native,
          "Train and compare a native ReefPose candidate",
        );
        await openDisclosure(
          native,
          "Advanced training and evaluation settings",
        );
        const continuation = native.locator("#first-study-pose-continuation");
        await expect(continuation.getByLabel("Batch size")).toBeEditable();
        await expect(
          continuation.getByLabel("Minimum PCK at 0.1"),
        ).toBeEditable();
        await page.screenshot({
          path: join(output, "advanced-" + intent + ".png"),
        });
      } else {
        await openProjectTool(page, "Models", "Training");
        const newRun = page.getByRole("tab", { name: "New Run", exact: true });
        await newRun.click();
        await expect(
          page.getByRole("combobox", { name: "Task", exact: true }),
        ).toHaveValue(task);
        await expect(
          page
            .getByRole("combobox", { name: "Active draft" })
            .locator("option:checked"),
        ).not.toHaveValue("");
        await page.getByRole("button", { name: "Advanced settings" }).click();
        await expect(page.getByLabel("Optimizer")).toBeEnabled();
        await page.screenshot({
          path: join(output, "advanced-" + intent + ".png"),
        });
        await newRun.click();
      }
    }
  } finally {
    await page.close();
  }
}
