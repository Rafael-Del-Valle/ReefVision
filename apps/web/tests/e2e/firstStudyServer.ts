import { spawn, spawnSync, type ChildProcess } from "node:child_process";
import { createHash } from "node:crypto";
import { closeSync, openSync } from "node:fs";
import {
  access,
  cp,
  mkdir,
  mkdtemp,
  readFile,
  realpath,
  writeFile,
} from "node:fs/promises";
import { createConnection, createServer } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const pause = (ms: number) =>
  new Promise<void>((resolve) => setTimeout(resolve, ms));
async function freePort() {
  const socket = createServer();
  await new Promise<void>((resolve, reject) => {
    socket.once("error", reject);
    socket.listen(0, "127.0.0.1", resolve);
  });
  const address = socket.address();
  if (!address || typeof address === "string")
    throw new Error("Could not reserve a loopback port");
  await new Promise<void>((resolve) => socket.close(() => resolve()));
  return address.port;
}
async function listen(
  port: number,
  proc: ChildProcess,
  error: () => Error | undefined,
) {
  const end = Date.now() + 120_000;
  while (Date.now() < end) {
    if (error()) throw error();
    if (proc.exitCode !== null || proc.signalCode !== null)
      throw new Error(
        "Study server exited during startup. Inspect its output logs.",
      );
    const reachable = await new Promise<boolean>((resolve) => {
      const connection = createConnection(port, "127.0.0.1");
      connection.setTimeout(300);
      connection.once("connect", () => {
        connection.destroy();
        resolve(true);
      });
      connection.once("timeout", () => {
        connection.destroy();
        resolve(false);
      });
      connection.once("error", () => resolve(false));
    });
    if (reachable) return;
    await pause(120);
  }
  throw new Error("Timed out waiting for the study server's loopback listener");
}
function launch(
  command: string,
  args: string[],
  cwd: string,
  env: NodeJS.ProcessEnv,
  log: string,
) {
  const fd = openSync(log, "a");
  try {
    const proc = spawn(command, args, {
      cwd,
      env,
      stdio: ["pipe", fd, fd],
      windowsHide: true,
    });
    let failure: Error | undefined;
    proc.once("error", (e) => {
      failure = e;
    });
    return { proc, error: () => failure };
  } finally {
    closeSync(fd);
  }
}
async function stop(proc: ChildProcess | undefined, desktop: boolean) {
  if (!proc || proc.exitCode !== null || proc.signalCode !== null) return;
  const closed = new Promise<void>((resolve) => {
    proc.once("close", () => resolve());
  });
  if (desktop) {
    proc.stdin?.on("error", () => {});
    proc.stdin?.end("shutdown\n");
  } else proc.kill();
  const end = Date.now() + 60_000;
  while (proc.exitCode === null && proc.signalCode === null && Date.now() < end)
    await pause(100);
  if (proc.exitCode === null && proc.signalCode === null) {
    proc.kill();
    await closed;
    throw new Error("The study server did not stop within 60 seconds");
  }
  await closed;
}

/** Starts empty managed storage and the unchanged product's real frontend/desktop processes. */
export function startFirstStudyServer(
  study: string,
  options: { outputRoot?: string; checkout?: string } = {},
) {
  return startStudyProcesses(study, options);
}

/** Run the same product against a disposable copy of an explicitly marked, closed QA fixture. */
export function startGalleryBenchmarkServer(closedProfile: string) {
  return startStudyProcesses("gallery", {}, closedProfile);
}

