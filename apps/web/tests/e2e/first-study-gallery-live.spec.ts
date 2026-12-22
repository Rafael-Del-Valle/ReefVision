import { test, expect, type Browser, type Page } from "@playwright/test";
import { mkdir, mkdtemp, writeFile } from "node:fs/promises";
import path from "node:path";
import {
  startFirstStudyServer,
  startGalleryBenchmarkServer,
} from "./firstStudyServer";
import { timeGalleryLookup, timeGalleryEntry } from "./galleryThumbnailTimings";

const galleryOrdinals = [511, 1023, 1535, 2047, 27, 731, 981, 1501, 1947, 37];
const galleryJpegs = galleryOrdinals.map(
  (n) => "frame-" + String(n).padStart(5, "0") + ".jpg",
);

test("decoded thumbnails in a running native QA WebView2 gallery", async ({
  playwright,
}) => {
  const endpoint = process.env.REEFVISION_GALLERY_NATIVE_CDP;
  const output = process.env.REEFVISION_FIRST_STUDY_OUTPUT;
  test.skip(
    !endpoint || !output,
    "Requires a fresh native QA WebView2 with a copied benchmark project",
  );
  test.setTimeout(90_000);
  const url = new URL(endpoint!);
  if (!["127.0.0.1", "localhost", "[::1]"].includes(url.hostname))
    throw new Error(
      "Expected the local disposable WebView2 debugging endpoint",
    );
  const browser = await playwright.chromium.connectOverCDP(endpoint!);
  const candidates = browser.contexts().flatMap((context) => context.pages());
  for (const p of candidates) {
    const project = p.getByLabel("Current project", { exact: true });
    if (
      !(await project.count()) ||
      (await project.inputValue()) !== "16d5f6d6-c3a0-4090-a14e-9676be42ee8d"
    )
      continue;
    await mkdir(output!, { recursive: true });
    const evidenceDir = await mkdtemp(path.join(output!, "native-gallery-"));
    await p.getByRole("tab", { name: "Overview", exact: true }).click();
    const entry = await timeGalleryEntry(p);
    await prepareFilenameLookup(p);
    const rows = await measureRound(p, galleryJpegs, 1);
    await p.screenshot({
      path: path.join(evidenceDir, "thumbnail-phase-1.png"),
    });
    await writeFile(
      path.join(evidenceDir, "entry-phases.json"),
      JSON.stringify([{ round: 1, entry }], null, 2),
    );
    await writeFile(
      path.join(evidenceDir, "phases.json"),
      JSON.stringify(rows, null, 2),
    );
    return;
  }
  throw new Error(
    "Open the copied 2,048-image QA benchmark project in the native application",
  );
});

test("decoded thumbnails in the closed 2048-image gallery benchmark", async ({
  browser,
}) => {
  const source = process.env.REEFVISION_GALLERY_CLOSED_QA_PROFILE;
  test.skip(!source, "Requires a closed, marked 2048-image QA fixture");
  test.setTimeout(300_000);
  const app = await startGalleryBenchmarkServer(source!);
  try {
    await measureThumbnailBlocks(
      browser,
      app,
      "Seeded gallery load benchmark",
      galleryJpegs,
    );
  } finally {
    await app.close();
  }
});

test("decoded gallery thumbnails at 100, 1000 and 10000 indexed images", async ({
  browser,
}) => {
  const source = process.env.REEFVISION_GALLERY_SCALE_QA_PROFILE;
  test.skip(
    !source,
    "Generate a closed QA profile with scripts/seed_gallery_scale.py",
  );
  test.setTimeout(600_000);
  const app = await startGalleryBenchmarkServer(source!);
  try {
    for (const size of [100, 1000, 10000]) {
      const evidenceDir = path.join(app.evidenceDir, String(size));
      await mkdir(evidenceDir);
      // Span the filename range while keeping the same relative positions at each size.
      const filenames = Array.from(
        { length: 10 },
        (_, i) =>
          "frame-" +
          String(Math.floor(((i + 0.5) * size) / 10)).padStart(5, "0") +
          ".jpg",
      );
      await measureThumbnailBlocks(
        browser,
        { ...app, evidenceDir },
        "Gallery scale " + size,
        filenames,
        { expectedSize: size },
      );
    }
  } finally {
    await app.close();
  }
});

