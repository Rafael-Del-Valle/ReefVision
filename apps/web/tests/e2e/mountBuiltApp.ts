import type { Page } from "@playwright/test";
import { readFile, readdir } from "node:fs/promises";
import path from "node:path";

/** Open the production entry and its exact generated assets using the fixture API origin. */
export async function mountBuiltApp(page: Page) {
  const origin = "http://127.0.0.1:8000";
  const dist = path.resolve("dist");
  const assets = path.join(dist, "assets");
  const names = new Set(await readdir(assets));
  const metadata = JSON.parse(
    await readFile(path.resolve("package.json"), "utf8"),
  ) as { version: string };
  await page.addInitScript((version) => {
    window.localStorage.setItem(
      "reefvision.onboarding.dismissed." + version,
      "true",
    );
  }, metadata.version);
  await page.route(origin + "/assets/*", async (route) => {
    const filename = new URL(route.request().url()).pathname.slice(
      "/assets/".length,
    );
    if (!names.has(filename)) {
      await route.fulfill({ status: 404 });
      return;
    }
    await route.fulfill({ path: path.join(assets, filename) });
  });
  await page.route(origin + "/", (route) =>
    route.fulfill({ path: path.join(dist, "index.html") }),
  );
  await page.goto(origin + "/");
}
