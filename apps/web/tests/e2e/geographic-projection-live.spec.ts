import { expect } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { test } from "./spatialDesktop";
import { openProjectTool } from "./workspaceNavigation";

test("projects a reviewed track from synthetic DJI telemetry and reopens its GIS export", async ({
  desktop: { page, api, web },
}, info) => {
  test.setTimeout(90_000);
  const name = "Synthetic camera projection " + randomUUID();
  const created = await page.request.post(api + "/projects", {
    data: { name, template: "blank" },
  });
  expect(created.status()).toBe(201);
  const project = await created.json();
  const label = await page.request.post(
    api + "/projects/" + project.id + "/classes",
    {
      data: {
        name: "Generated target",
        class_index: 0,
        display_color: "#39aa59",
      },
    },
  );
  expect(label.status()).toBe(201);
  const { id: classId } = await label.json();
  const open = async () => {
    await page.goto(web);
    const dismiss = page.getByRole("button", {
      name: "Don't show on startup",
      exact: true,
    });
    await page.addLocatorHandler(dismiss, () => dismiss.click());
    await page
      .getByRole("button", { name: "Open " + name, exact: true })
      .click();
    await openProjectTool(page, "Analysis", "Video & tracking");
  };
  await open();
  const workspace = page.getByTestId("video-tracking-workspace");
  const clip = await readFile(
    new URL("./fixtures/synthetic-manual-track-h264.mp4", import.meta.url),
  );
  const stamp = (ms: number) =>
    new Date(ms).toISOString().slice(11, 23).replace(".", ",");
  const telemetry = Array.from({ length: 12 }, (_, n) =>
    [
      String(n + 1),
      stamp(n * 100) + " --> " + stamp(n * 100 + 99),
      "[latitude: 25] [longitude: -80] [rel_alt: 12.5 abs_alt: 42.5] [gb_yaw: 0] [gb_pitch: -90] [gb_roll: 0] [dzoom_ratio: 1]",
    ].join("\n"),
  ).join("\n\n");
  await workspace.getByLabel("Video file", { exact: true }).setInputFiles({
    name: "generated-camera.mp4",
    mimeType: "video/mp4",
    buffer: clip,
  });
  await workspace
    .getByLabel("DJI SRT telemetry (optional)", { exact: true })
    .setInputFiles({
      name: "generated-camera.srt",
      mimeType: "text/plain",
      buffer: Buffer.from(telemetry),
    });
  const importing = page.waitForResponse(
    (r) =>
      r.request().method() === "POST" && r.url().endsWith("/imports/videos"),
  );
  await workspace
    .getByRole("button", { name: "Import video", exact: true })
    .click();
  const imported = await importing;
  expect(imported.status(), await imported.text()).toBe(201);
  const video = await imported.json();
  expect(video.telemetry.sample_count).toBe(12);
  const seeded = await page.request.post(
    api + "/videos/" + video.id + "/tracks",
    {
      data: {
        label_class_id: classId,
        geometry_kind: "bbox",
        status: "verified",
        interpolation: "hold",
        keyframes: [{ frame: 4, bbox: [44, 28, 8, 8] }],
      },
    },
  );
  expect(seeded.status(), await seeded.text()).toBe(201);
  const setup = page.getByTestId("georeferencing-setup-panel");
  await expect(
    setup.getByRole("button", { name: "Start georeferencing" }),
  ).toBeDisabled();
  const calibration = {
    width_px: 96,
    height_px: 64,
    fx_px: 96,
    fy_px: 96,
    cx_px: 48,
    cy_px: 32,
    digital_zoom_ratio: 1,
    evidence: "Generated nadir projection control",
  };
  await setup.getByLabel("Camera calibration JSON").setInputFiles({
    name: "synthetic-camera.json",
    mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify(calibration)),
  });
  await setup.getByRole("button", { name: "Save calibration" }).click();
  await setup
    .getByLabel("Datum evidence")
    .fill("Generated zero metre datum for projection control");
  await setup.getByRole("button", { name: "Save surface reference" }).click();
  await setup.getByRole("button", { name: "Start georeferencing" }).click();
  await expect(setup.getByRole("status")).toContainText(
    /Georeferenced [1-9]\d* of [1-9]\d* observations/,
  );
  const exportPoints = async (out: string) => {
    const link = page.getByRole("link", {
      name: "Download whole-video GeoJSON",
    });
    const transfer = page.waitForEvent("download");
    await link.click();
    await (await transfer).saveAs(info.outputPath(out));
    return JSON.parse(await readFile(info.outputPath(out), "utf8"));
  };
  const first = await exportPoints("generated.geojson");
  expect(first.type).toBe("FeatureCollection");
  expect(first.features.length).toBeGreaterThan(0);
  for (const feature of first.features) {
    expect(feature.geometry.type).toBe("Point");
    expect(feature.geometry.coordinates[0]).toBeCloseTo(-80, 4);
    expect(feature.geometry.coordinates[1]).toBeCloseTo(25, 4);
  }
  await open();
  await expect(
    workspace.getByRole("combobox", { name: "Video", exact: true }),
  ).toHaveValue(video.id);
  expect((await exportPoints("reopened.geojson")).features).toEqual(
    first.features,
  );
});