test("filename lookup in a 2048-image gallery created through the interface", async ({
  page,
  browser,
}) => {
  test.skip(
    process.env.REEFVISION_FIRST_STUDY_GALLERY !== "1",
    "Dedicated local gallery timing run",
  );
  test.setTimeout(900000);
  const app = await startFirstStudyServer("gallery");
  try {
    const raw = path.join(app.evidenceDir, "raw");
    await mkdir(raw);
    const width = 24;
    const paths: string[] = [];
    for (let i = 0; i < 2048; i++) {
      const file = Buffer.alloc(54 + width * width * 3);
      file.write("BM");
      file.writeUInt32LE(file.length, 2);
      file.writeUInt32LE(54, 10);
      file.writeUInt32LE(40, 14);
      file.writeInt32LE(width, 18);
      file.writeInt32LE(width, 22);
      file.writeUInt16LE(1, 26);
      file.writeUInt16LE(24, 28);
      for (let p = 54; p < file.length; p += 3) {
        file[p] = i % 256;
        file[p + 1] = i >> 8;
        file[p + 2] = (p + i) % 255;
      }
      const target = path.join(
        raw,
        "frame-" + String(i).padStart(5, "0") + ".bmp",
      );
      await writeFile(target, file);
      paths.push(target);
    }
    await page.goto(app.url);
    const intro = page.getByRole("button", {
      name: "Don't show on startup",
      exact: true,
    });
    await page.addLocatorHandler(intro, async () => {
      await intro.click();
    });
    await page
      .getByRole("button", { name: "New project", exact: true })
      .click();
    const create = page.getByRole("dialog", { name: "Create project" });
    await create.getByLabel("Project name").fill("Gallery timing");
    const guided = create.getByLabel("Use guided study");
    if (await guided.count()) await guided.uncheck();
    await create
      .getByRole("button", { name: "Create project", exact: true })
      .click();
    await page.getByRole("tab", { name: "Media", exact: true }).click();
    const samples =
      process.env.REEFVISION_GALLERY_PHASE_TIMINGS === "1"
        ? galleryOrdinals
        : [7, 511, 1023, 1535, 2047, 27, 731, 981, 1501, 1947];
    // Put the timed filenames in the first ordinary import batch. A missing
    // thumbnail would measure the offline job queue instead of gallery lookup.
    const orderedPaths = [
      ...samples.map((i) => paths[i]),
      ...paths.filter((_, i) => !samples.includes(i)),
    ];
    await page
      .getByLabel("Import files", { exact: true })
      .setInputFiles(orderedPaths, { timeout: 120000 });
    await expect(
      page.getByText(/2048 successful|2048 imported|Imported 2048/i).first(),
    ).toBeVisible({ timeout: 600000 });
    if (process.env.REEFVISION_GALLERY_PHASE_TIMINGS === "1") {
      await measureThumbnailBlocks(
        browser,
        app,
        "Gallery timing",
        galleryOrdinals.map((n) => path.basename(paths[n])),
        { freshlyImported: true, expectedSize: paths.length },
      );
      return;
    }
    const cards = page.locator("article.image-card");
    const timings: { name: string; pass: number; ms: number }[] = [];
    const search = page.getByPlaceholder("Search filenames");
    await page
      .getByRole("combobox", { name: "Sort", exact: true })
      .selectOption("filename");
    for (const [index, ordinal] of [...samples, ...samples].entries()) {
      const name = path.basename(paths[ordinal]);
      const start = performance.now();
      await search.fill(name);
      await page.waitForFunction((filename) => {
        const visible = document.querySelectorAll("article.image-card h4");
        return visible.length === 1 && visible[0].textContent === filename;
      }, name);
      await expect(cards).toHaveCount(1);
      await expect(cards.first().locator("h4")).toHaveText(name);
      const img = page.getByRole("img", {
        name: "Thumbnail of " + name,
        exact: true,
      });
      await img.scrollIntoViewIfNeeded();
      await expect
        .poll(() =>
          img.evaluate(
            (x) =>
              (x as HTMLImageElement).complete &&
              (x as HTMLImageElement).naturalWidth > 0,
          ),
        )
        .toBe(true);
      timings.push({
        name,
        pass: Math.floor(index / samples.length) + 1,
        ms: performance.now() - start,
      });
    }
    await page.screenshot({
      path: path.join(app.evidenceDir, "filename-lookup.png"),
    });
    await writeFile(
      path.join(app.evidenceDir, "lookup.json"),
      JSON.stringify(timings, null, 2),
    );
  } finally {
    await app.close();
  }
});

