import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getModels, request } from "../../api/client";
import {
  defaultStudy,
  glossary,
  studyIntents,
  studySteps,
  studyTasks,
  type StudyAction,
  type StudyChoice,
  type StudyEvidence,
  type StudyIntent,
  type StudyTask,
} from "./studySteps";
import "./studyGuide.css";

export function StudyFields({
  choice,
  onChange,
}: {
  choice: StudyChoice;
  onChange: (value: StudyChoice) => void;
}) {
  return (
    <div className="rv-study-fields">
      <label>
        Study focus
        <select
          value={choice.task}
          onChange={(e) =>
            onChange({
              task: e.target.value as StudyTask,
              intent: choice.intent,
            })
          }
        >
          {Object.entries(studyTasks).map(([key, name]) => (
            <option key={key} value={key}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <label>
        Research goal
        <select
          value={choice.intent}
          onChange={(e) =>
            onChange({
              task: choice.task,
              intent: e.target.value as StudyIntent,
            })
          }
        >
          {Object.entries(studyIntents).map(([key, name]) => (
            <option key={key} value={key}>
              {name}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}
export function useStudyProgress(
  projectId: string | null,
  choice: StudyChoice | null,
) {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["study-progress", projectId, choice],
    enabled: !!projectId && !!choice,
    queryFn: ({ signal }) => {
      const params = new URLSearchParams({
        task: choice!.task,
        intent: choice!.intent,
      });
      if (choice!.datasetId) params.set("dataset_id", choice!.datasetId);
      if (choice!.modelId) params.set("model_id", choice!.modelId);
      return request<StudyEvidence>(
        "/projects/" + projectId + "/study-progress?" + params,
        { signal },
      );
    },
    refetchInterval: ({ state }) =>
      state.data &&
      [
        state.data.train_status,
        state.data.inference_status,
        state.data.evaluation_status,
        state.data.qc_status,
      ].some(
        (status) =>
          status &&
          [
            "queued",
            "running",
            "waiting",
            "pending",
            "starting",
            "validating",
          ].includes(status),
      )
        ? 2500
        : false,
  });
  useEffect(() => {
    if (!projectId || !choice) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const unsub = client.getMutationCache().subscribe((event) => {
      if (event.type === "updated" && event.action.type === "success") {
        clearTimeout(timer);
        timer = setTimeout(
          () =>
            void client.invalidateQueries({
              queryKey: ["study-progress", projectId],
            }),
          100,
        );
      }
    });
    return () => {
      unsub();
      clearTimeout(timer);
    };
  }, [client, projectId, choice]);
  return query;
}
type GuideProps = {
  projectId: string;
  choice: StudyChoice | null;
  data?: StudyEvidence;
  failed: boolean;
  onRetry: () => void;
  onChange: (v: StudyChoice | null) => void;
  onAction: (v: StudyAction) => void;
  compact?: boolean;
  currentAction?: StudyAction;
  onOverview: () => void;
};
export function StudyGuide({
  projectId,
  choice,
  data,
  failed,
  onRetry,
  onChange,
  onAction,
  compact,
  currentAction,
  onOverview,
}: GuideProps) {
  const [editing, setEditing] = useState(!choice);
  const [draft, setDraft] = useState(choice ?? defaultStudy);
  const [expanded, setExpanded] = useState(false);
  const models = useQuery({
    queryKey: [
      "models",
      projectId,
      choice?.task === "segment" ? "segmenter" : "detector",
    ],
    enabled: !!choice && choice.intent !== "train" && !compact,
    queryFn: ({ signal }) =>
      getModels(
        projectId,
        choice?.task === "segment" ? "segmenter" : "detector",
        signal,
      ),
  });
  const matchingModels =
    models.data?.filter((m) =>
      choice?.task === "pose"
        ? m.provider_name === "reefpose"
        : m.task === choice?.task,
    ) ?? [];
  const steps = choice && data ? studySteps(choice, data) : [];
  const next = steps.find((s) => !s.done);
  const count = steps.filter((s) => s.done).length;
  if (!choice && compact) return null;
  if (!compact && (editing || !choice))
    return (
      <section className="rv-study-guide" aria-label="Guided study">
        <div className="section-heading">
          <h3>Guided study</h3>
          {choice && (
            <button className="secondary" onClick={() => setEditing(false)}>
              Cancel
            </button>
          )}
        </div>
        <p>
          Choose the question you want to answer. ReefVision will keep a
          checklist from your saved project records.
        </p>
        <StudyFields choice={draft} onChange={setDraft} />
        <button
          onClick={() => {
            onChange(draft);
            setEditing(false);
          }}
        >
          {choice ? "Save study choices" : "Start guided study"}
        </button>
      </section>
    );
  if (!choice) return null;
  return (
    <section
      className={"rv-study-guide" + (compact ? " rv-study-compact" : "")}
      aria-label="Guided study"
    >
      <div className="section-heading">
        <div>
          {compact ? <strong>Guided study</strong> : <h3>Guided study</h3>}{" "}
          <span>
            {studyTasks[choice.task].split(" · ")[0]} ·{" "}
            {studyIntents[choice.intent]}
          </span>
        </div>
        {compact ? (
          <button className="secondary" onClick={onOverview}>
            Study overview
          </button>
        ) : (
          <button
            className="secondary"
            onClick={() => {
              setDraft(choice);
              setEditing(true);
            }}
          >
            Change study goal
          </button>
        )}
      </div>
      {failed ? (
        <div role="alert">
          Saved study records could not be read.{" "}
          <button onClick={onRetry}>Retry progress</button>{" "}
          {(choice.datasetId || choice.modelId) && (
            <button
              onClick={() =>
                onChange({ task: choice.task, intent: choice.intent })
              }
            >
              Clear record selection
            </button>
          )}
        </div>
      ) : !data ? (
        <p role="status">Reading project records…</p>
      ) : (
        <>
          <div className="rv-study-progress">
            <progress
              value={count}
              max={steps.length}
              aria-label="Study progress"
            />
            <span>
              {count} of {steps.length} steps complete
            </span>
          </div>
          {next ? (
            <div className="rv-study-next">
              <div>
                <strong>Next step · {next.title}</strong>
                {(!compact || currentAction === next.key) && (
                  <p>{next.detail}</p>
                )}
              </div>
              {(!compact || currentAction !== next.key) && (
                <button onClick={() => onAction(next.key)}>
                  {next.action}
                </button>
              )}
            </div>
          ) : (
            <p role="status">
              <strong>Inference complete.</strong> Review predictions on your
              original media and record any corrections.
            </p>
          )}
          <details
            open={expanded}
            onToggle={(e) => setExpanded(e.currentTarget.open)}
          >
            <summary>Study checklist</summary>
            <ol>
              {steps.map((s) => (
                <li key={s.key}>
                  <div>
                    <span className="rv-study-status">
                      {s.done
                        ? "Complete"
                        : s.key === next?.key
                          ? "Next"
                          : "Outstanding"}{" "}
                      ·
                    </span>{" "}
                    <strong>{s.title}</strong>
                    {s.record && <small>{s.record}</small>}
                    <p>{s.detail}</p>
                  </div>
                  {s.key !== next?.key &&
                    (!compact || s.key !== currentAction) && (
                      <button
                        className="secondary"
                        onClick={() => onAction(s.key)}
                      >
                        {s.action}
                      </button>
                    )}
                </li>
              ))}
            </ol>
          </details>
          {!compact && (
            <>
              {matchingModels.length > 1 && (
                <label>
                  Study model
                  <select
                    value={
                      choice.modelId ?? data.incumbent_id ?? data.model_id ?? ""
                    }
                    onChange={(e) =>
                      onChange({ ...choice, modelId: e.target.value })
                    }
                  >
                    <option value="" disabled>
                      Choose a registered checkpoint
                    </option>
                    {matchingModels.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.display_name}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <div className="rv-study-links">
                {choice.task !== "pose" && choice.intent !== "import" && (
                  <button
                    className="secondary"
                    onClick={() => onAction("importLabels")}
                  >
                    Import existing annotations
                  </button>
                )}
                {data.model_id && (
                  <button
                    className="secondary"
                    onClick={() => onAction("review")}
                  >
                    Review model predictions
                  </button>
                )}
                {data.dataset_id && (
                  <button
                    className="secondary"
                    onClick={() => onAction("export")}
                  >
                    Export dataset
                  </button>
                )}
                {data.model_id && (
                  <button
                    className="secondary"
                    onClick={() => onAction("round")}
                  >
                    Continue with active learning
                  </button>
                )}
              </div>
              <details>
                <summary>Training and evaluation terms</summary>
                <dl>
                  {glossary.map(([term, definition]) => (
                    <div key={term}>
                      <dt>{term}</dt>
                      <dd>{definition}</dd>
                    </div>
                  ))}
                </dl>
              </details>
              <button className="secondary" onClick={() => onChange(null)}>
                Use workspaces without guide
              </button>
            </>
          )}
        </>
      )}
    </section>
  );
}
