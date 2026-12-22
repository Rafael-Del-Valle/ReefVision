import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { request } from "../../api/client";
import { queueSegmentationEvaluation } from "./segmentationEvaluationApi";

type Props = {
  projectId: string;
  modelId: string;
  datasetVersionId: string;
  task: "detect" | "segment";
  onPredict?: (modelId: string) => void;
  modelName?: string;
  frozenVersion?: {
    name: string;
    version_number: number;
    class_map_json: Array<Record<string, unknown>>;
  };
};
type Score = {
  status: string;
  candidate_metrics: Record<string, unknown> | null;
  blockers: string[];
};
type RecordedScore = Score & {
  id: string;
  split: string;
  created_at: string;
  image_count: number | null;
  error_message: string | null;
};
function pending(row: RecordedScore) {
  return ["waiting", "queued", "running"].includes(row.status);
}
function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
function measured(value: unknown) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toFixed(3)
    : "Unavailable";
}
export function RunHoldoutEvaluation({
  projectId,
  modelId,
  datasetVersionId,
  task,
  onPredict,
  modelName,
  frozenVersion,
}: Props) {
  const [split, setSplit] = useState<"validation" | "test">("validation");
  const [selectedId, setSelectedId] = useState("");
  const cache = useQueryClient();
  const queryKey = ["checkpoint-scores", projectId, modelId, datasetVersionId];
  const base = "/projects/" + projectId + "/learning";
  const history = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      const params = new URLSearchParams({
        candidate_model_id: modelId,
        dataset_version_id: datasetVersionId,
      });
      const records = await request<RecordedScore[]>(
        base + "/checkpoint-evaluations?" + params,
        { signal, cache: "no-store" },
      );
      if (task !== "detect") return records;
      // The detector's existing status endpoint finalizes its child inference and scores.
      return Promise.all(
        records.map(async (row) => {
          if (!pending(row)) return row;
          const result = await request<Score>(base + "/evaluations/" + row.id, {
            signal,
            cache: "no-store",
          });
          return { ...row, ...result };
        }),
      );
    },
    refetchInterval: (query) =>
      query.state.data?.some(pending) ? 1500 : false,
  });
  const queue = useMutation({
    mutationFn: () => {
      const common = {
        dataset_version_id: datasetVersionId,
        candidate_model_id: modelId,
        incumbent_model_id: null,
        split,
        minimum_images: 2,
      };
      return task === "segment"
        ? queueSegmentationEvaluation(projectId, {
            ...common,
            minimum_masks: 2,
            minimum_mask_map50: 0.5,
            minimum_gain: 0,
          })
        : request<{ id: string }>(base + "/evaluations", {
            method: "POST",
            body: JSON.stringify({ ...common, minimum_objects_per_class: 2 }),
          });
    },
    onSuccess: async (score) => {
      setSelectedId(score.id);
      await cache.invalidateQueries({ queryKey });
    },
  });
  const rows = history.data ?? [];
  const selected = rows.find((r) => r.id === selectedId) ?? rows[0];
  const metricData = selected?.candidate_metrics;
  const metrics = record(metricData);
  const blocks = selected?.blockers;
  const classNames = new Map(
    (frozenVersion?.class_map_json ?? []).flatMap((label) =>
      typeof label.id === "string" && typeof label.name === "string"
        ? [[label.id, label.name] as const]
        : [],
    ),
  );
  const geometry = task === "segment" ? "Mask" : "Box";
  return (
    <section
      className="system-card"
      aria-label="Evaluate registered checkpoint"
    >
      <h4>Evaluate registered checkpoint</h4>
      {modelName && (
        <p>
          <strong>{modelName}</strong>
          {frozenVersion &&
            " · v" + frozenVersion.version_number + " " + frozenVersion.name}
        </p>
      )}
      <p>
        Score this checkpoint against verified{" "}
        {task === "segment" ? "masks" : "boxes"} in its frozen dataset.
        Validation guides development. Reserve the test split for the final
        report after model selection.
      </p>
      <label>
        Evaluation split
        <select
          value={split}
          onChange={(e) => setSplit(e.target.value as typeof split)}
        >
          <option value="validation">Validation</option>
          <option value="test">Test</option>
        </select>
      </label>
      <p>
        The scorer requires at least two held-out images and{" "}
        {task === "segment"
          ? "two verified masks"
          : "two verified objects per evaluated class"}
        . This single-model score does not activate the checkpoint.
      </p>
      <button
        type="button"
        disabled={
          queue.isPending || rows.some((r) => pending(r) && r.split === split)
        }
        onClick={() => queue.mutate()}
      >
        Score frozen split
      </button>
      {queue.error && <p role="alert">{queue.error.message}</p>}
      {history.error && <p role="alert">{history.error.message}</p>}
      {rows.length > 1 && (
        <label>
          Recorded evaluation
          <select
            value={selected?.id ?? ""}
            onChange={(e) => setSelectedId(e.target.value)}
          >
            {rows.map((r) => (
              <option key={r.id} value={r.id}>
                {String(r.split)} · {new Date(r.created_at).toLocaleString()} ·{" "}
                {r.status}
              </option>
            ))}
          </select>
        </label>
      )}
      {selected && (
        <>
          <p role="status">
            {String(selected.split)} · {selected.status}
            {typeof selected.image_count === "number"
              ? " · " + selected.image_count + " frozen images"
              : ""}
          </p>
          {selected.error_message && (
            <p role="alert">{selected.error_message}</p>
          )}
          {metricData != null && (
            <>
              <h5>Held-out result</h5>
              <dl>
                <dt>{geometry} AP50</dt>
                <dd>
                  {measured(
                    task === "segment" ? metrics.mask_map50 : metrics.map50,
                  )}
                </dd>
                <dt>Precision</dt>
                <dd>{measured(metrics.precision)}</dd>
                <dt>Recall</dt>
                <dd>{measured(metrics.recall)}</dd>
                <dt>Count MAE per image</dt>
                <dd>{measured(metrics.mean_absolute_count_error)}</dd>
              </dl>
              <p>
                AP50 summarizes the precision–recall curve when a predicted{" "}
                {task === "segment" ? "mask" : "box"} overlaps a verified object
                of the same class at intersection over union of at least 0.50.
                Precision measures the fraction of predictions matched. Recall
                measures the fraction of verified objects found. Count MAE is
                the average absolute difference in object counts per image.
                Precision, recall and count MAE use a confidence cutoff of 0.25.
                AP50 ranks retained predictions down to the evaluation cutoff of
                0.001.
              </p>
              {Object.keys(record(metrics.per_class)).length > 0 && (
                <details>
                  <summary>Verified objects and matches by class</summary>
                  <table>
                    <thead>
                      <tr>
                        <th>Class</th>
                        <th>Verified objects</th>
                        <th>Matched</th>
                        <th>Extra</th>
                        <th>Missed</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(record(metrics.per_class)).map(
                        ([name, value]) => {
                          const counts = record(value);
                          return (
                            <tr key={name}>
                              <th scope="row">
                                {classNames.get(name) ?? name}
                              </th>
                              {[
                                "ground_truth_count",
                                "true_positives",
                                "false_positives",
                                "false_negatives",
                              ].map((key) => (
                                <td key={key}>
                                  {typeof counts[key] === "number"
                                    ? String(counts[key])
                                    : "Unavailable"}
                                </td>
                              ))}
                            </tr>
                          );
                        },
                      )}
                    </tbody>
                  </table>
                </details>
              )}
              {Array.isArray(blocks) && blocks.length > 0 && (
                <details>
                  <summary>Recorded evaluation limits</summary>
                  <ul>
                    {blocks.map((b, i) => (
                      <li key={i}>{String(b)}</li>
                    ))}
                  </ul>
                </details>
              )}
            </>
          )}
        </>
      )}
      {onPredict && (
        <button
          type="button"
          className="secondary"
          onClick={() => onPredict(modelId)}
        >
          Predict on new images
        </button>
      )}
    </section>
  );
}