async function measureThumbnailBlocks(
  browser: Browser,
  app: { url: string; evidenceDir: string },
  projectName: string,
  filenames: string[],
  options: { expectedSize?: number; freshlyImported?: boolean } = {},
) {
  const result = [];
  const entries = [];
  const init = async (p: Page) => {
    await p.goto(app.url);
    const dismiss = p.getByRole("button", {
      name: "Don't show on startup",
      exact: true,
    });
    await p.addLocatorHandler(dismiss, () => dismiss.click());
    await p
      .getByRole("button", { name: "Open " + projectName, exact: true })
      .click();
    let entry;
    if (options.freshlyImported) {
      // A fresh import can still be generating thumbnails for the newest page.
      // Record that state; its queue latency is separate from filename lookup.
      const started = performance.now();
      await p.getByRole("tab", { name: "Media", exact: true }).click();
      const cards = p.locator("article.image-card");
      await expect(cards).toHaveCount(24);
      entry = {
        clickCommandToCardsMs: performance.now() - started,
        initialPendingCards: await cards
          .getByLabel("Thumbnail pending")
          .count(),
      };
    } else entry = await timeGalleryEntry(p);
    await prepareFilenameLookup(p);
    if (options.expectedSize)
      await expect(
        p.getByText(options.expectedSize.toLocaleString("en-US") + " images", {
          exact: true,
        }),
      ).toBeVisible();
    return entry;
  };
  // Each block starts with a fresh browser HTTP cache. The application, SQLite
  // profile and disk cache remain warm. Within a block the same ten keys are revisited.

  for (let round = 1; round <= 3; round++) {
    const context = await browser.newContext({
      viewport: { width: 1440, height: 960 },
    });
    try {
      const p = await context.newPage();
      entries.push({ round, entry: await init(p) });
      result.push(...(await measureRound(p, filenames, round)));
      await p.screenshot({
        path: path.join(app.evidenceDir, "thumbnail-phase-" + round + ".png"),
      });
    } finally {
      await context.close();
    }
  }
  await writeFile(
    path.join(app.evidenceDir, "entry-phases.json"),
    JSON.stringify(entries, null, 2),
  );
  await writeFile(
    path.join(app.evidenceDir, "phases.json"),
    JSON.stringify(result, null, 2),
  );
}

async function prepareFilenameLookup(p: Page) {
  await p
    .getByRole("combobox", { name: "Sort", exact: true })
    .selectOption("filename");
  await expect(p.locator("article.image-card")).toHaveCount(24);
}

async function measureRound(p: Page, filenames: string[], round: number) {
  const result = [];
  const cdp = await p.context().newCDPSession(p);
  await cdp.send("Network.enable");
  const network: {
    url: string;
    cached: boolean;
    netMs: number | null;
    serverMs: number | null;
  }[] = [];
  cdp.on("Network.responseReceived", (event) => {
    const response = event.response,
      t = response.timing;
    if (response.url.includes("/api/v1/"))
      network.push({
        url: response.url,
        cached: !!(response.fromDiskCache || response.fromPrefetchCache),
        netMs: t ? t.receiveHeadersEnd : null,
        serverMs: t ? t.receiveHeadersStart - t.sendEnd : null,
      });
  });
  for (let pass = 1; pass <= 2; pass++) {
    for (const name of filenames) {
      const start = network.length;
      const timing = await timeGalleryLookup(p, name);
      result.push({ round, pass, timing, network: network.slice(start) });
    }
  }
  await cdp.detach();
  return result;
}
