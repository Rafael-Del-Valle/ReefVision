import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  getJob,
  getTrainingRuns,
  registerModelFromRun,
  type ModelRegistration,
  type Project,
} from "../../api/client";
import { GuidedStages } from "./GuidedStages";
import { useActionConfirmation } from "../../components/ui/ActionConfirmation";
import {
  request,
  type ActiveLearningRoundRecord,
  type ActiveLearningFeedback,
  type GuidedContext,
  type GuidedDecision,
  type GuidedProgress,
} from "./activeLearningApi";

function post<T>(path: string, body?: object) {
  return request<T>(path, {
    method: "POST",
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
}

export function GuidedRoundPanel({
  round,
  project,
  models,
  feedback,
  poolName,
  onOpenPredictionWorkspace,
  onReview,
  onOpenTrainingDraft,
  onNext,
}: {
  round: ActiveLearningRoundRecord;
  project: Project;
  models: ModelRegistration[];
  feedback?: ActiveLearningFeedback;
  onReview?: () => void;
  poolName?: string;
  onOpenPredictionWorkspace?: (modelId?: string) => void;
  onOpenTrainingDraft?: (draft: string) => void;
  onNext: (ctx: GuidedContext) => void;
}) {
  const client = useQueryClient();
  const { confirm, confirmationDialog } = useActionConfirmation();
  const guide = round.strategy_config_json.guided!;
  const prepared = round.feedback_summary_json.guided_training;
  const decision = round.feedback_summary_json.guided_decisions?.at(-1);
  const root = `/active-learning-rounds/${encodeURIComponent(round.id)}`;
  const study = `/projects/${encodeURIComponent(project.id)}/learning`;
  const segment = guide.task === "segment";
  const incumbent = models.find((m) => m.id === guide.incumbent_model_id);
  const unknownExposure =
    incumbent &&
    typeof incumbent.metadata_json.source_training_run_id !== "string";
  const [reviewer, setReviewer] = useState("");
  const [reason, setReason] = useState("");
  const [selectedEval, setSelectedEval] = useState("");
  const [selectedRun, setSelectedRun] = useState("");
  const [minImages, setMinImages] = useState(3);
  const [minObjects, setMinObjects] = useState(segment ? 2 : 5);
  const [minAp, setMinAp] = useState(0.5);
  const [minGain, setMinGain] = useState(segment ? 0 : 0.01);
  const [diagnostic, setDiagnostic] = useState(false);
  async function refresh() {
    await Promise.all([
      client.invalidateQueries({
        queryKey: ["active-learning-rounds", project.id],
      }),
      client.invalidateQueries({ queryKey: ["guided-history", round.id] }),
      client.invalidateQueries({ queryKey: ["training_runs", project.id] }),
      client.invalidateQueries({ queryKey: ["dataset_versions", project.id] }),
      client.invalidateQueries({ queryKey: ["models", project.id] }),
    ]);
  }
  const prepare = useMutation({
    mutationFn: () => post(root + "/prepare-training"),
    onSuccess: refresh,
  });
  const history = useQuery({
    queryKey: ["guided-history", round.id],
    queryFn: ({ signal }) =>
      request<GuidedProgress>(root + "/guided-progress", { signal }),
    enabled: !!prepared,
  });
  const runs = useQuery({
    queryKey: ["training_runs", project.id, "guided"],
    queryFn: ({ signal }) => getTrainingRuns(project.id, signal),
    enabled: !!prepared,
    refetchInterval: 3000,
  });
  const attempts = (runs.data ?? []).filter(
    (r) =>
      r.draft_id === prepared?.training_draft_id &&
      r.dataset_version_id === prepared?.training_dataset_version_id &&
      r.initial_checkpoint_model_id === guide.incumbent_model_id,
  );
  const run = attempts.find((r) => r.id === selectedRun) ?? attempts[0];
  const candidate = run?.registered_model_id;
  const register = useMutation({
    mutationFn: () =>
      registerModelFromRun(project.id, { training_run_id: run!.id }),
    onSuccess: refresh,
  });
  const compare = useMutation({
    mutationFn: () => {
      const common = {
        dataset_version_id: prepared!.training_dataset_version_id,
        candidate_model_id: candidate,
        incumbent_model_id: guide.incumbent_model_id,
        split: "validation",
        external_incumbent_diagnostic: !!unknownExposure && diagnostic,
        minimum_images: minImages,
      };
      return segment
        ? post<{ id: string }>(study + "/segmentation/queue", {
            ...common,
            minimum_masks: minObjects,
            minimum_mask_map50: minAp,
            minimum_gain: minGain,
          })
        : post<{ id: string }>(study + "/evaluations", {
            ...common,
            minimum_objects_per_class: minObjects,
            minimum_ap50: minAp,
            minimum_ap50_gain: minGain,
          });
    },
    onSuccess: async (data) => {
      setSelectedEval(data.id);
      await refresh();
    },
  });
  const evaluationId = selectedEval || history.data?.evaluation_ids[0] || "";
  const evaluation = useQuery({
    queryKey: ["guided-validation", project.id, evaluationId],
    enabled: !!evaluationId,
    queryFn: async ({ signal }) => {
      const job = await getJob(evaluationId, signal);
      if (
        job.project_id !== project.id ||
        job.request_json.dataset_version_id !==
          prepared?.training_dataset_version_id ||
        job.request_json.incumbent_model_id !== guide.incumbent_model_id
      )
        throw new Error("Comparison belongs to a different study.");
      if (job.status !== "waiting") return job;
      if (segment)
        return post<typeof job>(
          study + `/segmentation/queue/${evaluationId}/finalize`,
        );
      await request(study + `/evaluations/${evaluationId}`, { signal });
      return getJob(evaluationId, signal);
    },
    refetchInterval: (q) => (q.state.data?.status === "waiting" ? 2000 : false),
  });
  const job = evaluation.data;
  const evaluatedCandidate = String(job?.request_json.candidate_model_id ?? "");
  const eligible =
    job?.status === "completed" && job.result_json?.promotion_eligible === true;
  const active = models.find(
    (m) =>
      m.task === guide.task && m.metadata_json.active_for_predictions === true,
  );
  const deployment = history.data?.deployment_ids[evaluationId];
  const maskPreviouslyDeployed = segment && !!deployment;
  const canPromote =
    eligible && !maskPreviouslyDeployed && active?.id !== evaluatedCandidate;
  const actorReady = !!reviewer.trim() && !!reason.trim();
  const deploy = useMutation({
    mutationFn: (action: "promote" | "rollback") => {
      const path =
        study +
        (segment ? "/segmentation" : "") +
        (action === "promote"
          ? `/evaluations/${evaluationId}/promote`
          : `/deployments/${deployment}/rollback`);
      return post(
        path,
        segment
          ? {
              approved_by: reviewer.trim(),
              reason: reason.trim(),
              expected_active_model_id: active?.id ?? null,
            }
          : undefined,
      );
    },
    onSuccess: refresh,
  });
  const decide = useMutation({
    mutationFn: (model: string) =>
      post(root + "/decision", {
        model_id: model,
        reviewer: reviewer.trim(),
        reason: reason.trim(),
        evaluation_id:
          job && ["completed", "failed", "cancelled"].includes(job.status)
            ? job.id
            : null,
      } satisfies GuidedDecision),
    onSuccess: refresh,
  });
  const error =
    prepare.error ||
    runs.error ||
    register.error ||
    compare.error ||
    history.error ||
    evaluation.error ||
    deploy.error ||
    decide.error;
  const metrics = (role: string) => {
    const m = job?.result_json?.[role + "_metrics"] as Record<
      string,
      unknown
    > | null;
    if (!m) return null;
    return (
      <dl className="metric-list">
        {[
          [
            segment ? "Mask AP50" : "Box AP50",
            segment ? "mask_map50" : "map50",
          ],
          ["Precision", "precision"],
          ["Recall", "recall"],
          ["Mean absolute count error", "mean_absolute_count_error"],
          ...(segment ? [["Matched mask IoU", "mean_matched_mask_iou"]] : []),
        ].map(([label, key]) => (
          <div key={key}>
            <dt>{label}</dt>
            <dd>
              {typeof m[key] === "number" ? m[key].toFixed(3) : "Unavailable"}
            </dd>
          </div>
        ))}
      </dl>
    );
  };
  const reviewed = feedback?.reviewed_completed_image_count;
  const remaining =
    feedback && typeof reviewed === "number"
      ? feedback.pending_count +
        feedback.in_progress_count +
        feedback.completed_count -
        reviewed
      : null;
  const stage = decision
    ? 10
    : job && ["completed", "failed", "cancelled"].includes(job.status)
      ? 9
      : candidate || evaluationId
        ? 8
        : prepared
          ? 7
          : round.status === "complete" || remaining === 0
            ? 6
            : 5;
  return (
    <section className="panel-card" aria-label="Guided model learning">
      <h4>{segment ? "Instance segmentation" : "Detection"} study</h4>
      <GuidedStages
        title={round.name}
        current={stage}
        details={[
          {
            text: incumbent?.display_name ?? guide.incumbent_model_id,
            target: "study-provenance",
            actionLabel: "Inspect checkpoint",
          },
          {
            text:
              poolName ??
              (round.dataset_version_id || "Project state at acquisition"),
            target: "study-selection",
            actionLabel: "Inspect membership",
          },
          {
            text:
              round.strategy.replaceAll("_", " ") +
              " · " +
              round.selected_count +
              " selected of a requested " +
              round.requested_size,
            target: "study-selection",
          },
          {
            text: round.model_ids_json.length
              ? "Selection required existing proposals from the chosen model."
              : "This roster allowed images without proposals for manual omission review.",
            action:
              onOpenPredictionWorkspace &&
              (() => onOpenPredictionWorkspace(guide.incumbent_model_id)),
            actionLabel: "Open Gallery predictions",
          },
          {
            text: feedback
              ? feedback.completed_count +
                " queue items completed · " +
                feedback.skipped_count +
                " skipped. " +
                (typeof reviewed === "number"
                  ? reviewed + " completed images have verified review."
                  : "A separate verified review count was not recorded.")
              : "Loading queue counts.",
            action: onReview,
            target: onReview ? undefined : "study-queue",
            actionLabel: "Review selected images",
          },
          {
            text: prepared
              ? "The training dataset and its manifest are frozen."
              : "Complete the review queue and freeze verified additions before preparing the merged training dataset.",
            target:
              round.status === "complete" ? "study-training" : "study-queue",
          },
          {
            text: run
              ? run.run_name +
                " · " +
                run.status +
                " · epoch " +
                run.progress_epoch +
                "/" +
                run.progress_total_epochs
              : "Prepare a successor draft from the frozen parent and reviewed additions.",
            target: prepared ? "study-training" : undefined,
          },
          {
            text: job
              ? "Frozen validation comparison · " + job.status
              : "Register the trained checkpoint, then predeclare comparison thresholds.",
            target: candidate ? "study-evaluation" : undefined,
          },
          {
            text:
              job?.status === "completed"
                ? eligible
                  ? "The measured promotion criteria passed. Researcher approval is required."
                  : "The measured criteria did not qualify this candidate for promotion. Inspect blockers or retain the incumbent."
                : "A successful eligible comparison permits promotion. The incumbent may be retained with a recorded reason.",
            target: prepared ? "study-decision" : undefined,
          },
          {
            text: decision
              ? "Recorded choice by " +
                decision.reviewer +
                " · " +
                decision.reason
              : "Record a checkpoint choice before starting the next round.",
            target: decision ? "study-next" : undefined,
          },
        ]}
      >
        <div className="rv-study-meta">
          <span>
            {incumbent?.display_name ?? guide.incumbent_model_id} ·{" "}
            {poolName ?? (round.dataset_version_id || "Project pool")}
          </span>
          <span>
            {round.selected_count} selected
            {typeof reviewed === "number" ? " · " + reviewed + " reviewed" : ""}
            {remaining !== null ? " · " + remaining + " remaining" : ""}
          </span>
        </div>
      </GuidedStages>
      <details id="study-provenance" tabIndex={-1}>
        <summary>Checkpoint and dataset provenance</summary>
        <dl className="metric-list">
          <div>
            <dt>Incumbent</dt>
            <dd>{incumbent?.display_name ?? guide.incumbent_model_id}</dd>
          </div>
          <div>
            <dt>Parent dataset</dt>
            <dd>
              <code>{guide.training_parent_version_id}</code>
            </dd>
          </div>
          {incumbent && (
            <div>
              <dt>Checkpoint SHA-256</dt>
              <dd>
                <code>{incumbent.sha256}</code>
              </dd>
            </div>
          )}
          {guide.previous_round_id && (
            <div>
              <dt>Previous round</dt>
              <dd>{guide.previous_round_id}</dd>
            </div>
          )}
        </dl>
      </details>
      {!prepared ? (
        <>
          <p>
            Complete the review queue to add its verified images to the frozen
            training study.
          </p>
          <button
            type="button"
            disabled={round.status !== "complete" || prepare.isPending}
            id="study-training"
            onClick={() => prepare.mutate()}
          >
            Prepare successor training
          </button>
        </>
      ) : (
        <>
          <p>
            Training dataset <code>{prepared.training_dataset_version_id}</code>
            <br />
            Manifest SHA-256 <code>{prepared.training_manifest_sha256}</code>
          </p>
          <button
            type="button"
            id="study-training"
            disabled={!onOpenTrainingDraft}
            onClick={() => onOpenTrainingDraft?.(prepared.training_draft_id)}
          >
            Open successor training draft
          </button>
          <p>
            Set the training budget and start the run in Training. Return here
            to compare its registered checkpoint.
          </p>
          {attempts.length > 0 && (
            <label>
              Training run
              <select
                value={run?.id ?? ""}
                onChange={(e) => setSelectedRun(e.target.value)}
              >
                {attempts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.run_name} · {a.status}
                  </option>
                ))}
              </select>
            </label>
          )}
          {run && (
            <p>
              Training {run.status} · {run.stage} · epoch {run.progress_epoch}/
              {run.progress_total_epochs}
            </p>
          )}
          {segment &&
            typeof run?.metrics["metrics/mAP50-95(M)"] === "number" && (
              <p>
                Training-run validation mask AP50–95 (last reported epoch){" "}
                {run.metrics["metrics/mAP50-95(M)"].toFixed(3)}
              </p>
            )}
          {run?.status === "completed" && !candidate && (
            <button
              type="button"
              disabled={register.isPending}
              onClick={() => register.mutate()}
            >
              Register trained checkpoint
            </button>
          )}
          {candidate && (
            <fieldset id="study-evaluation" tabIndex={-1}>
              <legend>Compare checkpoints on frozen validation</legend>
              <p>
                Candidate <code>{candidate}</code>. Set acceptance thresholds
                before evaluating.
              </p>
              <label>
                Minimum validation images
                <input
                  type="number"
                  min={2}
                  value={minImages}
                  onChange={(e) => setMinImages(e.target.valueAsNumber)}
                />
              </label>
              <label>
                {segment
                  ? "Minimum verified masks"
                  : "Minimum objects per evaluated class"}
                <input
                  type="number"
                  min={2}
                  value={minObjects}
                  onChange={(e) => setMinObjects(e.target.valueAsNumber)}
                />
              </label>
              <label>
                Minimum AP50
                <input
                  type="number"
                  min={segment ? 0 : 0.1}
                  max={1}
                  step={0.01}
                  value={minAp}
                  onChange={(e) => setMinAp(e.target.valueAsNumber)}
                />
              </label>
              <label>
                Minimum AP50 gain
                <input
                  type="number"
                  min={0}
                  max={1}
                  step={0.01}
                  value={minGain}
                  onChange={(e) => setMinGain(e.target.valueAsNumber)}
                />
              </label>
              {unknownExposure && (
                <label>
                  <input
                    type="checkbox"
                    checked={diagnostic}
                    onChange={(e) => setDiagnostic(e.target.checked)}
                  />{" "}
                  Compare the imported checkpoint for diagnostic purposes. Prior
                  training exposure is unknown and promotion is blocked.
                </label>
              )}
              <button
                type="button"
                disabled={
                  compare.isPending ||
                  (!!unknownExposure && !diagnostic) ||
                  !(
                    minImages >= 2 &&
                    minObjects >= 2 &&
                    minAp >= (segment ? 0 : 0.1) &&
                    minAp <= 1 &&
                    minGain >= 0 &&
                    minGain <= 1
                  )
                }
                onClick={() => compare.mutate()}
              >
                Queue paired validation
              </button>
            </fieldset>
          )}
          {history.data?.evaluation_ids.length ? (
            <label>
              Validation comparison
              <select
                value={evaluationId}
                onChange={(e) => setSelectedEval(e.target.value)}
              >
                {history.data.evaluation_ids.map((id) => (
                  <option key={id}>{id}</option>
                ))}
              </select>
            </label>
          ) : null}
          {job && (
            <>
              <p>Validation {job.status}</p>
              {Boolean(job.result_json?.candidate_metrics) && (
                <h5>Candidate</h5>
              )}
              {metrics("candidate")}
              {Boolean(job.result_json?.incumbent_metrics) && (
                <h5>Incumbent</h5>
              )}
              {metrics("incumbent")}
              {Array.isArray(job.result_json?.blockers) &&
                job.result_json.blockers.map((b, i) => (
                  <p key={i}>{String(b)}</p>
                ))}
              {job.error_message && <p>{job.error_message}</p>}
            </>
          )}
          <fieldset id="study-decision" tabIndex={-1}>
            <legend>Researcher decision</legend>
            <label>
              Reviewer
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
            {maskPreviouslyDeployed && active?.id !== evaluatedCandidate && (
              <p>This mask comparison was previously deployed.</p>
            )}
            {canPromote && (
              <button
                type="button"
                disabled={!actorReady || deploy.isPending}
                onClick={async () => {
                  if (
                    await confirm({
                      title: "Promote evaluated checkpoint?",
                      message:
                        "This activates the candidate for project predictions.",
                      confirmLabel: "Promote checkpoint",
                    })
                  )
                    deploy.mutate("promote");
                }}
              >
                Promote candidate
              </button>
            )}
            {deployment && active?.id === evaluatedCandidate && (
              <button
                type="button"
                disabled={!actorReady || deploy.isPending}
                onClick={async () => {
                  if (
                    await confirm({
                      title: "Restore previous checkpoint?",
                      message: "This rolls back the selected deployment.",
                      confirmLabel: "Roll back deployment",
                    })
                  )
                    deploy.mutate("rollback");
                }}
              >
                Roll back deployment
              </button>
            )}
            <button
              type="button"
              disabled={
                !actorReady ||
                decide.isPending ||
                (!!active && active.id !== guide.incumbent_model_id)
              }
              onClick={() => decide.mutate(guide.incumbent_model_id)}
            >
              Retain incumbent
            </button>
            {deployment && active?.id === evaluatedCandidate && (
              <button
                type="button"
                disabled={!actorReady || decide.isPending}
                onClick={() => decide.mutate(evaluatedCandidate)}
              >
                Use promoted candidate next round
              </button>
            )}
          </fieldset>
          {decision && (
            <>
              <p>
                Decision by {decision.reviewer} ·{" "}
                {decision.action === "retain"
                  ? "Retain incumbent"
                  : "Use promoted candidate"}{" "}
                · {decision.reason}
              </p>
              <button
                type="button"
                id="study-next"
                onClick={() =>
                  onNext({
                    task: guide.task,
                    incumbent_model_id: decision.model_id,
                    training_parent_version_id:
                      prepared.training_dataset_version_id,
                    previous_round_id: round.id,
                  })
                }
              >
                Set up next acquisition round
              </button>
            </>
          )}
        </>
      )}
      {error && <p role="alert">{error.message}</p>}
      {confirmationDialog}
    </section>
  );
}
