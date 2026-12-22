import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { getDatasetVersions, getModels, type Project } from "../../api/client";
import { GuidedStages } from "./GuidedStages";
import { GuidedRoundPanel } from "./GuidedRoundPanel";
import { InteroperabilityWorkspace } from "../interoperability/InteroperabilityWorkspace";
import {
  activeLearningSelectionItems,
  completeActiveLearningRound,
  createActiveLearningRound,
  getActiveLearningFeedback,
  getActiveLearningRounds,
  type ActiveLearningStrategy,
  type GuidedContext,
} from "./activeLearningApi";

export interface AcquisitionStudyContext {
  task: "detect" | "segment";
  modelId: string | null;
  versionId: string | null;
  roundId: string | null;
}

interface ActiveLearningWorkspaceProps {
  project: Project;
  studyContext?: AcquisitionStudyContext;
  onOpenPredictionWorkspace?: (modelId?: string) => void;
  onOpenPoseWorkspace?: () => void;
  onOpenTrainingDraft?: (draftId: string) => void;
  onOpenReviewQueue?: (queueId: string, datasetVersionId?: string) => void;
}

interface StudySetup {
  name: string;
  guidedTask: "" | GuidedContext["task"];
  strategy: ActiveLearningStrategy;
  requestedSize: number;
  selectedRoundId: string;
  datasetVersionId: string;
  parentId: string;
  incumbentId: string;
  previousRoundId: string;
  requirePredictions: boolean;
  editing: boolean;
}

const strategyDescriptions: Record<ActiveLearningStrategy, string> = {
  group_diversity:
    "Picks one image from each documented group before a second image from any group. Within groups, more uncertain images rank first.",
  hybrid:
    "Balances uncertainty, model disagreement, rare-class presence, quality-control risk, and review state.",
  uncertainty:
    "Prioritizes images whose model proposals have low confidence or disagreement and therefore need human review.",
  rare_class:
    "Raises images containing classes that are underrepresented in the current reviewed annotation pool.",
  quality:
    "Prioritizes unresolved quality-control issues, incomplete provenance, disagreement, and other review risks.",
};

