import type { Page } from "@playwright/test";

type BrowserTiming = {
  name: string;
  input: number;
  card: number;
  decoded: number;
  nextFrame: number;
  alreadyLoaded: boolean;
  thumbnailUrl: string;
  resources: {
    url: string;
    start: number;
    end: number;
    duration: number;
    type: string;
  }[];
};
declare global {
  interface Window {
    galleryTiming?: Promise<BrowserTiming>;
  }
}
/** Observe the browser input, the matching rendered image, actual decode and next frame.
 * The observer does not intercept requests or replace application data. */
export async function timeGalleryLookup(page: Page, name: string) {
  await page.evaluate((expected) => {
    const search = document.querySelector<HTMLInputElement>(
      'input[placeholder="Search filenames"]',
    );
    if (!search) throw new Error("Gallery filename control is missing");
    window.galleryTiming = new Promise((resolve, reject) => {
      const timer = window.setTimeout(() => {
        observer.disconnect();
        reject(new Error("No decoded matching thumbnail for " + expected));
      }, 12000);
      let input: number | undefined;
      const observer = new MutationObserver(observe);
      function observe() {
        if (input === undefined) return;
        const cards = document.querySelectorAll("article.image-card");
        if (
          cards.length !== 1 ||
          cards[0].querySelector("h4")?.textContent !== expected
        )
          return;
        const img = cards[0].querySelector<HTMLImageElement>("img");
        if (!img) return;
        observer.disconnect();
        const card = performance.now(),
          alreadyLoaded = img.complete && img.naturalWidth > 0;
        img.scrollIntoView({ block: "nearest", inline: "nearest" });
        const finish = async () => {
          try {
            await img.decode();
            const decoded = performance.now();
            if (!img.isConnected || img.naturalWidth === 0)
              throw new Error("Decoded image was replaced");
            requestAnimationFrame(() => {
              clearTimeout(timer);
              const resources = performance
                .getEntriesByType("resource")
                .filter((entry) => entry.startTime >= input! - 1)
                .map((entry) => {
                  const r = entry as PerformanceResourceTiming;
                  return {
                    url: r.name,
                    start: r.startTime,
                    end: r.responseEnd,
                    duration: r.duration,
                    type: r.initiatorType,
                  };
                });
              resolve({
                name: expected,
                input: input!,
                card,
                decoded,
                nextFrame: performance.now(),
                alreadyLoaded,
                thumbnailUrl: img.currentSrc || img.src,
                resources,
              });
            });
          } catch (error) {
            clearTimeout(timer);
            reject(error);
          }
        };
        void finish();
      }
      search.addEventListener(
        "input",
        () => {
          input = performance.now();
          observer.observe(document.body, {
            childList: true,
            subtree: true,
            attributes: true,
            attributeFilter: ["src"],
          });
          observe();
        },
        { capture: true, once: true },
      );
    });
  }, name);
  const search = page.getByPlaceholder("Search filenames");
  await search.fill(name);
  return page.evaluate(() => window.galleryTiming!);
}

type GalleryEntryTiming = {
  click: number;
  card: number;
  decoded: number;
  nextFrame: number;
  url: string;
  completeAtCard: boolean;
  visibleGrid: number;
  decodedStrip: number;
};
declare global {
  interface Window {
    galleryEntryTiming?: Promise<GalleryEntryTiming>;
  }
}
export async function timeGalleryEntry(page: Page) {
  const media = page.getByRole("tab", { name: "Media", exact: true });
  await media.evaluate((tab) => {
    window.galleryEntryTiming = new Promise((resolve, reject) => {
      const observer = new MutationObserver(observe);
      let click: number | undefined;
      const timeout = setTimeout(() => {
        observer.disconnect();
        reject(new Error("Focused gallery thumbnail did not decode"));
      }, 12000);
      function observe() {
        if (click === undefined) return;
        const cards = document.querySelectorAll("article.image-card");
        const strip = document.querySelector<HTMLImageElement>(
          ".rv-media-filmstrip [aria-current=true] img",
        );
        if (!cards.length || !strip) return;
        observer.disconnect();
        const card = performance.now(),
          completeAtCard = strip.complete && strip.naturalWidth > 0;
        strip.decode().then(() => {
          const completion = performance.now();
          requestAnimationFrame(() => {
            clearTimeout(timeout);
            const visibleGrid = Array.from(cards).filter((c) => {
              const r = c.getBoundingClientRect();
              return r.bottom > 0 && r.top < innerHeight;
            }).length;
            resolve({
              click: click!,
              card,
              decoded: completion,
              nextFrame: performance.now(),
              url: strip.currentSrc,
              completeAtCard,
              visibleGrid,
              decodedStrip: [
                ...document.querySelectorAll<HTMLImageElement>(
                  ".rv-media-filmstrip img",
                ),
              ].filter((i) => i.complete && i.naturalWidth > 0).length,
            });
          });
        }, reject);
      }
      tab.addEventListener(
        "click",
        () => {
          click = performance.now();
          observer.observe(document.body, { childList: true, subtree: true });
          observe();
        },
        { once: true, capture: true },
      );
    });
  });
  await media.click();
  return page.evaluate(() => window.galleryEntryTiming!);
}
