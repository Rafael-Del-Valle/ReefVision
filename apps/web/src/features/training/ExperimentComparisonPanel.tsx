import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import {
  compareExperiments,
  getExperiments,
  type ExperimentCompareResponse,
  type ExperimentRecord,
} from "../../api/client";
import "./experimentComparison.css";

const provenance = [
  ["Training run", "training_run_id"],
  ["Task", "task"],
  ["Provider", "provider_id"],
  ["Dataset version", "dataset_version_id"],
  ["Dataset manifest (SHA-256)", "dataset_manifest_sha256"],
  ["Split manifest (SHA-256)", "split_manifest_sha256"],
] as const;

function measurement(value: unknown) {
  if (value == null) return "Not recorded";
  if (typeof value !== "object") return String(value);
  return (
    <details>
      <summary>View values</summary>
      <pre>{JSON.stringify(value, null, 2)}</pre>
    </details>
  );
}

function ComparisonResult({
  experiments,
  warnings,
}: ExperimentCompareResponse) {
  const metrics = [
    ...new Set(
      experiments.flatMap((record) => Object.keys(record.summary_metrics_json)),
    ),
  ];
  return (
    <section className="system-card" aria-label="Experiment comparison">
      <h4>Experiment comparison</h4>
      {warnings.length > 0 && (
        <ul className="system-details">
          {warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}
      <div
        className="training-table-wrap experiment-comparison-table"
        tabIndex={0}
      >
        <table aria-label="Selected experiment comparison">
          <thead>
            <tr>
              <th scope="col">Experiment</th>
              {experiments.map((record) => (
                <th key={record.id} scope="col">
                  {record.architecture}
                  <br />
                  <code>{record.id}</code>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {provenance.map(([title, field]) => (
              <tr key={field}>
                <th scope="row">{title}</th>
                {experiments.map((record) => (
                  <td key={record.id}>{record[field] ?? "Not recorded"}</td>
                ))}
              </tr>
            ))}
            {metrics.map((key) => (
              <tr key={key}>
                <th scope="row">{key}</th>
                {experiments.map((record) => (
                  <td key={record.id}>
                    {measurement(record.summary_metrics_json[key])}
                  </td>
                ))}
              </tr>
            ))}
            {experiments.some(
              (record) => record.comparison_warnings_json.length > 0,
            ) && (
              <tr>
                <th scope="row">Run warnings</th>
                {experiments.map((record) => (
                  <td key={record.id}>
                    {record.comparison_warnings_json.join(" ") ||
                      "None recorded"}
                  </td>
                ))}
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {metrics.length === 0 && (
        <p>No summary metrics were recorded for these experiments.</p>
      )}
    </section>
  );
}

export function ExperimentComparisonPanel({
  projectId,
  active,
}: {
  projectId: string;
  active: boolean;
}) {
  const [selection, setSelection] = useState<string[]>([]);
  const registry = useQuery({
    queryKey: ["experiments", projectId],
    queryFn: ({ signal }) => getExperiments(projectId, signal),
    enabled: active,
  });
  const comparison = useMutation({
    mutationFn: (ids: string[]) => compareExperiments(ids),
  });
  if (!active) return null;
  const records = registry.data ?? [];
  const selected = selection.filter((id) =>
    records.some((record) => record.id === id),
  );
  const result = comparison.variables?.every((id) => selected.includes(id))
    ? comparison.data
    : undefined;

  function select(record: ExperimentRecord) {
    comparison.reset();
    setSelection(
      selected.includes(record.id)
        ? selected.filter((id) => id !== record.id)
        : [...selected, record.id],
    );
  }

  return (
    <div className="experiment-comparison-layout">
      <article className="system-card">
        <h4>Experiments</h4>
        {registry.isPending && <p role="status">Loading experiments…</p>}
        {registry.isError && (
          <div>
            <p role="alert">
              Could not load experiments. {registry.error.message}
            </p>
            <button
              type="button"
              onClick={() => void registry.refetch()}
              disabled={registry.isFetching}
            >
              Retry loading experiments
            </button>
          </div>
        )}
        {registry.isSuccess && records.length === 0 && (
          <p className="system-subtle">
            Completed runs create experiments for comparison.
          </p>
        )}
        {records.length > 0 && (
          <>
            <p>Select two to four experiments to compare.</p>
            <div className="training-run-list">
              {records.map((record) => (
                <label
                  key={record.id}
                  className="system-record-card training-compare-card"
                >
                  <input
                    type="checkbox"
                    aria-label={`Select ${record.architecture} experiment ${record.id}`}
                    checked={selected.includes(record.id)}
                    disabled={
                      !selected.includes(record.id) && selected.length >= 4
                    }
                    onChange={() => select(record)}
                  />
                  <strong>{record.architecture}</strong>
                  <small>
                    {record.provider_id} · {record.id}
                  </small>
                  {Object.entries(record.summary_metrics_json)
                    .filter(([, value]) => typeof value === "number")
                    .slice(0, 4)
                    .map(([key, value]) => (
                      <span key={key}>
                        {key} · {String(value)}
                      </span>
                    ))}
                </label>
              ))}
            </div>
            <button
              type="button"
              className="secondary"
              onClick={() => comparison.mutate(selected)}
              disabled={selected.length < 2 || comparison.isPending}
            >
              {comparison.isPending
                ? "Comparing experiments…"
                : comparison.isError
                  ? "Retry comparison"
                  : "Compare selected experiments"}
            </button>
            {comparison.isError && (
              <p role="alert">
                Could not compare experiments. {comparison.error.message}
              </p>
            )}
          </>
        )}
      </article>
      {result && <ComparisonResult {...result} />}
    </div>
  );
}
