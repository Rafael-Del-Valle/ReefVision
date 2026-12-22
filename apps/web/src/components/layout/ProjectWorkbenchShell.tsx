import {
  Suspense,
  useEffect,
  useId,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";

import type { Project } from "../../api/client";
import {
  ContextualPanelLayoutProvider,
  useContextualPanelLayout,
} from "./ContextualPanelLayout";
import { ContextualPanelManager } from "./ContextualPanelManager";
import {
  closeDetachedPanelWindow,
  detachedPanelChannelName,
  isDetachedInspectorMessage,
  openDetachedPanelWindow,
} from "./detachedPanelBridge";
import {
  WORKSPACE_PRESETS,
  workspacePreset,
  type WorkspacePresetId,
} from "./workspacePresets";
import type { WorkspaceInspectorView } from "./workspaceInspector";

interface WorkbenchLayoutPreferences {
  inspectorWidth: number;
  navigationCollapsed: boolean;
  inspectorCollapsed: boolean;
  inspectorDetached: boolean;
}

function layoutStorageKey(projectId: string): string {
  return `reefvision.ui.workbench-layout.${projectId}.v1`;
}

function readLayoutPreferences(projectId: string): WorkbenchLayoutPreferences {
  try {
    const parsed = JSON.parse(
      window.localStorage.getItem(layoutStorageKey(projectId)) ?? "{}",
    ) as Partial<WorkbenchLayoutPreferences>;

    return {
      inspectorWidth: Math.max(
        240,
        Math.min(520, Number(parsed.inspectorWidth) || 288),
      ),
      navigationCollapsed: parsed.navigationCollapsed === true,
      inspectorCollapsed: parsed.inspectorCollapsed === true,
      inspectorDetached: parsed.inspectorDetached === true,
    };
  } catch {
    return {
      inspectorWidth: 288,
      navigationCollapsed: false,
      inspectorCollapsed: false,
      inspectorDetached: false,
    };
  }
}

function persistLayoutPreferences(
  projectId: string,
  layout: WorkbenchLayoutPreferences,
): void {
  try {
    window.localStorage.setItem(
      layoutStorageKey(projectId),
      JSON.stringify(layout),
    );
  } catch {
    // A session can still change its presentation when storage is unavailable.
  }
}

interface WorkbenchProps {
  project: Project;
  navigation: ReactNode;
  contextNavigation?: ReactNode;
  workspaceLabel?: string;
  fullWidth?: boolean;
  inferenceRequest?: { project: string };
  contextTitle: string;
  contextDescription: string;
  activePreset: WorkspacePresetId;
  activeInspectorView?: WorkspaceInspectorView;
  onPresetChange: (presetId: WorkspacePresetId) => void;
  onHome: () => void;
  onSystem: () => void;
  onArchive: () => void;
  children: ReactNode;
  inspector?: ReactNode;
}

export function ProjectWorkbenchShell(props: WorkbenchProps) {
  if (!props.activeInspectorView) return <Workbench {...props} />;
  return (
    <ContextualPanelLayoutProvider
      key={props.project.id}
      projectId={props.project.id}
      view={props.activeInspectorView}
      preset={props.activePreset}
    >
      <Workbench {...props} />
    </ContextualPanelLayoutProvider>
  );
}

function Workbench({
  project,
  navigation,
  contextNavigation,
  workspaceLabel,
  fullWidth = false,
  inferenceRequest,
  contextTitle,
  activePreset,
  onPresetChange,
  onHome,
  onArchive,
  children,
  inspector,
}: WorkbenchProps) {
  const [layout, setLayout] = useState<WorkbenchLayoutPreferences>(() =>
    readLayoutPreferences(project.id),
  );

  const [panelBusy, setPanelBusy] = useState(false);
  const [panelError, setPanelError] = useState<string | null>(null);
  const panelManagerId = useId();
  const panelLayout = useContextualPanelLayout();

  function patchLayout(patch: Partial<WorkbenchLayoutPreferences>): void {
    setLayout((current) => {
      const next = {
        ...current,
        ...patch,
      };

      persistLayoutPreferences(project.id, next);

      return next;
    });
  }

  useEffect(() => {
    const next = readLayoutPreferences(project.id);

    setLayout(next);
    setPanelError(null);

    if (next.inspectorDetached && inspector) {
      void openDetachedPanelWindow({
        projectId: project.id,
        panelId: "inspector",
        title: `${project.name} — ReefVision Inspector`,
      }).then((result) => {
        if (result.ok) {
          return;
        }

        const fallback = {
          ...next,
          inspectorDetached: false,
        };

        setLayout(fallback);
        persistLayoutPreferences(project.id, fallback);

        setPanelError(
          result.error ?? "The detached inspector could not be restored.",
        );
      });
    }

    return () => {
      void closeDetachedPanelWindow(project.id, "inspector");
    };
  }, [project.id, project.name]);

  useEffect(() => {
    if (typeof BroadcastChannel === "undefined") {
      return;
    }

    const channel = new BroadcastChannel(detachedPanelChannelName(project.id));

    const receive = (event: MessageEvent<unknown>) => {
      if (!isDetachedInspectorMessage(event.data)) {
        return;
      }

      if (
        event.data.projectId !== project.id ||
        event.data.kind !== "command" ||
        event.data.command.type !== "dock"
      ) {
        return;
      }

      patchLayout({
        inspectorCollapsed: false,
        inspectorDetached: false,
      });
    };

    channel.addEventListener("message", receive);

    return () => {
      channel.removeEventListener("message", receive);
      channel.close();
    };
  }, [project.id]);

  useEffect(() => {
    if (!inferenceRequest || inferenceRequest.project !== project.id) return;
    patchLayout({ inspectorCollapsed: false });
    if (panelLayout?.hidden.includes("image-inference"))
      panelLayout.setVisible("image-inference", true);
  }, [inferenceRequest, project.id]);

  async function detachInspector(): Promise<void> {
    if (!inspector || panelBusy) {
      return;
    }

    setPanelBusy(true);
    setPanelError(null);

    try {
      const result = await openDetachedPanelWindow({
        projectId: project.id,
        panelId: "inspector",
        title: `${project.name} — ReefVision Inspector`,
      });

      if (!result.ok) {
        setPanelError(
          result.error ?? "The detached inspector could not be opened.",
        );
        return;
      }

      patchLayout({
        inspectorCollapsed: false,
        inspectorDetached: true,
      });
    } finally {
      setPanelBusy(false);
    }
  }

  async function dockInspector(): Promise<void> {
    if (panelBusy) {
      return;
    }

    setPanelBusy(true);
    setPanelError(null);

    try {
      await closeDetachedPanelWindow(project.id, "inspector");

      patchLayout({
        inspectorCollapsed: false,
        inspectorDetached: false,
      });
    } catch (error) {
      setPanelError(
        error instanceof Error
          ? error.message
          : "The detached inspector could not be docked.",
      );
    } finally {
      setPanelBusy(false);
    }
  }

  async function resetLayout(): Promise<void> {
    if (!panelLayout || panelBusy) return;
    setPanelError(null);
    if (layout.inspectorDetached) {
      setPanelBusy(true);
      try {
        await closeDetachedPanelWindow(project.id, "inspector");
      } catch (error) {
        setPanelError(
          error instanceof Error
            ? error.message
            : "The detached inspector could not be docked.",
        );
        return;
      } finally {
        setPanelBusy(false);
      }
    }
    patchLayout({
      inspectorWidth: 288,
      navigationCollapsed: false,
      inspectorCollapsed: false,
      inspectorDetached: false,
    });
    panelLayout.reset();
  }

  const preset = workspacePreset(activePreset);

  return (
    <section
      style={
        {
          "--rv-inspector-width": layout.inspectorWidth + "px",
        } as CSSProperties
      }
      className={[
        "rv-project-workbench",
        layout.navigationCollapsed ? "navigation-collapsed" : "",
        layout.inspectorCollapsed || fullWidth ? "inspector-collapsed" : "",
        layout.inspectorDetached ? "inspector-detached" : "",
        activePreset === "review" ? "review-mode" : "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      <aside
        className="rv-workbench-rail"
        aria-label="Project workspace navigation"
      >
        {layout.navigationCollapsed ? (
          <div className="rv-collapsed-rail">
            <button
              type="button"
              className="rv-home-button"
              onClick={onHome}
              aria-label="Back to ReefVision home"
              title="Back to ReefVision home"
            >
              <span aria-hidden="true">RV</span>
            </button>

            <button
              type="button"
              className="secondary"
              aria-label="Show project navigation"
              title="Show navigation"
              onClick={() =>
                patchLayout({
                  navigationCollapsed: false,
                })
              }
            >
              ☰
            </button>
            {navigation}
          </div>
        ) : (
          <>
            <span className="rv-rail-label">Workspaces</span>
            {navigation}
            <details className="rv-rail-preferences">
              <summary>Workspace preset</summary>
              <div className="rv-preset-picker">
                <label>
                  Workspace preset
                  <select
                    value={activePreset}
                    onChange={(event) =>
                      onPresetChange(event.target.value as WorkspacePresetId)
                    }
                  >
                    {WORKSPACE_PRESETS.map((item) => (
                      <option key={item.id} value={item.id}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                </label>

                <small>{preset.description}</small>
              </div>
            </details>
            <div className="rv-workbench-rail-footer">
              <button
                type="button"
                className="secondary"
                onClick={() =>
                  patchLayout({
                    navigationCollapsed: true,
                  })
                }
              >
                Collapse navigation
              </button>

              <details>
                <summary>Project options</summary>
                <code>{project.storage_root}</code>

                <button
                  type="button"
                  className="danger-ghost"
                  onClick={onArchive}
                >
                  Archive project
                </button>
              </details>
            </div>
          </>
        )}
      </aside>

      <section className="rv-workbench-main">
        {!fullWidth && (
          <header className="rv-workbench-toolbar">
            <div>
              <p className="eyebrow">{workspaceLabel ?? preset.label}</p>
              <h3>{contextTitle}</h3>
            </div>

            <div
              className="rv-workbench-toolbar-meta"
              aria-label="Workspace context"
            >
              {panelLayout && !fullWidth && (
                <button
                  type="button"
                  className="secondary"
                  aria-expanded={panelLayout.managerOpen}
                  aria-controls={panelManagerId}
                  onClick={() =>
                    panelLayout.setManagerOpen(!panelLayout.managerOpen)
                  }
                >
                  Panels
                </button>
              )}
              {inspector && !fullWidth && (
                <div
                  className="rv-panel-layout-actions"
                  aria-label="Inspector layout controls"
                >
                  {!layout.inspectorDetached && (
                    <button
                      type="button"
                      className="secondary"
                      aria-expanded={!layout.inspectorCollapsed}
                      aria-controls="reefvision-workspace-inspector"
                      onClick={() =>
                        patchLayout({
                          inspectorCollapsed: !layout.inspectorCollapsed,
                        })
                      }
                    >
                      {layout.inspectorCollapsed
                        ? "Show inspector"
                        : "Hide inspector"}
                    </button>
                  )}

                  {layout.inspectorDetached ? (
                    <button
                      type="button"
                      className="secondary"
                      disabled={panelBusy}
                      onClick={() => void dockInspector()}
                    >
                      {panelBusy ? "Docking…" : "Dock inspector"}
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="secondary"
                      disabled={panelBusy}
                      onClick={() => void detachInspector()}
                    >
                      {panelBusy ? "Detaching…" : "Detach inspector"}
                    </button>
                  )}
                </div>
              )}
            </div>
          </header>
        )}

        {contextNavigation}
        {panelLayout?.managerOpen && !fullWidth && (
          <ContextualPanelManager
            id={panelManagerId}
            onReset={() => void resetLayout()}
            resetPending={panelBusy}
          />
        )}

        {panelError && (
          <div className="rv-panel-layout-error" role="alert">
            <strong>Inspector window unavailable</strong>
            <span>{panelError}</span>
          </div>
        )}

        {layout.inspectorDetached && (
          <div className="rv-detached-panel-banner" role="status">
            <div>
              <strong>Inspector detached</strong>
              <span>
                The contextual scientist inspector is open in a separate window.
                Scientific state remains owned by the canonical workspace.
              </span>
            </div>

            <button
              type="button"
              className="secondary"
              disabled={panelBusy}
              onClick={() => void dockInspector()}
            >
              Dock back
            </button>
          </div>
        )}

        {activePreset === "review" && (
          <div className="rv-review-mode-banner" role="status">
            <strong>Review Mode</strong>
            <span>
              Machine output remains provisional until a scientist explicitly
              verifies or corrects it.
            </span>
          </div>
        )}

        <div className="rv-workbench-stage">
          <Suspense fallback={<p role="status">Opening {contextTitle}…</p>}>
            {children}
          </Suspense>
        </div>
      </section>

      {!fullWidth &&
        !layout.inspectorCollapsed &&
        !layout.inspectorDetached && (
          <aside
            id="reefvision-workspace-inspector"
            className="rv-workbench-inspector"
            aria-label="Workspace inspector"
          >
            <div className="rv-inspector-heading">
              <p className="eyebrow">Inspector</p>
              <label className="rv-inspector-size">
                Width
                <input
                  type="range"
                  min="240"
                  max="520"
                  step="8"
                  value={layout.inspectorWidth}
                  aria-label="Inspector width"
                  onChange={(e) =>
                    patchLayout({ inspectorWidth: Number(e.target.value) })
                  }
                />
              </label>
            </div>

            {inspector ?? (
              <div className="rv-inspector-card">
                <strong>Project context</strong>

                <dl>
                  <div>
                    <dt>Active classes</dt>
                    <dd>
                      {
                        project.label_classes.filter((item) => item.is_active)
                          .length
                      }
                    </dd>
                  </div>

                  <div>
                    <dt>Annotation type</dt>
                    <dd>{project.default_annotation_type}</dd>
                  </div>

                  <div>
                    <dt>Preset</dt>
                    <dd>{preset.label}</dd>
                  </div>

                  <div>
                    <dt>Truth policy</dt>
                    <dd>Scientist verified</dd>
                  </div>
                </dl>

                <p>
                  Tool-specific controls stay inside each validated ReefVision
                  workspace. Layout visibility is saved locally for this
                  project.
                </p>
              </div>
            )}
          </aside>
        )}
    </section>
  );
}
