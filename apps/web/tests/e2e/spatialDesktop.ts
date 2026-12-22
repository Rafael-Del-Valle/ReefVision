import { expect, test as base, type Page } from "@playwright/test";
import { isAbsolute } from "node:path";
import { writeFile } from "node:fs/promises";

interface SpatialDesktop {
  page: Page;
  web: string;
  api: string;
  surface: "tauri-webview2" | "source-browser";
}

export const test = base.extend<{
  desktop: SpatialDesktop;
  spatialWeb: string;
  spatialApi: string;
}>({
  spatialWeb: [process.env.REEFVISION_GUIDED_TEST_WEB ?? "", { option: true }],
  spatialApi: [process.env.REEFVISION_GUIDED_TEST_API ?? "", { option: true }],
  desktop: async ({ playwright, spatialWeb, spatialApi }, use, info) => {
    const endpoint = process.env.REEFVISION_SPATIAL_WEBVIEW2_ENDPOINT;
    const artifactsDir = process.env.REEFVISION_SPATIAL_WEBVIEW2_ARTIFACTS_DIR;
    if (!spatialApi || (!spatialWeb && !endpoint)) {
      info.skip(
        true,
        "Requires the isolated ReefVision API and browser or packaged WebView2",
      );
      return;
    }
    if (
      endpoint &&
      !/^ws:\/\/127\.0\.0\.1:\d+\/devtools\/browser\/[a-z0-9-]+$/i.test(
        endpoint,
      )
    ) {
      throw new Error(
        "Spatial WebView2 acceptance requires a loopback CDP endpoint.",
      );
    }
    if (artifactsDir && (!endpoint || !isAbsolute(artifactsDir))) {
      throw new Error(
        "WebView2 browser artifacts require an absolute local path.",
      );
    }
    const browser = endpoint
      ? await playwright.chromium.connectOverCDP(endpoint, {
          isLocal: true,
          artifactsDir,
        })
      : await playwright.chromium.launch(info.project.use.launchOptions);
    const runStudy = async (desktop: SpatialDesktop) => {
      if (process.env.REEFVISION_MEASURE_UI_JOURNEY !== "1")
        return use(desktop);
      const { page } = desktop;
      const actions: { kind: string; label: string; ms: number }[] = [];
      const start = performance.now();
      const record = (kind: string, label: string) =>
        actions.push({
          kind,
          label,
          ms: Math.round(performance.now() - start),
        });
      await page.exposeFunction("recordReefVisionStudyAction", record);
      await page.addInitScript(() => {
        const log = (
          window as unknown as {
            recordReefVisionStudyAction(
              kind: string,
              label: string,
            ): Promise<void>;
          }
        ).recordReefVisionStudyAction;
        for (const event of ["click", "change"] as const)
          document.addEventListener(
            event,
            (e) => {
              const target = e.target;
              if (!(target instanceof Element)) return;
              const element =
                target.closest(
                  "button, a, summary, input, select, textarea, [role=tab]",
                ) ?? target;
              const kind =
                event === "change"
                  ? "field change"
                  : element.getAttribute("role") === "tab"
                    ? "tab click"
                    : "click";
              void log(
                kind,
                (
                  element.getAttribute("aria-label") ||
                  element.textContent ||
                  element.tagName
                )
                  .trim()
                  .slice(0, 100),
              );
            },
            true,
          );
      });
      page.on("pageerror", (error) => record("page error", error.message));
      page.on("download", (download) =>
        record("download", download.suggestedFilename()),
      );
      try {
        await use(desktop);
      } finally {
        await writeFile(
          info.outputPath("researcher-actions.json"),
          JSON.stringify(
            {
              surface: desktop.surface,
              elapsedMs: Math.round(performance.now() - start),
              actions,
            },
            null,
            2,
          ),
        );
      }
    };
    try {
      if (endpoint) {
        const page = browser
          .contexts()
          .flatMap((context) => context.pages())
          .find((candidate) =>
            /^https?:\/\/tauri\.localhost(?:\/|$)/.test(candidate.url()),
          );
        if (!page)
          throw new Error(
            "The packaged ReefVision WebView2 target is unavailable.",
          );
        await expect
          .poll(() => page.evaluate(() => "__TAURI_INTERNALS__" in window))
          .toBe(true);
        await use({
          page,
          web: new URL("/", page.url()).href,
          api: spatialApi,
          surface: "tauri-webview2",
        });
      } else {
        await runStudy({
          page: await browser.newPage(),
          web: spatialWeb,
          api: spatialApi,
          surface: "source-browser",
        });
      }
    } finally {
      await browser.close();
    }
  },
});
