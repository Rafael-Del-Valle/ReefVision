import { onlineManager, useMutation, useQuery } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import * as runtime from "../runtime";
import { AppProviders } from "./providers";

afterEach(() => {
  onlineManager.setOnline(true);
  vi.restoreAllMocks();
});

it.each([
  ["http://127.0.0.1:8000/api/v1", true],
  ["http://[::1]:8000/api/v1", true],
  ["https://research.example/api/v1", false],
] as const)(
  "handles an offline transition with API %s",
  async (apiBaseUrl, local) => {
    vi.spyOn(runtime, "getRuntimeContext").mockReturnValue({
      apiBaseUrl,
      desktopMode: false,
      dataDir: "",
    });
    const read = vi.fn(async () => "stored project");
    const write = vi.fn(async () => "saved annotation");
    const { result, rerender } = renderHook(
      ({ enabled }) => ({
        query: useQuery({
          queryKey: ["offline-study", apiBaseUrl],
          queryFn: read,
          enabled,
        }),
        mutation: useMutation({ mutationFn: write }),
      }),
      { wrapper: AppProviders, initialProps: { enabled: false } },
    );
    act(() => {
      window.dispatchEvent(new Event("offline"));
    });
    rerender({ enabled: true });
    act(() => result.current.mutation.mutate());
    if (!local) {
      await waitFor(() => expect(result.current.mutation.isPaused).toBe(true));
      expect(result.current.query.fetchStatus).toBe("paused");
      expect(read).not.toHaveBeenCalled();
      expect(write).not.toHaveBeenCalled();
      act(() => {
        window.dispatchEvent(new Event("online"));
      });
    }
    await waitFor(() =>
      expect(result.current.query.data).toBe("stored project"),
    );
    await waitFor(() =>
      expect(result.current.mutation.data).toBe("saved annotation"),
    );
    expect(write).toHaveBeenCalledOnce();
  },
);