async function startStudyProcesses(
  study: string,
  options: { outputRoot?: string; checkout?: string },
  closedProfile?: string,
) {
  if (!/^[a-zA-Z0-9_-]+$/.test(study))
    throw new Error("Study name must be a path-safe label");
  const testWebRoot = fileURLToPath(new URL("../../", import.meta.url));
  const checkout = await realpath(
    options.checkout ??
      process.env.REEFVISION_FIRST_STUDY_CHECKOUT ??
      path.join(testWebRoot, "../.."),
  );
  const output = path.resolve(
    options.outputRoot ?? process.env.REEFVISION_FIRST_STUDY_OUTPUT ?? tmpdir(),
  );
  await mkdir(output, { recursive: true });
  const evidenceDir = await mkdtemp(path.join(output, study + "-"));
  const profileDir = path.join(evidenceDir, "profile");
  let fixtureDatabaseSha256: string | undefined;
  if (closedProfile) {
    await access(path.join(closedProfile, ".reefvision-disposable-qa"));
    const wal = path.join(closedProfile, "reefvision.db-wal");
    if (
      await access(wal).then(
        () => true,
        () => false,
      )
    )
      throw new Error("Close the QA fixture before copying it.");
    const sourceDatabase = await readFile(
      path.join(closedProfile, "reefvision.db"),
    );
    fixtureDatabaseSha256 = createHash("sha256")
      .update(sourceDatabase)
      .digest("hex");
    await cp(closedProfile, profileDir, {
      recursive: true,
      errorOnExist: true,
      force: false,
    });
    const copiedDatabase = await readFile(
      path.join(profileDir, "reefvision.db"),
    );
    if (!copiedDatabase.equals(sourceDatabase))
      throw new Error("The fixture database changed during the copy.");
  } else {
    await mkdir(profileDir);
  }
  const apiPort = await freePort();
  let webPort = await freePort();
  while (apiPort === webPort) webPort = await freePort();
  const mediaRoot = path.join(checkout, "apps", "web");
  const vite = path.join(mediaRoot, "node_modules", "vite", "bin", "vite.js");
  await access(vite);
  const exe = process.env.REEFVISION_FIRST_STUDY_BACKEND;
  const python =
    process.env.REEFVISION_FIRST_STUDY_PYTHON ??
    (process.platform === "win32" ? "python" : "python3");
  const env: NodeJS.ProcessEnv = { ...process.env };
  for (const key of Object.keys(env))
    if (/^(REEFVISION_|VITE_|PYTHONPATH$|YOLO_CONFIG_DIR$)/.test(key))
      delete env[key];
  Object.assign(env, {
    REEFVISION_CONFIG_DIR: path.join(evidenceDir, "config"),
    YOLO_CONFIG_DIR: path.join(evidenceDir, "provider"),
    HF_HUB_OFFLINE: "1",
    YOLO_OFFLINE: "true",
    YOLO_AUTOINSTALL: "false",
    PYTHONDONTWRITEBYTECODE: "1",
    OMP_NUM_THREADS: "2",
    MKL_NUM_THREADS: "2",
  });
  if (!exe) env.PYTHONPATH = path.join(checkout, "apps", "api");
  const url = "http://127.0.0.1:" + webPort;
  let backend: ChildProcess | undefined,
    web: ChildProcess | undefined,
    restarts = 0;
  async function startBackend() {
    const args = [
      ...(exe ? [] : ["-m", "reefvision.desktop"]),
      "--host",
      "127.0.0.1",
      "--port",
      String(apiPort),
      "--data-dir",
      profileDir,
      "--log-file",
      path.join(evidenceDir, "desktop-" + restarts + ".log"),
    ];
    const launched = launch(
      exe ?? python,
      args,
      checkout,
      env,
      path.join(evidenceDir, "desktop-console-" + restarts + ".log"),
    );
    backend = launched.proc;
    await listen(apiPort, launched.proc, launched.error);
  }
  async function close() {
    try {
      await stop(web, false);
    } finally {
      await stop(backend, true);
    }
  }
  const webEnv = {
    ...env,
    VITE_API_BASE_URL: "http://127.0.0.1:" + apiPort + "/api/v1",
  };
  const buildDir = path.join(evidenceDir, "web-dist");
  try {
    const git = (args: string[]) =>
      spawnSync("git", args, {
        cwd: checkout,
        encoding: "utf8",
        windowsHide: true,
      });
    const revision = git(["rev-parse", "--verify", "HEAD"]);
    const status = git(["status", "--porcelain", "--untracked-files=normal"]);
    const build = launch(
      process.execPath,
      [vite, "build", "--outDir", buildDir, "--configLoader", "runner"],
      mediaRoot,
      webEnv,
      path.join(evidenceDir, "web-build.log"),
    );
    const buildCode = await new Promise<number | null>((resolve, reject) => {
      build.proc.once("error", reject);
      build.proc.once("close", resolve);
    });
    if (buildCode !== 0)
      throw new Error("Study frontend build failed. Inspect web-build.log.");
    await startBackend();
    const launched = launch(
      process.execPath,
      [
        vite,
        "preview",
        "--outDir",
        buildDir,
        "--host",
        "127.0.0.1",
        "--port",
        String(webPort),
        "--strictPort",
        "--configLoader",
        "runner",
      ],
      mediaRoot,
      webEnv,
      path.join(evidenceDir, "web.log"),
    );
    web = launched.proc;
    await listen(webPort, web, launched.error);
    await writeFile(
      path.join(evidenceDir, "processes.json"),
      JSON.stringify(
        {
          checkout,
          profileDir,
          webRoot: mediaRoot,
          compiledWebRoot: buildDir,
          compiledEntrySha256: createHash("sha256")
            .update(await readFile(path.join(buildDir, "index.html")))
            .digest("hex"),
          sourceRevision: revision.status === 0 ? revision.stdout.trim() : null,
          workingTreeAtBuild:
            status.status === 0
              ? status.stdout.split(/\r?\n/).filter(Boolean)
              : null,
          desktop: exe ?? "source desktop",
          url,
          startedWithEmptyProfile: !closedProfile,
          fixtureDatabaseSha256,
        },
        null,
        2,
      ) + "\n",
    );
  } catch (error) {
    await close();
    throw error;
  }
  async function restart(whileStopped?: () => Promise<void>) {
    await stop(backend, true);
    await whileStopped?.();
    restarts++;
    await startBackend();
  }
  return { url, evidenceDir, profileDir, restart, close };
}