export function ActiveLearningWorkspace({
  project,
  studyContext,
  onOpenReviewQueue,
  onOpenPredictionWorkspace,
  onOpenPoseWorkspace,
  onOpenTrainingDraft,
}: ActiveLearningWorkspaceProps) {
  const queryClient = useQueryClient();
  const cacheKey = ["active-learning-navigation", project.id];
  const [saved] = useState(() =>
    queryClient.getQueryData<StudySetup>(cacheKey),
  );
  const [name, setName] = useState(saved?.name ?? "Active learning round");
  const [strategy, setStrategy] = useState<ActiveLearningStrategy>(
    saved?.strategy ?? "hybrid",
  );
  const [requestedSize, setRequestedSize] = useState(
    saved?.requestedSize ?? 50,
  );
  const [selectedRoundId, setSelectedRoundId] = useState(
    studyContext?.roundId ?? saved?.selectedRoundId ?? "",
  );
  const [datasetVersionId, setDatasetVersionId] = useState(
    saved?.datasetVersionId ?? "",
  );
  const [guidedTask, setGuidedTask] = useState<"" | GuidedContext["task"]>(
    studyContext?.task ?? saved?.guidedTask ?? "",
  );
  const [parentId, setParentId] = useState(
    studyContext?.versionId ?? saved?.parentId ?? "",
  );
  const [incumbentId, setIncumbentId] = useState(
    studyContext?.modelId ?? saved?.incumbentId ?? "",
  );
  const [previousRoundId, setPreviousRoundId] = useState(
    saved?.previousRoundId ?? "",
  );
  const [requirePredictions, setRequirePredictions] = useState(
    saved?.requirePredictions ?? true,
  );
  const [editing, setEditing] = useState(
    studyContext ? !studyContext.roundId : (saved?.editing ?? false),
  );
  function rememberStudy() {
    queryClient.setQueryData<StudySetup>(cacheKey, {
      name,
      strategy,
      requestedSize,
      selectedRoundId,
      datasetVersionId,
      guidedTask,
      parentId,
      incumbentId,
      previousRoundId,
      requirePredictions,
      editing,
    });
  }
  function openPredictionWorkspace(model?: string) {
    rememberStudy();
    onOpenPredictionWorkspace?.(model);
  }
  const [selectedModelIds, setSelectedModelIds] = useState<string[]>([]);

  const roundsQuery = useQuery({
    queryKey: ["active-learning-rounds", project.id],
    queryFn: ({ signal }) => getActiveLearningRounds(project.id, signal),
  });
  const datasetVersionsQuery = useQuery({
    queryKey: ["dataset_versions", project.id],
    queryFn: ({ signal }) => getDatasetVersions(project.id, signal),
  });
  const modelsQuery = useQuery({
    queryKey: ["models", project.id, "active-learning"],
    queryFn: ({ signal }) => getModels(project.id, undefined, signal),
  });
  const selectedRound = roundsQuery.data?.find(
    (round) => round.id === selectedRoundId,
  );
  const showStudy =
    !editing && Boolean(selectedRound?.strategy_config_json.guided);
  const selectionItems = useMemo(
    () => activeLearningSelectionItems(selectedRound),
    [selectedRound],
  );
  const [rosterPage, setRosterPage] = useState({ round: "", page: 0 });
  const pageSize = 20;
  const lastPage = Math.max(0, Math.ceil(selectionItems.length / pageSize) - 1);
  const page =
    rosterPage.round === selectedRoundId
      ? Math.min(rosterPage.page, lastPage)
      : 0;
  const pageStart = page * pageSize;
  const feedbackQuery = useQuery({
    queryKey: ["active-learning-feedback", selectedRoundId],
    queryFn: ({ signal }) => getActiveLearningFeedback(selectedRoundId, signal),
    enabled: Boolean(selectedRoundId),
    refetchInterval: selectedRound?.status === "complete" ? false : 3000,
  });

  useEffect(() => {
    if (!studyContext && !selectedRoundId && roundsQuery.data?.[0]) {
      setSelectedRoundId(roundsQuery.data[0].id);
    }
  }, [roundsQuery.data, selectedRoundId, studyContext]);

  const createMutation = useMutation({
    mutationFn: () =>
      createActiveLearningRound(project.id, {
        name,
        dataset_version_id: datasetVersionId || null,
        strategy,
        requested_size: requestedSize,
        model_ids: guidedTask
          ? requirePredictions
            ? [incumbentId]
            : []
          : selectedModelIds,
        ...(guidedTask
          ? {
              guided: {
                task: guidedTask,
                training_parent_version_id: parentId,
                incumbent_model_id: incumbentId,
                previous_round_id: previousRoundId || null,
              },
            }
          : {}),
      }),
    onSuccess: async (round) => {
      setEditing(false);
      setSelectedRoundId(round.id);
      await queryClient.invalidateQueries({
        queryKey: ["active-learning-rounds", project.id],
      });
    },
  });
  const completeMutation = useMutation({
    mutationFn: () => completeActiveLearningRound(selectedRoundId),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: ["active-learning-rounds", project.id],
        }),
        queryClient.invalidateQueries({
          queryKey: ["active-learning-feedback", selectedRoundId],
        }),
        queryClient.invalidateQueries({
          queryKey: ["dataset_versions", project.id],
        }),
      ]);
    },
  });

  function chooseStudy(task: typeof guidedTask) {
    setEditing(true);
    setGuidedTask(task);
    setIncumbentId("");
    setPreviousRoundId("");
  }

  function toggleModel(modelId: string) {
    setSelectedModelIds((current) =>
      current.includes(modelId)
        ? current.filter((item) => item !== modelId)
        : [...current, modelId],
    );
  }

  return (
    <section
      className="feature-workspace"
      data-testid="active-learning-workspace"
    >
      <div className="section-heading">
        <div>
          <p className="eyebrow">Research workflow</p>
          <h3>Active learning</h3>
          <p>
            Freeze an explainable acquisition batch, review it through the
            existing queue, and turn verified human feedback into the next
            immutable dataset version.
          </p>
        </div>
      </div>

      <div className="workspace-actions">
        <label>
          Current round
          <select
            aria-label="Current acquisition round"
            value={selectedRoundId}
            onChange={(event) => {
              setSelectedRoundId(event.target.value);
              setEditing(false);
            }}
          >
            <option value="">Select a round</option>
            {roundsQuery.data?.map((round) => (
              <option key={round.id} value={round.id}>
                {round.name} · {round.strategy} · {round.status}
              </option>
            ))}
          </select>
        </label>
        {selectedRound?.strategy_config_json.guided && (
          <button
            className="secondary"
            type="button"
            onClick={() => setEditing(!editing)}
          >
            {editing ? "View selected study" : "Set up an acquisition round"}
          </button>
        )}
        {!showStudy && (
          <>
            <button
              type="button"
              className="secondary"
              aria-pressed={guidedTask === "detect"}
              onClick={() => chooseStudy("detect")}
            >
              Guided detection study
            </button>
            <button
              type="button"
              className="secondary"
              aria-pressed={guidedTask === "segment"}
              onClick={() => chooseStudy("segment")}
            >
              Guided mask study
            </button>
          </>
        )}
        {onOpenPoseWorkspace && (
          <button
            className="secondary"
            type="button"
            onClick={onOpenPoseWorkspace}
          >
            Open guided ReefPose study
          </button>
        )}
      </div>
      {showStudy && selectedRound && (
        <GuidedRoundPanel
          key={selectedRound.id}
          round={selectedRound}
          project={project}
          models={modelsQuery.data ?? []}
          feedback={feedbackQuery.data}
          poolName={
            datasetVersionsQuery.data?.find(
              (v) => v.id === selectedRound.dataset_version_id,
            )?.name
          }
          onOpenPredictionWorkspace={
            onOpenPredictionWorkspace && openPredictionWorkspace
          }
          onOpenTrainingDraft={
            onOpenTrainingDraft &&
            ((draft) => {
              rememberStudy();
              onOpenTrainingDraft(draft);
            })
          }
          onReview={
            onOpenReviewQueue &&
            (() => {
              rememberStudy();
              onOpenReviewQueue(
                selectedRound.review_queue_id,
                selectedRound.dataset_version_id ?? undefined,
              );
            })
          }
          onNext={(context) => {
            setEditing(true);
            setGuidedTask(context.task);
            setIncumbentId(context.incumbent_model_id);
            setParentId(context.training_parent_version_id);
            setPreviousRoundId(selectedRound.id);
            setDatasetVersionId(selectedRound.dataset_version_id ?? "");
            setName("Next acquisition round");
            requestAnimationFrame(() =>
              document
                .querySelector<HTMLSelectElement>(
                  '[aria-label="Acquisition workflow"]',
                )
                ?.focus(),
            );
          }}
        />
      )}

      {!showStudy && guidedTask && (
        <GuidedStages
          key={guidedTask + previousRoundId}
          title={
            guidedTask === "segment"
              ? "Set up a mask study"
              : "Set up a detection study"
          }
          current={!incumbentId ? 1 : !parentId ? 2 : 3}
          details={[
            {
              text: "Choose the registered incumbent that will score this pool.",
              target: "study-model",
            },
            {
              text: "Choose a frozen training parent and the source pool. Project state is available when a separate frozen pool is unnecessary.",
              target: "study-parent",
            },
            {
              text: "Set the review budget and acquisition strategy, then create the queue.",
              target: "study-strategy",
            },
            {
              text: "Select only acquisition images in Gallery and run the incumbent. Manual omission review can include images with zero proposals.",
              action:
                onOpenPredictionWorkspace &&
                (() => openPredictionWorkspace(incumbentId || undefined)),
              actionLabel: "Open Gallery predictions",
            },
            {
              text: "Open a created queue to accept, correct or reject proposals and verify each completed image.",
            },
            {
              text: "Close the queue to freeze verified additions. Prepare training to merge them with the immutable parent.",
            },
            {
              text: "Start the generated successor draft in Training and register its resulting checkpoint.",
            },
            {
              text: "Compare the registered candidate and incumbent on the same frozen validation split.",
            },
            {
              text: "Inspect the comparison gates. Record a researcher decision to retain or promote.",
            },
            {
              text: "The recorded choice and frozen training dataset initialize the next round.",
            },
          ]}
        />
      )}
      <div className="feature-grid">
        {!showStudy && (
          <form
            className="panel-card"
            onSubmit={(event) => {
              event.preventDefault();
              createMutation.mutate();
            }}
          >
            <h4>Create acquisition round</h4>
            <label>
              Workflow
              <select
                aria-label="Acquisition workflow"
                value={guidedTask}
                onChange={(event) => {
                  chooseStudy(event.target.value as typeof guidedTask);
                }}
              >
                <option value="">Review and snapshot</option>
                <option value="detect">Guided detection</option>
                <option value="segment">Guided instance segmentation</option>
              </select>
            </label>
            {guidedTask && (
              <>
                <label>
                  Frozen training parent
                  <select
                    id="study-parent"
                    required
                    value={parentId}
                    onChange={(event) => {
                      setParentId(event.target.value);
                      setPreviousRoundId("");
                    }}
                  >
                    <option value="">Choose the existing study</option>
                    {datasetVersionsQuery.data
                      ?.filter((v) => v.status === "complete")
                      .map((v) => (
                        <option key={v.id} value={v.id}>
                          v{v.version_number} · {v.name}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  Incumbent checkpoint
                  <select
                    id="study-model"
                    required
                    value={incumbentId}
                    onChange={(event) => {
                      setIncumbentId(event.target.value);
                      setPreviousRoundId("");
                    }}
                  >
                    <option value="">Choose a registered checkpoint</option>
                    {modelsQuery.data
                      ?.filter(
                        (m) =>
                          m.provider_name === "ultralytics" &&
                          m.task === guidedTask &&
                          m.purpose ===
                            (guidedTask === "detect"
                              ? "detector"
                              : "segmenter"),
                      )
                      .map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.display_name} · {m.sha256.slice(0, 12)}
                        </option>
                      ))}
                  </select>
                </label>
                <label>
                  <input
                    type="checkbox"
                    checked={requirePredictions}
                    onChange={(event) =>
                      setRequirePredictions(event.target.checked)
                    }
                  />{" "}
                  Require proposals from the incumbent
                </label>
                <p className="annotation-helper">
                  Run the incumbent on your acquisition pool in Gallery before
                  ranking by its predictions. Clear the requirement to include
                  fields with no detections for manual review. Guided rounds
                  exclude images already assigned to training in any frozen
                  project dataset.
                </p>
                {onOpenPredictionWorkspace && (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() =>
                      openPredictionWorkspace(incumbentId || undefined)
                    }
                  >
                    Choose acquisition images in Gallery
                  </button>
                )}
                {previousRoundId && <p>Continuing round {previousRoundId}</p>}
              </>
            )}
            <label>
              Round name
              <input
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            </label>
            <label>
              Input dataset
              <select
                value={datasetVersionId}
                onChange={(event) => setDatasetVersionId(event.target.value)}
              >
                <option value="">Current project state</option>
                {(datasetVersionsQuery.data ?? [])
                  .filter((version) => version.status === "complete")
                  .map((version) => (
                    <option key={version.id} value={version.id}>
                      v{version.version_number} · {version.name}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Strategy
              <select
                id="study-strategy"
                value={strategy}
                onChange={(event) =>
                  setStrategy(event.target.value as ActiveLearningStrategy)
                }
              >
                <option value="hybrid">Hybrid</option>
                <option value="uncertainty">Uncertainty</option>
                <option value="rare_class">Rare class</option>
                <option value="group_diversity">Group diversity</option>
                <option value="quality">Quality risk</option>
              </select>
            </label>
            <p className="annotation-helper">
              Images previously assigned to validation or test in this project,
              their matching source files, and their related groups stay out of
              acquisition and feedback datasets.
            </p>
            {datasetVersionId && !guidedTask && (
              <p className="annotation-helper">
                The round ranks training and unassigned images in this snapshot
                using current model proposals. Validation and test images are
                reserved for evaluation.
              </p>
            )}
            <p className="annotation-helper">
              {strategyDescriptions[strategy]}
            </p>
            <label>
              Review budget
              <input
                type="number"
                min={1}
                max={5000}
                value={requestedSize}
                onChange={(event) =>
                  setRequestedSize(Number(event.target.value))
                }
              />
            </label>
            {!guidedTask && (
              <fieldset>
                <legend>Model filter</legend>
                <p className="annotation-helper">
                  Leave every model unchecked to use all available model
                  signals.
                </p>
                {(modelsQuery.data ?? []).length === 0 ? (
                  <p className="annotation-helper">
                    No registered models are available.
                  </p>
                ) : (
                  (modelsQuery.data ?? []).map((model) => (
                    <label key={model.id}>
                      <input
                        type="checkbox"
                        checked={selectedModelIds.includes(model.id)}
                        onChange={() => toggleModel(model.id)}
                      />{" "}
                      {model.display_name} · {model.task}
                    </label>
                  ))
                )}
              </fieldset>
            )}
            <button
              type="submit"
              disabled={
                createMutation.isPending ||
                !name.trim() ||
                Boolean(guidedTask && (!incumbentId || !parentId))
              }
            >
              {createMutation.isPending ? "Creating..." : "Create round"}
            </button>
            {createMutation.error && (
              <p className="form-error">{createMutation.error.message}</p>
            )}
          </form>
        )}

        <div className="panel-card">
          <h4>Review queue</h4>
          {selectedRound && (
            <>
              <dl className="metric-list">
                <div>
                  <dt>Selected</dt>
                  <dd>{selectedRound.selected_count}</dd>
                </div>
                <div>
                  <dt>Input dataset</dt>
                  <dd>
                    {selectedRound.dataset_version_id ? (
                      <code>
                        {selectedRound.dataset_version_id.slice(0, 12)}
                      </code>
                    ) : (
                      "Current project"
                    )}
                  </dd>
                </div>
                <div>
                  <dt>Models</dt>
                  <dd>
                    {selectedRound.model_ids_json.length > 0
                      ? selectedRound.model_ids_json.length
                      : "All"}
                  </dd>
                </div>
                <div>
                  <dt>Review queue</dt>
                  <dd>
                    <code>{selectedRound.review_queue_id.slice(0, 12)}</code>
                  </dd>
                </div>
                <div>
                  <dt>Manifest</dt>
                  <dd>
                    <code>{selectedRound.selection_sha256.slice(0, 12)}</code>
                  </dd>
                </div>
              </dl>
              <p className="annotation-helper">
                Completing the round creates a new reviewed dataset snapshot.
                Queue items marked completed must also be marked Reviewed in the
                annotation workspace; skipped items do not enter the feedback
                requirement.
              </p>
            </>
          )}
          <div className="button-row" id="study-queue" tabIndex={-1}>
            <button
              type="button"
              className="secondary"
              disabled={!selectedRound || !onOpenReviewQueue}
              onClick={() => {
                rememberStudy();
                if (selectedRound)
                  onOpenReviewQueue?.(
                    selectedRound.review_queue_id,
                    selectedRound.dataset_version_id ?? undefined,
                  );
              }}
            >
              Open Review Queue
            </button>
            <button
              type="button"
              onClick={() => completeMutation.mutate()}
              disabled={
                !selectedRoundId || selectedRound?.status === "complete"
              }
            >
              Complete round + snapshot feedback
            </button>
          </div>
          {completeMutation.error && (
            <p className="form-error">{completeMutation.error.message}</p>
          )}
        </div>

        <div className="panel-card">
          <h4 id="study-selection" tabIndex={-1}>
            Why these images?
          </h4>
          {selectionItems.length > 0 ? (
            <div className="annotation-selection-list">
              {selectionItems
                .slice(pageStart, pageStart + pageSize)
                .map((item, index) => (
                  <div
                    key={item.queue_item_id}
                    className="annotation-selection-row"
                  >
                    <div>
                      <strong>#{pageStart + index + 1}</strong>
                      <p className="annotation-helper">
                        {item.reason_summary ||
                          "Selected by the active-learning score."}
                      </p>
                      <small>Image {item.image_id.slice(0, 12)}</small>
                    </div>
                    <span>{item.score.toFixed(3)}</span>
                  </div>
                ))}
              {lastPage > 0 && (
                <div className="button-row">
                  <button
                    type="button"
                    className="secondary"
                    disabled={!page}
                    onClick={() =>
                      setRosterPage({ round: selectedRoundId, page: page - 1 })
                    }
                  >
                    Previous selections
                  </button>
                  <span>
                    {pageStart + 1}–
                    {Math.min(pageStart + pageSize, selectionItems.length)} of{" "}
                    {selectionItems.length}
                  </span>
                  <button
                    type="button"
                    className="secondary"
                    disabled={page === lastPage}
                    onClick={() =>
                      setRosterPage({ round: selectedRoundId, page: page + 1 })
                    }
                  >
                    Next selections
                  </button>
                </div>
              )}
            </div>
          ) : (
            <p>Select a round to inspect its acquisition explanations.</p>
          )}
        </div>

        <div className="panel-card">
          <h4>Feedback progress</h4>
          {feedbackQuery.data ? (
            <>
              <progress
                max={1}
                value={feedbackQuery.data.completion_fraction}
              />
              <p>
                {(feedbackQuery.data.completion_fraction * 100).toFixed(1)}%
                terminal ·{" "}
                {feedbackQuery.data.pending_count +
                  feedbackQuery.data.in_progress_count}{" "}
                remaining
              </p>
              <dl className="metric-list">
                <div>
                  <dt>Pending</dt>
                  <dd>{feedbackQuery.data.pending_count}</dd>
                </div>
                <div>
                  <dt>In progress</dt>
                  <dd>{feedbackQuery.data.in_progress_count}</dd>
                </div>
                <div>
                  <dt>Queue items completed</dt>
                  <dd>{feedbackQuery.data.completed_count}</dd>
                </div>
                <div>
                  <dt>Completed images marked Reviewed</dt>
                  <dd>
                    {feedbackQuery.data.reviewed_completed_image_count ??
                      "Not recorded"}
                  </dd>
                </div>
                <div>
                  <dt>Skipped</dt>
                  <dd>{feedbackQuery.data.skipped_count}</dd>
                </div>
              </dl>
              {feedbackQuery.data.feedback_dataset_version_id && (
                <div className="annotation-selection-list">
                  <div className="annotation-selection-row">
                    <strong>Feedback dataset</strong>
                    <code>
                      {feedbackQuery.data.feedback_dataset_version_id.slice(
                        0,
                        12,
                      )}
                    </code>
                  </div>
                  {feedbackQuery.data.feedback_manifest_sha256 && (
                    <div className="annotation-selection-row">
                      <strong>Dataset manifest</strong>
                      <code>
                        {feedbackQuery.data.feedback_manifest_sha256.slice(
                          0,
                          12,
                        )}
                      </code>
                    </div>
                  )}
                </div>
              )}
            </>
          ) : (
            <p>Select a round to inspect its human-feedback progress.</p>
          )}
        </div>
      </div>
      <details className="panel-card">
        <summary>
          <strong>Project interoperability</strong>
        </summary>
        <InteroperabilityWorkspace project={project} />
      </details>
    </section>
  );
}
