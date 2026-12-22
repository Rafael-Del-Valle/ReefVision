import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createLabelClass,
  importImages,
  registerModel,
  request,
  type Project,
} from "../../api/client";
import type { AnatomySchemaRevision } from "../pose/anatomyApi";
import type { StudyAction } from "../study-guide/studySteps";
import { GuidedPoseContinuation } from "./GuidedPoseContinuation";
import {
  poseTrainingDatasetNativePackageUrl,
  type PoseTrainingDataset,
} from "./poseActiveLearningApi";
import {
  createVideoTrack,
  updateVideoTrack,
  videoFrameUrl,
  type TrackingModelRecord,
  type VideoAssetRecord,
  type VideoTrackRecord,
} from "./videoApi";

type Role = "training" | "validation" | "evaluation";
type Box = [number, number, number, number];
interface Cohort {
  role: Role;
  dataset: PoseTrainingDataset;
}

export function FirstPoseStudyPanel({
  project,
  video,
  schema,
  tracks,
  selectedTrack,
  frame,
  models,
  step,
  preferredModel,
  onTrack,
  onInference,
  onPrepare,
  preparing,
}: {
  project: Project;
  video?: VideoAssetRecord;
  schema: AnatomySchemaRevision | null;
  tracks: VideoTrackRecord[];
  selectedTrack?: VideoTrackRecord;
  frame: number;
  models: TrackingModelRecord[];
  step?: StudyAction;
  preferredModel?: string;
  onTrack: (id: string) => void;
  onInference: (id: string) => void;
  onPrepare: () => void;
  preparing: boolean;
}) {
  const cache = useQueryClient();
  const [label, setLabel] = useState("");
  const [corner, setCorner] = useState<[number, number] | null>(null);
  const [box, setBox] = useState<Box | null>(null);
  const [recording, setRecording] = useState("");
  const [animal, setAnimal] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [role, setRole] = useState<Role>("training");
  const [training, setTraining] = useState("");
  const [model, setModel] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [message, setMessage] = useState("");
  const [openSection, setOpenSection] = useState<
    "review" | "cohorts" | "model"
  >("review");
  useEffect(() => {
    if (step === "model" || step === "inference") setOpenSection("model");
    else if (step === "dataset" || step === "train" || step === "evaluate")
      setOpenSection("cohorts");
    else if (step === "review") setOpenSection("review");
  }, [step]);
  useEffect(() => {
    setConfirmed(false);
    setAnimal("");
    setRecording("");
    setBox(null);
    setCorner(null);
    setMessage("");
  }, [video?.id]);
  useEffect(() => {
    setConfirmed(false);
  }, [selectedTrack?.id, selectedTrack?.revision]);
  const [className, setClassName] = useState("");
  const [stillReport, setStillReport] = useState("");
  const addClass = useMutation({
    mutationFn: () =>
      createLabelClass(project.id, {
        class_index:
          Math.max(-1, ...project.label_classes.map((l) => l.class_index)) + 1,
        name: className.trim(),
        display_color: "#318978",
      }),
    onSuccess: async (c) => {
      setLabel(c.id);
      setClassName("");
      await cache.invalidateQueries({ queryKey: ["project", project.id] });
    },
  });
  const importStills = useMutation({
    mutationFn: (files: File[]) => importImages(project.id, files),
    onSuccess: async (r) => {
      setStillReport(
        r.successful.length +
          " imported · " +
          r.duplicates.length +
          " duplicates · " +
          (r.failed.length + r.unsupported.length) +
          " failed or unsupported.",
      );
      await cache.invalidateQueries({
        queryKey: ["pose-gallery-stills", project.id],
      });
    },
  });
  const cohorts = useQuery({
    queryKey: ["manual-pose-cohorts", project.id],
    queryFn: ({ signal }) =>
      request<Cohort[]>("/projects/" + project.id + "/manual-pose-cohorts", {
        signal,
      }),
  });
  const labels = project.label_classes.filter((l) => l.is_active);
  const labelId = label || labels[0]?.id || "";
  const manual = tracks.filter(
    (t) =>
      !t.source_model_id &&
      !t.source_job_id &&
      t.metadata_json?.source === "human",
  );
  const selected = manual.find((t) => t.id === selectedTrack?.id);
  const trainingSets = (cohorts.data ?? []).filter(
    (c) => c.role === "training",
  );
  const chosen =
    trainingSets.find((c) => c.dataset.id === training) ?? trainingSets[0];
  const native = models.filter(
    (m) => m.provider_name === "reefpose" && m.task === "pose",
  );
  const modelId =
    native.find((m) => m.id === (model || preferredModel))?.id ??
    (native.length === 1 ? native[0].id : "");
  const studySource = video && !!video.frame_directory_path;
  const create = useMutation({
    mutationFn: async () => {
      if (!video || !box || !schema || !labelId)
        throw Error("Choose a source, anatomy, class and animal bounds.");
      return createVideoTrack(video.id, {
        label_class_id: labelId,
        geometry_kind: "bbox",
        interpolation: "hold",
        status: "draft",
        keyframes: [{ frame, bbox: box }],
        pose_schema_binding: {
          schema_id: schema.id,
          schema_revision: schema.revision,
          content_hash: schema.content_hash,
        },
      });
    },
    onSuccess: async (t) => {
      await cache.invalidateQueries({ queryKey: ["video-tracks", t.video_id] });
      onTrack(t.id);
      setMessage(
        "Animal track created. Open the source landmark editor to place points.",
      );
    },
  });
  const freeze = useMutation({
    mutationFn: async () => {
      if (
        !video ||
        !selected ||
        !confirmed ||
        !reviewer.trim() ||
        !animal.trim() ||
        !recording.trim()
      )
        throw Error(
          "Choose a manually labelled track, identify its source and confirm review.",
        );
      const observations = selected.keyframes_json.flatMap(
        (f) => f.pose_observations ?? [],
      );
      if (
        !observations.some(
          (o) =>
            o.source === "manual" &&
            (o.status === "visible" || o.status === "occluded"),
        )
      )
        throw Error("Save manual source landmarks in the editor first.");
      const verified =
        selected.status === "verified"
          ? selected
          : await updateVideoTrack(selected.id, {
              base_revision: selected.revision,
              label_class_id: selected.label_class_id,
              keyframes: selected.keyframes_json,
              interpolation:
                selected.interpolation === "linear" ? "linear" : "hold",
              status: "verified",
            });
      return request<PoseTrainingDataset>(
        "/projects/" +
          project.id +
          "/videos/" +
          video.id +
          "/manual-pose-dataset",
        {
          method: "POST",
          body: JSON.stringify({
            role,
            recording_id: recording,
            tracks: [
              {
                track_id: verified.id,
                revision: verified.revision,
                animal_id: animal,
              },
            ],
            reviewed_by: reviewer,
            confirmed: true,
          }),
        },
      );
    },
    onSuccess: async (d) => {
      setMessage(
        "Frozen " + role + " cohort · " + d.item_count + " reviewed pose(s).",
      );
      if (role === "training") setTraining(d.id);
      setConfirmed(false);
      await cache.invalidateQueries({
        queryKey: ["manual-pose-cohorts", project.id],
      });
    },
    onSettled: () =>
      cache.invalidateQueries({ queryKey: ["video-tracks", video?.id] }),
  });
  const upload = useMutation({
    mutationFn: () =>
      registerModel(project.id, {
        file: file!,
        purpose: "detector",
        providerName: "reefpose",
      }),
    onSuccess: async (m) => {
      setModel(m.id);
      setMessage("Registered native model · " + m.display_name);
      await cache.invalidateQueries({
        queryKey: ["video-tracking-models", project.id],
      });
    },
  });
  return (
    <section
      className="management-card first-pose-study"
      aria-label="First ReefPose study"
    >
      <h3>First ReefPose study</h3>
      <p>
        Define the anatomy, mark animals on source pixels, then keep independent
        recordings and individuals for training, validation and final
        evaluation.
      </p>
      {step === "round" && (
        <p>
          <a href="#native-pose-acquisition">
            Open pose acquisition and verified review
          </a>
        </p>
      )}
      <nav aria-label="First pose study steps">
        <a href="#pose-anatomy">Define anatomy</a> ·{" "}
        <a href="#pose-media-source">Choose source</a> ·{" "}
        <button
          type="button"
          aria-pressed={openSection === "review"}
          onClick={() => setOpenSection("review")}
        >
          Label and verify
        </button>{" "}
        <button
          type="button"
          aria-pressed={openSection === "cohorts"}
          onClick={() => setOpenSection("cohorts")}
        >
          Frozen cohorts and training
        </button>{" "}
        <button
          type="button"
          aria-pressed={openSection === "model"}
          onClick={() => {
            void cache.invalidateQueries({
              queryKey: ["video-tracking-models", project.id],
            });
            setOpenSection("model");
          }}
        >
          Native model and inference
        </button>
      </nav>
      <details open={step === "media" || undefined}>
        <summary>Import source images or video</summary>
        <label>
          Import ordinary pose images
          <input
            type="file"
            multiple
            accept="image/*"
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              if (files.length) importStills.mutate(files);
            }}
          />
        </label>
        <p role="status">{stillReport}</p>
        <a href="#pose-media-source">
          Choose a gallery still or import and extract video frames
        </a>
      </details>
      <details
        open={
          step === "labels" ||
          (!labels.length && openSection === "review") ||
          undefined
        }
      >
        <summary>Study animal class and anatomy</summary>
        <label>
          New study animal class
          <input
            value={className}
            onChange={(e) => setClassName(e.target.value)}
          />
        </label>
        <button
          disabled={!className.trim() || addClass.isPending}
          onClick={() => addClass.mutate()}
        >
          Add study animal class
        </button>
        <a href="#pose-anatomy">Design or revise anatomical template</a>
      </details>
      {openSection === "review" && (
        <div className="form-stack">
          <p>
            {schema
              ? schema.name + " · anatomy revision " + schema.revision
              : "Create or select a saved anatomy template."}{" "}
            {video
              ? video.original_filename
              : "Open a gallery still or import a video."}
          </p>
          {video && !studySource && (
            <div>
              <p>
                {video.metadata_json.pose_still_source
                  ? "Prepare frame zero of the lossless still for annotation. The original image has no elapsed time."
                  : "Prepare video review frames at the sampling interval in the source panel."}
              </p>
              <button disabled={preparing} onClick={onPrepare}>
                {preparing
                  ? "Preparing source pixels…"
                  : "Prepare source pixels for annotation"}
              </button>
            </div>
          )}
          {studySource && video && (
            <>
              <label>
                Animal class
                <select
                  value={labelId}
                  onChange={(e) => setLabel(e.target.value)}
                >
                  {labels.map((l) => (
                    <option key={l.id} value={l.id}>
                      {l.name}
                    </option>
                  ))}
                </select>
              </label>
              <details>
                <summary>Choose animal bounds on source frame {frame}</summary>
                <p>
                  Click opposite corners of the animal. For a single isolated
                  animal you can use the full source.
                </p>
                <img
                  alt="Choose opposite corners around the animal"
                  style={{
                    maxWidth: "100%",
                    maxHeight: 280,
                    cursor: "crosshair",
                    display: "block",
                  }}
                  src={videoFrameUrl(video.id, frame)}
                  onClick={(e) => {
                    const r = e.currentTarget.getBoundingClientRect();
                    const p: [number, number] = [
                      Math.round(
                        ((e.clientX - r.left) * video.width_px) / r.width,
                      ),
                      Math.round(
                        ((e.clientY - r.top) * video.height_px) / r.height,
                      ),
                    ];
                    if (corner) {
                      const w = Math.abs(p[0] - corner[0]),
                        h = Math.abs(p[1] - corner[1]);
                      if (w && h)
                        setBox([
                          Math.min(p[0], corner[0]),
                          Math.min(p[1], corner[1]),
                          w,
                          h,
                        ]);
                      setCorner(null);
                    } else {
                      setCorner(p);
                      setBox(null);
                    }
                  }}
                />
              </details>
              <button
                type="button"
                onClick={() => {
                  setBox([0, 0, video.width_px, video.height_px]);
                  setCorner(null);
                }}
              >
                Use full source for one animal
              </button>
              <p aria-live="polite">
                {box
                  ? "Animal bounds (x, y, width, height) " + box.join(", ")
                  : corner
                    ? "Choose the opposite corner."
                    : "Choose animal bounds before starting a track."}
              </p>
              <button
                disabled={!schema || !box || !labelId || create.isPending}
                onClick={() => create.mutate()}
              >
                Start manual animal track
              </button>
            </>
          )}
          {manual.length > 0 && (
            <>
              <label>
                Manual animal track
                <select
                  value={selected?.id ?? ""}
                  onChange={(e) => onTrack(e.target.value)}
                >
                  <option value="">Choose a track</option>
                  {manual.map((t) => (
                    <option value={t.id} key={t.id}>
                      Track {t.track_number} · {t.status}
                    </option>
                  ))}
                </select>
              </label>
              <a href="#pose-manual-landmarks">Open source landmark editor</a>
              <a href="#pose-edit-tracks">Add another keyframe to this track</a>
            </>
          )}
          {selected && (
            <fieldset>
              <legend>Verify and freeze this animal’s reviewed frames</legend>
              <label>
                Recording or specimen group
                <input
                  value={recording}
                  onChange={(e) => setRecording(e.target.value)}
                />
              </label>
              <label>
                Individual animal ID
                <input
                  value={animal}
                  onChange={(e) => setAnimal(e.target.value)}
                />
              </label>
              <label>
                Independent cohort role
                <select
                  value={role}
                  onChange={(e) => setRole(e.target.value as Role)}
                >
                  <option value="training">Training · fit weights</option>
                  <option value="validation">Validation · development</option>
                  <option value="evaluation">Evaluation · final holdout</option>
                </select>
              </label>
              <label>
                Reviewed by
                <input
                  value={reviewer}
                  onChange={(e) => setReviewer(e.target.value)}
                />
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={confirmed}
                  onChange={(e) => setConfirmed(e.target.checked)}
                />
                I verified these landmarks against the source and checked the
                recording and individual IDs.
              </label>
              <button
                disabled={
                  !confirmed ||
                  !reviewer.trim() ||
                  !animal.trim() ||
                  !recording.trim() ||
                  freeze.isPending
                }
                onClick={() => freeze.mutate()}
              >
                Verify and freeze reviewed poses
              </button>
            </fieldset>
          )}
        </div>
      )}
      {openSection === "cohorts" && (
        <div className="form-stack">
          <p>
            Use a separate source recording and individual for each role. Cohort
            packages retain the frozen anatomy, source and review evidence.
          </p>
          {!cohorts.data?.length && <p>No manual cohorts frozen yet.</p>}
          <ul>
            {(cohorts.data ?? []).map((c) => (
              <li key={c.dataset.id}>
                {c.dataset.name} · {c.dataset.item_count} poses ·{" "}
                <a
                  href={poseTrainingDatasetNativePackageUrl(c.dataset.id)}
                  download
                >
                  Download frozen review package
                </a>
              </li>
            ))}
          </ul>
          {chosen && (
            <>
              <label>
                Training cohort
                <select
                  value={chosen.dataset.id}
                  onChange={(e) => setTraining(e.target.value)}
                >
                  {trainingSets.map((c) => (
                    <option key={c.dataset.id} value={c.dataset.id}>
                      {c.dataset.name}
                    </option>
                  ))}
                </select>
              </label>
              <GuidedPoseContinuation
                id="first-study-pose-continuation"
                key={chosen.dataset.id}
                dataset={chosen.dataset}
                datasets={(cohorts.data ?? []).map((c) => c.dataset)}
                roles={Object.fromEntries(
                  (cohorts.data ?? []).map((c) => [c.dataset.id, c.role]),
                )}
              />
            </>
          )}
        </div>
      )}
      {openSection === "model" && (
        <div className="form-stack">
          <p>
            Scratch training registers its native checkpoint. You can also
            import a native ReefPose checkpoint produced elsewhere. Inspect the
            anatomy and class mapping before applying it to new sources.
          </p>
          <label>
            Native ReefPose checkpoint (.pt)
            <input
              type="file"
              accept=".pt"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </label>
          <button
            disabled={!file || upload.isPending}
            onClick={() => upload.mutate()}
          >
            Register native ReefPose checkpoint
          </button>
          {native.length > 0 && (
            <>
              <label>
                Native inference model
                <select
                  value={modelId}
                  onChange={(e) => setModel(e.target.value)}
                >
                  <option value="">Select a native model</option>
                  {native.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.display_name}
                    </option>
                  ))}
                </select>
              </label>
              <button
                disabled={!modelId}
                onClick={() => modelId && onInference(modelId)}
              >
                Open native inference controls
              </button>
            </>
          )}
        </div>
      )}
      {message && <p role="status">{message}</p>}
      {(create.error ||
        freeze.error ||
        upload.error ||
        cohorts.error ||
        addClass.error ||
        importStills.error) && (
        <p role="alert">
          {
            (
              create.error ||
              freeze.error ||
              upload.error ||
              cohorts.error ||
              addClass.error ||
              importStills.error
            )?.message
          }
        </p>
      )}
    </section>
  );
}
