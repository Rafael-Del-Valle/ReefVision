import { expect } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { test } from "./spatialDesktop";

test("recovers a real project from a temporary library read failure", async ({
  desktop: { page, api, web },
}) => {
  const name = "Generated recovery study " + randomUUID();
  const project = await page.request.post(api + "/projects", {
    data: { name, template: "blank" },
  });
  expect(project.status()).toBe(201);
  const { version } = await (await page.request.get(api + "/health")).json();
  await page.addInitScript(
    (v) => localStorage.setItem("reefvision.onboarding.dismissed." + v, "true"),
    version,
  );
  let release!: () => void;
  const loading = new Promise<void>((resolve) => {
    release = resolve;
  });
  let available = false;
  await page.route("**/api/v1/project-summaries", async (route) => {
    if (available) return route.continue();
    await loading;
    await route.fulfill({
      status: 503,
      json: { detail: "Temporary engineering fixture outage" },
    });
  });
  try {
    await page.goto(web);
    await expect(
      page.getByText("Loading projects…", { exact: true }),
    ).toBeVisible();
    await expect(
      page.getByText("No projects yet", { exact: true }),
    ).toHaveCount(0);
  } finally {
    release();
  }
  const error = page
    .getByRole("alert")
    .filter({ hasText: "Could not load the project library" });
  await expect(error).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("No projects yet", { exact: true })).toHaveCount(
    0,
  );
  available = true;
  await error.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Open " + name, exact: true }),
  ).toBeVisible();
  await expect(error).toHaveCount(0);
});

test("creates and reads a local project after the browser reports an offline network", async ({
  desktop: { page, api, web },
}) => {
  const health = await page.request.get(api + "/health");
  expect(health.ok()).toBe(true);
  const { version } = await health.json();
  await page.addInitScript(
    (v) => localStorage.setItem("reefvision.onboarding.dismissed." + v, "true"),
    version,
  );
  await page.goto(web);
  const create = page.getByRole("button", { name: "New project", exact: true });
  await expect(create).toBeVisible();
  await page.evaluate(() => window.dispatchEvent(new Event("offline")));
  const name = "Offline loopback study " + randomUUID();
  await create.click();
  const dialog = page.getByRole("dialog", { name: "Create project" });
  await dialog.getByLabel("Project name").fill(name);
  const creation = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url() === api + "/projects",
    { timeout: 10_000 },
  );
  await dialog
    .getByRole("button", { name: "Create project", exact: true })
    .click();
  const saved = await creation;
  expect(saved.status(), await saved.text()).toBe(201);
  const project = await saved.json();
  const current = page.getByRole("combobox", {
    name: "Current project",
    exact: true,
  });
  await expect(current).toHaveValue(project.id);
  await current.selectOption("");
  const open = page.getByRole("button", { name: "Open " + name, exact: true });
  await expect(open).toBeVisible();
  await open.click();
  await expect(current).toHaveValue(project.id);
  await expect(
    page.getByRole("tablist", { name: "Workspaces", exact: true }),
  ).toBeVisible();
  const images = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      new URL(response.url()).pathname ===
        "/api/v1/projects/" + project.id + "/images",
    { timeout: 10_000 },
  );
  await page.getByRole("tab", { name: "Media", exact: true }).click();
  const read = await images;
  expect(read.status()).toBe(200);
  expect((await read.json()).total).toBe(0);
});
