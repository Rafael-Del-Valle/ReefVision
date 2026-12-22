import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import {
  getImages,
  imageThumbnailUrl,
  request,
  type JobRecord,
  type Project,
} from "../../api/client";
import type { ResearchView } from "./researchNavigation";

type OpenView = (view: ResearchView) => void;
type Overview = {
  image_status_counts: Record<string, number>;
  dataset_versions: number;
  registered_models: number;
  videos: number;
  scientific_records: number;
  open_issues: number;
  active_image_models: string[];
  recent_observation: {
    variable: string;
    value: number;
    unit: string;
    source_kind: string;
    qc: string;
  } | null;
  latest_round_kind: string | null;
  latest_round: string | null;
  latest_round_status: string | null;
  latest_round_samples: number | null;
};
type JobPage = {
  items: Pick<
    JobRecord,
    | "id"
    | "job_type"
    | "status"
    | "progress_current"
    | "progress_total"
    | "created_at"
  >[];
  status_counts: Record<string, number>;
};
function useOverview(projectId: string) {
  return useQuery({
    queryKey: ["project-overview", projectId],
    queryFn: ({ signal }) =>
      request<Overview>(`/projects/${projectId}/overview`, { signal }),
  });
}
function useRecentJobs(projectId: string) {
  return useQuery({
    queryKey: ["project-recent-jobs", projectId],
    queryFn: ({ signal }) =>
      request<JobPage>(
        `/projects/${projectId}/compute/activity?limit=5&offset=0`,
        { signal },
      ),
    refetchInterval: 8000,
  });
}
function JobList({ items }: { items: JobPage["items"] }) {
  return (
    <ul className="rv-activity-list">
      {items.map((job) => (
        <li key={job.id}>
          <div>
            <strong>{job.job_type.replaceAll("_", " ")}</strong>
            <small>{new Date(job.created_at).toLocaleString()}</small>
          </div>
          <span className="rv-activity-status">
            {job.status.replaceAll("_", " ")}
            {job.status === "running" && job.progress_total > 0
              ? ` · ${job.progress_current}/${job.progress_total}`
              : ""}
          </span>
        </li>
      ))}
    </ul>
  );
}
export function ProjectJobs({
  projectId,
  onOpen,
}: {
  projectId: string;
  onOpen: () => void;
}) {
  const jobs = useRecentJobs(projectId);
  const counts = jobs.data?.status_counts;
  const active = counts
    ? (counts.queued ?? 0) +
      (counts.running ?? 0) +
      (counts.cancel_requested ?? 0)
    : null;
  return (
    <details className="rv-global-menu rv-job-menu">
      <summary aria-label="Jobs and notifications">
        {active === null ? "Jobs" : `Jobs · ${active}`}
      </summary>
      <div>
        <strong>Recent job activity</strong>
        {jobs.isError ? (
          <p role="alert">Job activity unavailable.</p>
        ) : !jobs.data ? (
          <p>Loading jobs…</p>
        ) : jobs.data.items.length ? (
          <JobList items={jobs.data.items} />
        ) : (
          <p>No jobs in this project.</p>
        )}
        <button
          onClick={(e) => {
            e.currentTarget.closest("details")?.removeAttribute("open");
            onOpen();
          }}
        >
          Manage jobs
        </button>
      </div>
    </details>
  );
}
const studyActions: { view: ResearchView; title: string; detail: string }[] = [
  {
    view: "annotate",
    title: "Annotate images",
    detail: "Boxes, masks and review",
  },
  {
    view: "models",
    title: "Import a model",
    detail: "Trusted local checkpoint",
  },
  {
    view: "training",
    title: "Train a model",
    detail: "Frozen dataset and settings",
  },
  {
    view: "active_learning",
    title: "Improve a model",
    detail: "Guided active learning",
  },
  {
    view: "video_collection",
    title: "Analyze video",
    detail: "Clips and telemetry",
  },
  {
    view: "pose_review",
    title: "Estimate animal pose",
    detail: "Landmarks and skeletons",
  },
  {
    view: "morphology",
    title: "Measure coral morphology",
    detail: "Mask and scale calibration",
  },
  {
    view: "analysis",
    title: "Explore scientific data",
    detail: "Environment, geography and results",
  },
];
export function ProjectDashboard({
  project,
  onOpen,
  studyGuide,
}: {
  project: Project;
  onOpen: OpenView;
  studyGuide?: ReactNode;
}) {
  const overview = useOverview(project.id);
  const data = overview.data;
  const jobs = useRecentJobs(project.id);
  const images = useQuery({
    queryKey: ["overview-gallery", project.id],
    queryFn: ({ signal }) =>
      getImages(project.id, { page: 1, pageSize: 4, sortBy: "newest" }, signal),
  });
  const total = data
    ? Object.values(data.image_status_counts).reduce((a, b) => a + b, 0)
    : null;
  const reviewed = data?.image_status_counts.reviewed ?? 0;
  return (
    <section className="rv-dashboard" aria-label="Project overview">
      <header className="rv-dashboard-title">
        <div>
          <p className="eyebrow">Project overview</p>
          <h2>{project.name}</h2>
          {project.description && <p>{project.description}</p>}
        </div>
        <button onClick={() => onOpen(total ? "annotate" : "gallery")}>
          {total ? "Open annotation" : "Import images"}
        </button>
      </header>
      {studyGuide}
      {overview.isError && (
        <p role="alert">
          Project totals unavailable.{" "}
          <button className="secondary" onClick={() => void overview.refetch()}>
            Retry totals
          </button>
        </p>
      )}
      <div className="rv-stat-strip">
        {(
          [
            [total, "Images", "gallery"],
            [data?.videos, "Videos", "video_collection"],
            [data?.dataset_versions, "Dataset versions", "versions"],
            [data?.registered_models, "Registered models", "models"],
          ] as const
        ).map(([value, label, view]) => (
          <button key={label} onClick={() => onOpen(view)}>
            <strong>{value ?? "—"}</strong>
            <span>{label}</span>
          </button>
        ))}
      </div>
      <div className="rv-overview-columns">
        <section className="rv-overview-block">
          <div className="section-heading">
            <h3>Annotation progress</h3>
            <button
              className="secondary"
              onClick={() => onOpen("review_queue")}
            >
              Review queue
            </button>
          </div>
          <p>
            {data
              ? `${reviewed} of ${total} images reviewed`
              : "Loading annotation status…"}
          </p>
          {data && (
            <progress
              value={reviewed}
              max={total || 1}
              aria-label="Reviewed images"
            />
          )}
          <ul className="rv-status-breakdown">
            {Object.entries(data?.image_status_counts ?? {}).map(
              ([status, n]) => (
                <li key={status}>
                  <span>
                    {status.charAt(0).toUpperCase() +
                      status.slice(1).replaceAll("_", " ")}
                  </span>
                  <strong>{n}</strong>
                </li>
              ),
            )}
          </ul>
          {data && data.open_issues > 0 && (
            <button
              className="secondary"
              onClick={() => onOpen("quality_control")}
            >
              Inspect {data.open_issues} open QC findings
            </button>
          )}
        </section>
        <section className="rv-overview-block">
          <div className="section-heading">
            <h3>Recent images</h3>
            <button className="secondary" onClick={() => onOpen("gallery")}>
              Open media
            </button>
          </div>
          {images.data?.items.length ? (
            <div className="rv-source-strip">
              {images.data.items.map((item) => (
                <figure key={item.id}>
                  {item.thumbnail_path && (
                    <img
                      src={imageThumbnailUrl(item.id)}
                      alt={item.original_filename}
                    />
                  )}
                  <figcaption title={item.original_filename}>
                    {item.original_filename}
                  </figcaption>
                </figure>
              ))}
            </div>
          ) : (
            <p>
              {images.isError
                ? "Image previews unavailable."
                : images.isPending
                  ? "Loading images…"
                  : "Import your first image to begin annotation."}
            </p>
          )}
        </section>
        <section className="rv-overview-block">
          <div className="section-heading">
            <h3>Models and learning</h3>
            <button
              className="secondary"
              onClick={() => onOpen("active_learning")}
            >
              Open rounds
            </button>
          </div>
          {data && (
            <>
              <p>
                <strong>Active image models</strong>
                <br />
                {data.active_image_models.join(", ") ||
                  "No deployed image model"}
              </p>
              <p>
                <strong>Latest acquisition round</strong>
                <br />
                {data.latest_round
                  ? `${data.latest_round} · ${data.latest_round_status} · ${data.latest_round_samples} ${data.latest_round_kind === "pose" ? "pose candidates" : "images"}`
                  : "No acquisition round yet"}
              </p>
            </>
          )}
          {data?.recent_observation && (
            <p>
              <strong>Latest scientific observation</strong>
              <br />
              {data.recent_observation.variable.replaceAll("_", " ")} ·{" "}
              {data.recent_observation.value} {data.recent_observation.unit} ·{" "}
              {data.recent_observation.source_kind} · QC{" "}
              {data.recent_observation.qc}
            </p>
          )}
          {data && (
            <button
              className="secondary"
              onClick={() => onOpen("environmental_context")}
            >
              {data.scientific_records} scientific records
            </button>
          )}
        </section>
        <section className="rv-overview-block">
          <div className="section-heading">
            <h3>Recent activity</h3>
            <button className="secondary" onClick={() => onOpen("compute")}>
              All jobs
            </button>
          </div>
          {jobs.data?.items.length ? (
            <JobList items={jobs.data.items.slice(0, 3)} />
          ) : (
            <p>
              {jobs.isError
                ? "Job activity unavailable."
                : jobs.isPending
                  ? "Loading jobs…"
                  : "No project jobs yet."}
            </p>
          )}
        </section>
      </div>
      <h3>Start a research task</h3>
      <div className="rv-task-directory">
        {studyActions.map((item) => (
          <button
            className="secondary"
            key={item.view}
            onClick={() => onOpen(item.view)}
          >
            <strong>{item.title}</strong>
            <small>{item.detail}</small>
          </button>
        ))}
      </div>
    </section>
  );
}
export function AnalysisDirectory({
  projectId,
  onOpen,
}: {
  projectId: string;
  onOpen: OpenView;
}) {
  const overview = useOverview(projectId);
  const groups: [ResearchView, string, string][] = [
    [
      "computed_metrics",
      "Detection and counting",
      "Aggregate annotated objects and calculate unit-aware formulas.",
    ],
    [
      "morphology",
      "Segmentation and morphology",
      "Open an image to measure verified masks, skeletons and calibrated lengths.",
    ],
    [
      "video",
      "Tracking and geography",
      "Inspect tracks, telemetry and the evidence for estimated coordinates.",
    ],
    [
      "pose_review",
      "Pose and behavior",
      "Inspect landmark observations and behavior across frames.",
    ],
    [
      "environmental_context",
      "Environmental observations",
      "Select source measurements, inspect units and run environmental analyses.",
    ],
    [
      "scientific_heatmaps",
      "Scientific heatmaps",
      "Explore reviewed annotations and predictions in separate layers.",
    ],
    [
      "study_design",
      "Study design",
      "Review experimental units, exclusions and frozen study plans.",
    ],
    [
      "reproducibility",
      "Reports and exports",
      "Package scientific results with their dataset and model lineage.",
    ],
  ];
  const d = overview.data;
  const imageTotal = d
    ? Object.values(d.image_status_counts).reduce((n, v) => n + v, 0)
    : undefined;
  function prerequisite(view: ResearchView) {
    if (!d) return null;
    if ((view === "video" || view === "pose_review") && !d.videos)
      return "Import a recording to begin video analysis.";
    if (
      (view === "morphology" || view === "scientific_heatmaps") &&
      imageTotal === 0
    )
      return "Import an image to begin.";
    if (view === "environmental_context" && !d.scientific_records)
      return "Add observations in this workspace.";
    return null;
  }
  return (
    <section className="rv-dashboard">
      <header className="rv-dashboard-title">
        <div>
          <p className="eyebrow">Analysis</p>
          <h2>Scientific analysis</h2>
          {d && (
            <p>
              {Object.values(d.image_status_counts).reduce((a, b) => a + b, 0)}{" "}
              images · {d.videos} videos · {d.scientific_records} scientific
              records
            </p>
          )}
        </div>
      </header>
      <div className="rv-analysis-directory">
        {groups.map(([view, label, detail]) => (
          <button className="secondary" key={view} onClick={() => onOpen(view)}>
            <strong>{label}</strong>
            <span>{detail}</span>
            {prerequisite(view) && <small>{prerequisite(view)}</small>}
          </button>
        ))}
      </div>
    </section>
  );
}
