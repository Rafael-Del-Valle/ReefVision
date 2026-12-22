import { expect, test } from "@playwright/test";
import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { startFirstStudyServer } from "./firstStudyServer";

test("reports a stopped sidecar and rediscovers the saved project without reloading", async ({
  page,
}) => {
  test.skip(
    process.env.REEFVISION_STUDY_SERVICE_RECOVERY !== "1",
    "Requires an isolated source sidecar",
  );
  test.setTimeout(180_000);
  const app = await startFirstStudyServer("service-recovery");
  const project = "Generated service continuity";
  const version = page.getByText("Local service 2.0.0", { exact: true });
  const unavailable = page.getByText("Service unavailable", { exact: true });
  const started = performance.now();
  let observedOffline = 0;
  try {
    await page.goto(app.url);
    const dismiss = page.getByRole("button", {
      name: "Don't show on startup",
      exact: true,
    });
    await page.addLocatorHandler(dismiss, () => dismiss.click());
    await expect(version).toBeVisible();
    await page
      .getByRole("button", { name: "New project", exact: true })
      .click();
    const dialog = page.getByRole("dialog", { name: "Create project" });
    await dialog.getByLabel("Project name").fill(project);
    await dialog
      .getByRole("button", { name: "Create project", exact: true })
      .click();
    const current = page.getByRole("combobox", {
      name: "Current project",
      exact: true,
    });
    await expect(current.locator("option:checked")).toHaveText(project);
    const projectId = await current.inputValue();
    const renderer = await page.evaluate(() => performance.timeOrigin);
    const shutdown = performance.now();
    await app.restart(async () => {
      await expect(unavailable).toBeVisible({ timeout: 45_000 });
      observedOffline = performance.now();
      await expect(version).toHaveCount(0);
      await expect(current).toHaveValue(projectId);
    });
    const listening = performance.now();
    await expect(version).toBeVisible({ timeout: 45_000 });
    const observedRecovery = performance.now();
    await expect(unavailable).toHaveCount(0);
    const images = page.waitForResponse(
      (r) =>
        r.request().method() === "GET" &&
        new URL(r.url()).pathname ===
          "/api/v1/projects/" + projectId + "/images",
    );
    await page.getByRole("tab", { name: "Media", exact: true }).click();
    expect((await images).status()).toBe(200);
    expect(await page.evaluate(() => performance.timeOrigin)).toBe(renderer);
    await writeFile(
      join(app.evidenceDir, "service-continuity.json"),
      JSON.stringify(
        {
          projectId,
          shutdownToUnavailableMs: observedOffline - shutdown,
          listeningToVersionMs: observedRecovery - listening,
          totalMs: performance.now() - started,
        },
        null,
        2,
      ),
    );
  } finally {
    await app.close();
  }
});
