import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type PropsWithChildren } from "react";

import { getRuntimeContext } from "../runtime";
import { DesktopResumeRecovery } from "./DesktopResumeRecovery";

export function AppProviders({ children }: PropsWithChildren) {
  const [queryClient] = useState(() => {
    const { hostname } = new URL(
      getRuntimeContext().apiBaseUrl,
      window.location.href,
    );
    // A disconnected network adapter can still reach the local ReefVision service.
    const networkMode = ["127.0.0.1", "[::1]", "localhost"].includes(hostname)
      ? "always"
      : "online";
    return new QueryClient({
      defaultOptions: {
        queries: {
          networkMode,
          retry: 1,
          staleTime: 30_000,
          refetchOnWindowFocus: false,
        },
        mutations: { networkMode },
      },
    });
  });
  return (
    <QueryClientProvider client={queryClient}>
      <DesktopResumeRecovery />
      {children}
    </QueryClientProvider>
  );
}
