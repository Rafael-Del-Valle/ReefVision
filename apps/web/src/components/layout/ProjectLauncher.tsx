import { useMemo, useState } from "react";

import type { ProjectSummary } from "../../api/client";
import { ErrorState } from "../ui/AsyncState";
import { StatusBadge } from "../ui/StatusBadge";

const PINNED_PROJECTS_KEY = "reefvision.ui.pinned-projects.v1";

function readPinnedProjects(): string[] {
  try {
    const parsed = JSON.parse(
      window.localStorage.getItem(PINNED_PROJECTS_KEY) ?? "[]",
    ) as unknown;
    return Array.isArray(parsed)
      ? parsed.filter((value): value is string => typeof value === "string")
      : [];
  } catch {
    return [];
  }
}

function formatUpdatedAt(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Updated recently";
  return `Updated ${date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year:
      date.getFullYear() === new Date().getFullYear() ? undefined : "numeric",
  })}`;
}

export function ProjectLauncher({
  projects,
  version,
  offerGuide = true,
  serviceState,
  libraryStatus,
  libraryError,
  onRetryLibrary,
  onCreateProject,
  onOpenProject,
  onImportPackage,
  onOpenSystem,
  onOpenOnboarding,
}: {
  projects: ProjectSummary[];
  version: string;
  serviceState: "pending" | "ready" | "unavailable";
  libraryStatus: "pending" | "success" | "error";
  libraryError?: Error | null;
  onRetryLibrary: () => void;
  onCreateProject: () => void;
  offerGuide?: boolean;
  onOpenProject: (projectId: string) => void;
  onImportPackage: () => void;
  onOpenSystem: () => void;
  onOpenOnboarding: () => void;
}) {
  const [pinnedIds, setPinnedIds] = useState<string[]>(readPinnedProjects);
  const [projectSearch, setProjectSearch] = useState("");

  const recentProjects = useMemo(
    () =>
      [...projects].sort(
        (a, b) =>
          new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
      ),
    [projects],
  );

  const pinnedProjects = recentProjects.filter((project) =>
    pinnedIds.includes(project.id),
  );

  function togglePinned(projectId: string): void {
    setPinnedIds((current) => {
      const next = current.includes(projectId)
        ? current.filter((value) => value !== projectId)
        : [...current, projectId];
      window.localStorage.setItem(PINNED_PROJECTS_KEY, JSON.stringify(next));
      return next;
    });
  }

  const projectCollection =
    pinnedProjects.length > 0
      ? [
          ...pinnedProjects,
          ...recentProjects.filter(
            (project) => !pinnedIds.includes(project.id),
          ),
        ]
      : recentProjects;
  const search = projectSearch.trim().toLocaleLowerCase();
  const displayedProjects = search
    ? projectCollection.filter((project) =>
        project.name.toLocaleLowerCase().includes(search),
      )
    : projectCollection.slice(0, 12);

  return (
    <section className="rv-launcher" aria-label="ReefVision project launcher">
      <header className="rv-launcher-hero">
        <div className="rv-launcher-copy">
          <h2>Research projects</h2>
          <p>Open a local study or create a project for a new collection.</p>
          <div className="rv-launcher-actions">
            <button type="button" onClick={onCreateProject}>
              New project
            </button>
            <button
              type="button"
              className="secondary"
              onClick={onImportPackage}
              title="Import a portable ReefVision project package as a new local project."
            >
              Import project
            </button>
            {offerGuide && (
              <button
                type="button"
                className="secondary"
                onClick={onOpenOnboarding}
              >
                Quick start guide
              </button>
            )}
          </div>
        </div>

        <aside
          className="rv-launcher-release"
          aria-label="Local system summary"
        >
          <div className="rv-launcher-release-heading">
            <span className="rv-brand-mark" aria-hidden="true">
              RV
            </span>
            <div>
              <strong>ReefVision {version}</strong>
              <small>Local-first research environment</small>
            </div>
          </div>
          <dl>
            <div>
              <dt>Local service</dt>
              <dd>
                <StatusBadge
                  status={
                    serviceState === "ready"
                      ? "ready"
                      : serviceState === "pending"
                        ? "pending"
                        : "unavailable"
                  }
                  label={
                    serviceState === "ready"
                      ? "Ready"
                      : serviceState === "pending"
                        ? "Connecting"
                        : "Unavailable"
                  }
                />
              </dd>
            </div>
            <div>
              <dt>Projects</dt>
              <dd>
                {projects.length || (libraryStatus === "success" ? 0 : "—")}
              </dd>
            </div>
            <div>
              <dt>Execution</dt>
              <dd>Local / offline-capable</dd>
            </div>
          </dl>
          <button type="button" className="secondary" onClick={onOpenSystem}>
            System status
          </button>
        </aside>
      </header>

      <div className="rv-launcher-section-heading">
        <div>
          <p className="eyebrow">Recent work</p>
          <h3>
            {pinnedProjects.length > 0
              ? "Pinned and recent projects"
              : "Recent projects"}
          </h3>
        </div>
        {projects.length > 0 && (
          <label className="rv-project-search">
            Find projects
            <input
              type="search"
              value={projectSearch}
              onChange={(event) => setProjectSearch(event.target.value)}
            />
          </label>
        )}
      </div>

      {libraryStatus === "error" && (
        <ErrorState
          title="Could not load the project library"
          message="Check the local service in System status, then retry."
          error={libraryError ?? undefined}
          onRetry={onRetryLibrary}
        />
      )}
      {displayedProjects.length > 0 ? (
        <div className="rv-project-launcher-grid">
          {displayedProjects.map((project) => {
            const pinned = pinnedIds.includes(project.id);
            return (
              <article className="rv-project-launcher-card" key={project.id}>
                <button
                  type="button"
                  className="rv-project-launcher-open"
                  onClick={() => onOpenProject(project.id)}
                  aria-label={`Open ${project.name}`}
                >
                  <span className="rv-project-card-kicker">
                    {pinned ? "Pinned project" : "Research project"}
                  </span>
                  <strong>{project.name}</strong>
                  <span>
                    {project.description || "No project description."}
                  </span>
                  <small>
                    {project.active_label_class_count} active{" "}
                    {project.active_label_class_count === 1
                      ? "class"
                      : "classes"}{" "}
                    · {formatUpdatedAt(project.updated_at)}
                  </small>
                </button>
                <button
                  type="button"
                  className="rv-pin-button"
                  aria-pressed={pinned}
                  onClick={() => togglePinned(project.id)}
                >
                  {pinned ? "Unpin" : "Pin"}
                </button>
              </article>
            );
          })}
        </div>
      ) : libraryStatus === "pending" ? (
        <p role="status">Loading projects…</p>
      ) : libraryStatus === "error" ? null : search ? (
        <p role="status" className="annotation-helper">
          No projects match your search.
        </p>
      ) : (
        <div className="rv-launcher-empty">
          <span className="rv-empty-glyph" aria-hidden="true">
            +
          </span>
          <div>
            <h3>No projects yet</h3>
            <p>
              Create a project to start organizing images, annotations,
              measurements, models, and review evidence.
            </p>
          </div>
          <button type="button" onClick={onCreateProject}>
            Create project
          </button>
        </div>
      )}
    </section>
  );
}
