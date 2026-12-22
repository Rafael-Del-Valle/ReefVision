import { invoke } from "@tauri-apps/api/core";

export interface DesktopContext {
  apiBaseUrl: string;
  dataDir: string;
  desktopMode: boolean;
}

declare global {
  interface Window {
    __TAURI_INTERNALS__?: object;
  }
}

const defaultApiBaseUrl =
  import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1";

const runtimeState: DesktopContext & { initialized: boolean } = {
  apiBaseUrl: defaultApiBaseUrl,
  dataDir: "",
  desktopMode: false,
  initialized: false,
};

let initialization: Promise<void> | null = null;

function isTauriEnvironment(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

function desktopStartupError(apiBaseUrl: string): Error {
  return new Error(
    `ReefVision could not reach its local desktop API at ${apiBaseUrl} during startup. ` +
      `The sidecar may still be starting, may have stopped, or may be blocked by another process.`,
  );
}

async function waitForApiHealth(apiBaseUrl: string, timeoutMs = 15_000) {
  const deadline = Date.now() + timeoutMs;
  let lastError: Error | null = null;

  while (Date.now() < deadline) {
    const controller = new AbortController();
    const timeout = window.setTimeout(
      () => controller.abort(),
      Math.min(2_000, deadline - Date.now()),
    );
    try {
      const response = await fetch(`${apiBaseUrl}/health`, {
        cache: "no-store",
        signal: controller.signal,
      });
      if (response.ok) {
        return;
      }
      lastError = new Error(
        `ReefVision desktop API health check returned HTTP ${response.status} during startup.`,
      );
    } catch {
      lastError = desktopStartupError(apiBaseUrl);
    } finally {
      window.clearTimeout(timeout);
    }
    const remaining = deadline - Date.now();
    if (remaining > 0)
      await new Promise((resolve) =>
        window.setTimeout(resolve, Math.min(250, remaining)),
      );
  }

  throw lastError ?? desktopStartupError(apiBaseUrl);
}

export async function initializeRuntime(): Promise<void> {
  if (runtimeState.initialized) {
    return;
  }
  if (initialization) {
    return initialization;
  }

  initialization = (async () => {
    if (isTauriEnvironment()) {
      const context = await invoke<DesktopContext>("desktop_context");
      await waitForApiHealth(context.apiBaseUrl);
      runtimeState.apiBaseUrl = context.apiBaseUrl;
      runtimeState.dataDir = context.dataDir;
      runtimeState.desktopMode = context.desktopMode;
    }
    runtimeState.initialized = true;
  })();

  try {
    await initialization;
  } catch (error) {
    initialization = null;
    throw error;
  }
}

export async function openDesktopTrainingConsole(runId: string): Promise<void> {
  if (!getRuntimeContext().desktopMode) {
    throw new Error(
      "The external training console requires the Windows desktop app.",
    );
  }
  await invoke<void>("open_training_console", { runId });
}

export function getApiBaseUrl(): string {
  return runtimeState.apiBaseUrl;
}

export function getRuntimeContext(): DesktopContext {
  return {
    apiBaseUrl: runtimeState.apiBaseUrl,
    dataDir: runtimeState.dataDir,
    desktopMode: runtimeState.desktopMode,
  };
}

export function resetRuntimeForTests(): void {
  runtimeState.apiBaseUrl = defaultApiBaseUrl;
  runtimeState.dataDir = "";
  runtimeState.desktopMode = false;
  runtimeState.initialized = false;
  initialization = null;
}
