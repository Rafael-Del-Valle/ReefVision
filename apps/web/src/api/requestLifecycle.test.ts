import { afterEach, expect, it, vi } from "vitest";

import { request } from "./client";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it.each([200, 503])(
  "applies the request deadline to a stalled HTTP %i body",
  async (status) => {
    vi.useFakeTimers();
    let signal: AbortSignal | null | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_input: RequestInfo, init: RequestInit) => {
        signal = init.signal;
        const stream = new ReadableStream({
          start(controller) {
            signal?.addEventListener("abort", () =>
              controller.error(signal?.reason),
            );
          },
        });
        return new Response(stream, { status });
      }),
    );
    const completion = request("/project-summaries", {}, 1_000).then(
      () => null,
      (error: Error) => error.message,
    );
    await vi.advanceTimersByTimeAsync(1_001);
    expect(signal?.aborted).toBe(true);
    expect(await completion).toMatch(/did not respond within 1 seconds?/);
  },
);

it("does not send a write that its caller already cancelled", async () => {
  const fetchMock = vi
    .fn()
    .mockResolvedValue(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetchMock);
  const cancelled = new AbortController();
  cancelled.abort();
  await expect(
    request("/projects", { method: "POST", signal: cancelled.signal }),
  ).rejects.toHaveProperty("name", "AbortError");
  expect(fetchMock).not.toHaveBeenCalled();
});
