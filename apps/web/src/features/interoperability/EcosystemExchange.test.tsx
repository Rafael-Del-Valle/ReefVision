import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EcosystemExchange } from "./EcosystemExchange";

vi.mock("../../api/client", () => ({
  getModels: async () => [
    { id: "m", name: "Detector", provider_name: "ultralytics", task: "detect" },
  ],
  getDatasetVersions: async () => [
    { id: "v", name: "Training", version_number: 1 },
  ],
}));
vi.mock("../../runtime", () => ({
  getApiBaseUrl: () => "http://127.0.0.1/api/v1",
}));

async function submit(action: string) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <EcosystemExchange projectId="control" />
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByRole("combobox"), { target: { value: action } });
  if (action === "import") {
    fireEvent.change(screen.getByLabelText(/Exchange ZIP/), {
      target: { files: [new File(["control"], "control.zip")] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Import package" }));
  } else {
    await screen.findByText(/Training · version 1/);
    fireEvent.change(screen.getByLabelText(/Frozen dataset/), {
      target: { value: "v" },
    });
    if (action === "failures") {
      fireEvent.change(screen.getByLabelText(/Registered detector/), {
        target: { value: "m" },
      });
    }
    fireEvent.click(screen.getByRole("button", { name: "Download package" }));
  }
  return (await screen.findByRole("alert")).textContent;
}

describe("Interrupted native exchange", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("names the diagnostics step without exposing the URL or assuming a cause", async () => {
    const fetch = vi
      .fn()
      .mockRejectedValue(
        new TypeError("Failed to fetch http://internal/control"),
      );
    vi.stubGlobal("fetch", fetch);
    const message = await submit("failures");
    expect(message).toContain("Training diagnostics");
    expect(message).toContain("service logs");
    expect(message).not.toContain("internal");
    expect(fetch).toHaveBeenCalledOnce();
    expect(screen.queryByRole("status")).toBeNull();
  });
  it("never retries an unconfirmed import", async () => {
    const fetch = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"));
    vi.stubGlobal("fetch", fetch);
    expect(await submit("import")).toContain(
      "Check the project before retrying",
    );
    expect(fetch).toHaveBeenCalledOnce();
  });
  it("keeps a defined refusal intact", async () => {
    vi.stubGlobal("fetch", async () => ({
      ok: false,
      status: 422,
      json: async () => ({ detail: "Training rows required" }),
    }));
    expect(await submit("dataset")).toBe("Training rows required");
  });
  it("rejects a truncated response before any download", async () => {
    vi.stubGlobal("fetch", async () => ({
      ok: true,
      blob: async () => {
        throw new TypeError("terminated");
      },
    }));
    expect(await submit("dataset")).toContain("Dataset export");
    expect(screen.queryByRole("status")).toBeNull();
  });
});
