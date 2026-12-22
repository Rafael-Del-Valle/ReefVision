import { getJob, getTrainingRun, trainingArtifactUrl } from "../../api/client";
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  advanceGuidedPoseRound,
  getGuidedPoseRound,
  type PoseTrainingDataset,
} from "./poseActiveLearningApi";
import { getTrackingModels } from "./videoApi";

export function GuidedPoseContinuation({
  id,
  dataset,
  datasets,
  onNext,
  roles,
  initialSeed,
}: {
  id?: string;
  dataset: PoseTrainingDataset;
  datasets: PoseTrainingDataset[];
  onNext?: () => void;
  roles?: Record<string, string>;
  initialSeed?: string;
}) {
  const [open, setOpen] = useState(false);
  const [validation, setValidation] = useState("");
  const [evaluation, setEvaluation] = useState("");
  const [seed, setSeed] = useState<string | null>(null);
  const [epochs, setEpochs] = useState(10);
  const [device, setDevice] = useState("auto");
  const [batchOverride, setBatchOverride] = useState<number | null>(null);
  const [minimumCoverage, setMinimumCoverage] = useState(0.8);
  const [minimumPck, setMinimumPck] = useState(0.5);
  const [instanceMode, setInstanceMode] = useState("full_frame");
  const [reviewer, setReviewer] = useState("");
  const [reason, setReason] = useState("");
  const round = dataset.source_round_id;
  const cache = useQueryClient();
  const key = ["guided-reefpose", round];
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => getGuidedPoseRound(round, signal),
    enabled: open,
    refetchInterval: (q) =>
      [q.state.data?.training_status, q.state.data?.comparison_status].some(
        (s) => s === "queued" || s === "running",
      )
        ? 2000
        : false,
  });
  const models = useQuery({
    queryKey: ["tracking-models", dataset.project_id],
    enabled: open,
    queryFn: ({ signal }) => getTrackingModels(dataset.project_id, signal),
  });
  const advance = useMutation({
    mutationFn: ({
      step,
      payload,
    }: {
      step: "training" | "comparison" | "decision";
      payload?: object;
    }) => advanceGuidedPoseRound(round, step, payload),
    onSuccess: (state) => cache.setQueryData(key, state),
  });
  const state = query.data;
  const selectedSeed =
    seed ?? (roles ? "" : (initialSeed ?? state?.active_model_id ?? ""));
  const recommendedBatch = Math.max(
    1,
    Math.min(dataset.item_count || 1, device === "cpu" ? 2 : 8),
  );
  const batch = batchOverride ?? (selectedSeed ? null : recommendedBatch);
  useEffect(() => {
    if (state?.candidate_model_id) {
      void cache.invalidateQueries({
        queryKey: ["video-tracking-models", dataset.project_id],
      });
      void cache.invalidateQueries({
        queryKey: ["tracking-models", dataset.project_id],
      });
    }
  }, [cache, dataset.project_id, state?.candidate_model_id]);
  const failedId =
    state?.training_status === "failed"
      ? state.training_job_id
      : state?.comparison_status === "failed"
        ? state.comparison_job_id
        : null;
  const trainingActive =
    state?.training_status === "queued" || state?.training_status === "running";
  const inspectedJobId =
    failedId ?? (trainingActive ? state?.training_job_id : null);
  const inspectedJob = useQuery({
    queryKey: ["guided-pose-job", inspectedJobId],
    enabled: open && !!inspectedJobId,
    queryFn: ({ signal }) => getJob(inspectedJobId!, signal),
    refetchInterval: open && trainingActive ? 2000 : false,
  });
  const runId = state?.training_run_id;
  const artifacts = useQuery({
    queryKey: ["pose-trained-artifacts", runId],
    enabled: open && !!runId && state?.training_status === "succeeded",
    queryFn: ({ signal }) => getTrainingRun(runId!, signal),
  });
  const entries = artifacts.data?.artifact_manifest?.artifacts;
  const bestIndex = Array.isArray(entries)
    ? entries.findIndex(
        (entry: unknown) =>
          typeof entry === "object" &&
          entry !== null &&
          "name" in entry &&
          entry.name === "best.pt",
      )
    : -1;
  const choices = datasets.filter(
    (d) =>
      d.id !== dataset.id &&
      d.status === "complete" &&
      d.pose_schema_id === dataset.pose_schema_id &&
      d.pose_schema_content_hash === dataset.pose_schema_content_hash,
  );
  const decision = (action: string) =>
    advance.mutate({
      step: "decision",
      payload: {
        action,
        expected_active_model_id: state?.active_model_id ?? null,
        reviewed_by: reviewer,
        reason,
      },
    });
  const pending = advance.isPending;
  const busyDecision = pending || !reason.trim() || !reviewer.trim();
  return (
    <details
      id={id}
      tabIndex={-1}
      onToggle={(e) => setOpen(e.currentTarget.open)}
    >
      <summary>Train and compare a native ReefPose candidate</summary>
      {open && (
        <div className="form-stack">
          {inspectedJob.data?.error_message && (
            <p role="alert">{inspectedJob.data.error_message}</p>
          )}
          {(query.error || advance.error) && (
            <p role="alert">{(query.error || advance.error)?.message}</p>
          )}
          {state && !state.training_job_id && (
            <>
              <p>
                ReefPose-S estimates a location and visibility for each named
                landmark. This native training workflow uses that architecture
                for both scratch training and improvement of a compatible
                checkpoint.
              </p>
              <p>
                Basic settings start with 10 passes (epochs) over{" "}
                {dataset.item_count} reviewed{" "}
                {dataset.item_count === 1 ? "pose" : "poses"}.
                {batch !== null && (
                  <>
                    {" "}
                    Each training update uses up to {batch}{" "}
                    {batch === 1 ? "example" : "examples"}.
                  </>
                )}{" "}
                Automatic device uses a CUDA GPU when available and otherwise
                uses the CPU. Check the validation error before increasing the
                budget.
              </p>
              <p>
                Choose independent frozen validation and evaluation sets.
                Validation tunes training. Evaluation measures the finished
                candidate against the active model and seed.
              </p>
              <label>
                Validation dataset
                <select
                  value={validation}
                  onChange={(e) => setValidation(e.target.value)}
                >
                  <option value="">Select validation truth</option>
                  {choices
                    .filter(
                      (d) =>
                        d.id !== evaluation &&
                        (!roles || roles[d.id] === "validation"),
                    )
                    .map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name} · {d.item_count} poses
                      </option>
                    ))}
                </select>
              </label>
              <label>
                Evaluation dataset
                <select
                  value={evaluation}
                  onChange={(e) => setEvaluation(e.target.value)}
                >
                  <option value="">Select evaluation truth</option>
                  {choices
                    .filter(
                      (d) =>
                        d.id !== validation &&
                        (!roles || roles[d.id] === "evaluation"),
                    )
                    .map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name} · {d.item_count} poses
                      </option>
                    ))}
                </select>
              </label>
              <label>
                Starting checkpoint
                <select
                  value={selectedSeed}
                  onChange={(e) => setSeed(e.target.value)}
                >
                  <option value="">Initialize native ReefPose</option>
                  {models.data
                    ?.filter(
                      (m) =>
                        m.provider_name === "reefpose" && m.task === "pose",
                    )
                    .map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.display_name}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                Epochs
                <input
                  type="number"
                  value={epochs}
                  min={1}
                  onChange={(e) => setEpochs(e.target.valueAsNumber)}
                />
              </label>
              <label>
                Training device
                <select
                  value={device}
                  onChange={(e) => setDevice(e.target.value)}
                >
                  <option value="auto">Automatic</option>
                  <option value="cpu">CPU</option>
                  <option value="cuda">CUDA</option>
                </select>
              </label>
              <p>
                Activation requires at least eight visible reference landmarks,{" "}
                {Math.round(minimumCoverage * 100)}% matched coverage and{" "}
                {Math.round(minimumPck * 100)}% correct within the PCK
                tolerance. Coverage and PCK must also match or exceed the
                current checkpoint. Confirm the evaluation protocol before
                training.
              </p>
              <label>
                Evaluation protocol
                <select
                  value={instanceMode}
                  onChange={(e) => setInstanceMode(e.target.value)}
                >
                  <option value="full_frame">
                    Full frame · one annotated animal per image
                  </option>
                  <option value="reviewed_box">
                    Reviewed animal boxes · conditional localization
                  </option>
                </select>
              </label>
              {instanceMode === "reviewed_box" && (
                <p>
                  Each animal receives a separate crop. This comparison cannot
                  qualify full-frame checkpoint activation.
                </p>
              )}
              <details>
                <summary>Advanced training and evaluation settings</summary>
                <label>
                  Batch size
                  <input
                    type="number"
                    min={1}
                    step={1}
                    placeholder="Checkpoint or provider setting"
                    value={batch ?? ""}
                    onChange={(event) =>
                      setBatchOverride(
                        event.target.value === ""
                          ? null
                          : event.target.valueAsNumber,
                      )
                    }
                  />
                </label>
                <label>
                  Minimum matched-visible coverage
                  <input
                    type="number"
                    min="0.8"
                    max="1"
                    step="0.01"
                    value={minimumCoverage}
                    onChange={(e) => setMinimumCoverage(e.target.valueAsNumber)}
                  />
                </label>
                <label>
                  Minimum PCK at 0.1
                  <input
                    type="number"
                    min="0.5"
                    max="1"
                    step="0.01"
                    value={minimumPck}
                    onChange={(e) => setMinimumPck(e.target.valueAsNumber)}
                  />
                </label>
              </details>
              <button
                disabled={
                  pending ||
                  !validation ||
                  !evaluation ||
                  !Number.isInteger(epochs) ||
                  epochs < 1 ||
                  (batch !== null && (!Number.isInteger(batch) || batch < 1)) ||
                  !(
                    minimumCoverage >= 0.8 &&
                    minimumCoverage <= 1 &&
                    minimumPck >= 0.5 &&
                    minimumPck <= 1
                  )
                }
                onClick={() =>
                  advance.mutate({
                    step: "training",
                    payload: {
                      training_dataset_id: dataset.id,
                      validation_dataset_id: validation,
                      evaluation_dataset_id: evaluation,
                      seed_model_id: selectedSeed || null,
                      device,
                      training_config:
                        batch === null ? { epochs } : { epochs, batch },
                      evaluation_instance_mode: instanceMode,
                      promotion_criteria: {
                        minimum_localization_coverage: minimumCoverage,
                        minimum_pck_at_point_one: minimumPck,
                      },
                    },
                  })
                }
              >
                Queue native training
              </button>
            </>
          )}
          {state?.training_job_id && (
            <p>
              Training {state.training_status} · {state.training_job_id}
            </p>
          )}
          {trainingActive &&
            inspectedJob.data &&
            inspectedJob.data.progress_total > 0 && (
              <p>
                Epochs completed {inspectedJob.data.progress_current} of{" "}
                {inspectedJob.data.progress_total}{" "}
                <progress
                  aria-label="Native training progress"
                  value={inspectedJob.data.progress_current}
                  max={inspectedJob.data.progress_total}
                />
              </p>
            )}
          {runId && bestIndex >= 0 && (
            <a href={trainingArtifactUrl(runId, bestIndex)} download="best.pt">
              Download native ReefPose checkpoint
            </a>
          )}
          {state?.training_status === "succeeded" &&
            !state.comparison_job_id && (
              <button
                disabled={pending}
                onClick={() => advance.mutate({ step: "comparison" })}
              >
                Register and compare on held-out truth
              </button>
            )}
          {state?.comparison_job_id && (
            <p>
              Comparison {state.comparison_status} · {state.comparison_job_id}
            </p>
          )}
          {state?.report && (
            <>
              <table>
                <caption>Held-out localization</caption>
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Matched / visible</th>
                    <th>Mean error (px)</th>
                    <th>NME</th>
                    <th>PCK @ 0.1</th>
                  </tr>
                </thead>
                <tbody>
                  {state.report.models.map((m) => (
                    <tr key={m.model_id}>
                      <td>{m.display_name}</td>
                      <td>
                        {m.metrics.matched_visible_count} /{" "}
                        {m.metrics.visible_reference_count}
                      </td>
                      <td>
                        {m.metrics.mean_euclidean_error?.toFixed(2) ??
                          "Unavailable"}
                      </td>
                      <td>{m.metrics.nme?.toFixed(3) ?? "Unavailable"}</td>
                      <td>
                        {m.metrics.pck["0.1"]?.toFixed(3) ?? "Unavailable"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p>
                Mean error measures the distance between matched landmarks in
                source pixels. NME divides error by the reference length. PCK at
                0.1 uses a tolerance of one tenth of that length. Read these
                values alongside matched and visible counts.
              </p>
              <p>
                Identity performance requires reviewed tracking references. This
                comparison measures keypoint localization and visibility.
              </p>
              {state.report.warnings.map((w) => (
                <p key={w}>{w}</p>
              ))}
              {state.report.exclusions.length > 0 && (
                <p>
                  {state.report.exclusions.length} model exclusions. Resolve the
                  exclusions before activation.
                </p>
              )}
              {state.promotion_gate && (
                <p>
                  Promotion criteria{" "}
                  {state.promotion_gate.eligible ? "met" : "failed"}.{" "}
                  {state.promotion_gate.blockers.join(". ")}
                </p>
              )}
              <p>Active checkpoint {state.active_model_id ?? "None"}</p>
              {state.decisions.map((d) => (
                <p key={d.id}>
                  {d.action} · {d.reviewed_by} · {d.reason}
                </p>
              ))}
              {state.decisions.length > 0 && onNext && (
                <button type="button" onClick={onNext}>
                  Set up next pose acquisition
                </button>
              )}
              {(!state.decisions.length ||
                (state.decisions.at(-1)?.action === "activate" &&
                  state.active_model_id === state.candidate_model_id)) && (
                <>
                  <label>
                    Researcher
                    <input
                      value={reviewer}
                      onChange={(e) => setReviewer(e.target.value)}
                    />
                  </label>
                  <label>
                    Decision reason
                    <input
                      value={reason}
                      onChange={(e) => setReason(e.target.value)}
                    />
                  </label>
                  {!state.decisions.length ? (
                    <>
                      <button
                        disabled={
                          busyDecision || !state.promotion_gate?.eligible
                        }
                        onClick={() => decision("activate")}
                      >
                        Activate candidate
                      </button>
                      <button
                        disabled={busyDecision}
                        onClick={() => decision("retain")}
                      >
                        Retain current model
                      </button>
                    </>
                  ) : (
                    <button
                      disabled={busyDecision}
                      onClick={() => decision("rollback")}
                    >
                      Roll back this activation
                    </button>
                  )}
                </>
              )}
            </>
          )}
        </div>
      )}
    </details>
  );
}
