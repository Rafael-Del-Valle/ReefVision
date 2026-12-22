import { useQuery, useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { createInferenceJob, getModels } from "../../api/client";
import "./segmentationInference.css";

export function SegmentationInferenceLauncher({
  projectId,
  imageId,
  onQueued,
}: {
  projectId: string;
  imageId: string;
  onQueued: (jobId: string) => void;
}) {
  const registry = useQuery({
    queryKey: ["models", projectId],
    queryFn: ({ signal }) => getModels(projectId, undefined, signal),
  });
  const models = (registry.data ?? []).filter(
    (m) =>
      (m.purpose === "segmenter" && m.task === "segment") ||
      (m.purpose === "semantic_segmenter" && m.task === "semantic_segment"),
  );
  const [chosen, setChosen] = useState("");
  const model = models.find((m) => m.id === chosen) ?? models[0];
  const run = useMutation({
    mutationFn: () =>
      createInferenceJob(projectId, {
        model_id: model!.id,
        image_ids: [imageId],
        device: "auto",
      }),
  });
  return (
    <div className="annotation-editor-segmentation-launcher">
      <select
        aria-label="Segmentation model"
        value={model?.id ?? ""}
        onChange={(e) => setChosen(e.target.value)}
        disabled={!models.length || run.isPending}
        title="Select a trained instance or semantic segmentation model"
      >
        {models.length ? (
          models.map((m) => (
            <option key={m.id} value={m.id}>
              {m.task === "semantic_segment" ? "Semantic" : "Instance"} ·{" "}
              {m.display_name}
            </option>
          ))
        ) : (
          <option value="">No segmenters registered</option>
        )}
      </select>
      <button
        type="button"
        className="secondary"
        disabled={!model || run.isPending}
        title="Run segmentation on the open image"
        onClick={() =>
          run.mutate(undefined, { onSuccess: (job) => onQueued(job.id) })
        }
      >
        {run.isPending ? "Queueing segment..." : "Run segmentation"}
      </button>
      {registry.error && <span role="alert">{registry.error.message}</span>}
      {run.error && <span role="alert">{run.error.message}</span>}
      {run.isSuccess && (
        <span className="annotation-helper">
          Segmentation queued. Review the mask proposals on this image.
        </span>
      )}
    </div>
  );
}
