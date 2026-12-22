import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";

import {
  cancelJob,
  createInferenceJob,
  getJob,
  getModels,
  type DetectionTiling,
  type JobRecord,
} from "../../api/client";

const TERMINAL_JOB_STATES = ["succeeded", "failed", "cancelled"];
const TILE_FIELDS = [
  {
    key: "width",
    label: "Tile width (px)",
    initial: "1920",
    min: 32,
    max: 8192,
    step: 1,
  },
  {
    key: "height",
    label: "Tile height (px)",
    initial: "1344",
    min: 32,
    max: 8192,
    step: 1,
  },
  {
    key: "overlap_x",
    label: "Horizontal overlap (%)",
    initial: "40",
    min: 0,
    max: 99.99,
    step: "any",
  },
  {
    key: "overlap_y",
    label: "Vertical overlap (%)",
    initial: "40",
    min: 0,
    max: 99.99,
    step: "any",
  },
  {
    key: "batch_size",
    label: "Tiles per model batch",
    initial: "1",
    min: 1,
    max: 32,
    step: 1,
  },
  {
    key: "input_size",
    label: "Model input long side (px, optional)",
    initial: "",
    min: 32,
    max: 8192,
    step: 1,
  },
  {
    key: "merge_iou",
    label: "Global merge IoU",
    initial: "0.45",
    min: 0,
    max: 1,
    step: "any",
  },
] as const;

export function ProjectInferenceInspector({
  projectId,
  initialModelId,
  selectedImageIds,
  onOpenModelHub,
  onOpenAdvancedProviders,
}: {
  projectId: string;
  initialModelId?: string;
  selectedImageIds: string[];
  onOpenModelHub: () => void;
  onOpenAdvancedProviders: () => void;
}) {
  const queryClient = useQueryClient();

  const [purpose, setPurpose] = useState<"detector" | "segmenter">("detector");
  const modelLabel =
    purpose === "segmenter" ? "Instance segmentation" : "Detector";
  const [selectedModelId, setSelectedModelId] = useState("");
  const [confidenceThreshold, setConfidenceThreshold] = useState("0.25");
  const confidenceHint = useId();
  const [device, setDevice] = useState("cpu");
  const [tileEnabled, setTileEnabled] = useState(false);
  const [tileFields, setTileFields] = useState<Record<string, string>>(() =>
    Object.fromEntries(TILE_FIELDS.map((field) => [field.key, field.initial])),
  );
  const [perTileIou, setPerTileIou] = useState("0.45");
  const [activeJobId, setActiveJobId] = useState<string | null>(null);

  const availableModels = useQuery({
    queryKey: ["models", projectId, purpose],
    queryFn: ({ signal }) => getModels(projectId, purpose, signal),
    select: (models) =>
      models.filter(
        (model) =>
          model.provider_name !== "sleap_nn" &&
          (purpose !== "segmenter" || model.task === "segment"),
      ),
  });

  const pendingSeed = useRef<string | undefined>(undefined);
  const seed = useQuery({
    queryKey: ["inference-launch-model", projectId, initialModelId],
    enabled: Boolean(initialModelId),
    queryFn: async ({ signal }) =>
      (await getModels(projectId, undefined, signal)).find(
        (model) => model.id === initialModelId,
      ) ?? null,
  });
  const activeJob = useQuery({
    queryKey: ["job", activeJobId],
    queryFn: ({ signal }) => getJob(activeJobId as string, signal),
    enabled: activeJobId !== null,
    refetchInterval: (query) => {
      const state = query.state.data as JobRecord | undefined;

      return state && TERMINAL_JOB_STATES.includes(state.status) ? false : 1000;
    },
  });

  const inference = useMutation({
    mutationFn: () =>
      createInferenceJob(projectId, {
        model_id: selectedModelId,
        image_ids: selectedImageIds,
        confidence_threshold: Number(confidenceThreshold),
        device,
        ...(tiled ? { tiling, iou_threshold: Number(perTileIou) } : {}),
      }),
    onSuccess: (job) => {
      setActiveJobId(job.id);
    },
  });

  const cancelInference = useMutation({
    mutationFn: (jobId: string) => cancelJob(jobId),
    onSuccess: (job) => {
      queryClient.setQueryData(["job", job.id], job);
    },
  });

  useEffect(() => {
    if (initialModelId && pendingSeed.current !== initialModelId) {
      if (!seed.isSuccess) return;
      const model = seed.data;
      if (model) {
        const task = model.task === "segment" ? "segmenter" : "detector";
        if (task !== purpose) {
          setPurpose(task);
          return;
        }
        if (!availableModels.data) return;
        pendingSeed.current = initialModelId;
        setSelectedModelId(
          availableModels.data.some((item) => item.id === initialModelId)
            ? initialModelId
            : "",
        );
        return;
      }
      pendingSeed.current = initialModelId;
      setSelectedModelId("");
      return;
    }
    const models = availableModels.data;
    if (
      models &&
      !models.some((item) => item.id === selectedModelId) &&
      (!initialModelId || selectedModelId)
    ) {
      setSelectedModelId(models[0]?.id ?? "");
    }
  }, [
    availableModels.data,
    selectedModelId,
    initialModelId,
    seed.data,
    seed.isSuccess,
    purpose,
  ]);

  useEffect(() => {
    setActiveJobId(null);
  }, [projectId]);

  const selectedModel =
    availableModels.data?.find((model) => model.id === selectedModelId) ?? null;
  const tileSupported =
    selectedModel?.provider_name === "ultralytics" &&
    selectedModel.task === "detect";
  const tiled = tileSupported && tileEnabled;
  const tiling: DetectionTiling = {
    width: Number(tileFields.width),
    height: Number(tileFields.height),
    overlap_x: Number(tileFields.overlap_x) / 100,
    overlap_y: Number(tileFields.overlap_y) / 100,
    batch_size: Number(tileFields.batch_size),
    merge_iou: Number(tileFields.merge_iou),
    input_size:
      tileFields.input_size === "" ? null : Number(tileFields.input_size),
  };
  const tileFieldsValid =
    TILE_FIELDS.every(({ key, min, max, step }) => {
      const raw = tileFields[key];
      if (!raw.trim()) return key === "input_size";
      const value = Number(raw);
      return (
        Number.isFinite(value) &&
        value >= min &&
        value <= max &&
        (step !== 1 || Number.isInteger(value))
      );
    }) &&
    perTileIou.trim() !== "" &&
    Number(perTileIou) >= 0 &&
    Number(perTileIou) <= 1;

  const confidence = Number(confidenceThreshold);
  const confidenceValid =
    Number.isFinite(confidence) && confidence >= 0 && confidence <= 1;

  const displayedJob = activeJob.data ?? inference.data ?? null;
  const jobRunning =
    displayedJob != null && !TERMINAL_JOB_STATES.includes(displayedJob.status);

  const runDisabled =
    (Boolean(initialModelId) && seed.isPending) ||
    availableModels.isPending ||
    !selectedModel ||
    selectedImageIds.length === 0 ||
    !confidenceValid ||
    (tiled && !tileFieldsValid) ||
    inference.isPending ||
    jobRunning;

  return (
    <section
      className="rv-inspector-card rv-inference-inspector"
      aria-label="Model inference controls"
    >
      <div className="rv-inspector-card-heading">
        <strong>Model inference</strong>
        <span>
          {selectedImageIds.length}{" "}
          {selectedImageIds.length === 1 ? "image" : "images"} selected
        </span>
      </div>

      <p>
        Run a registered project model against the current Gallery batch.
        Results remain provisional model proposals until scientist review.
      </p>

      {initialModelId && !seed.data && (seed.isError || seed.isSuccess) && (
        <p role="alert">
          The requested model is unavailable. Select a registered checkpoint to
          continue.
        </p>
      )}
      <label>
        Inference task
        <select
          value={purpose}
          onChange={(e) => {
            setPurpose(e.target.value as typeof purpose);
            setSelectedModelId("");
          }}
        >
          <option value="detector">Detection</option>
          <option value="segmenter">Instance segmentation</option>
        </select>
      </label>
      {availableModels.isPending && (
        <p className="annotation-helper">Loading {purpose} models…</p>
      )}

      {availableModels.error && (
        <p className="form-error" role="alert">
          {modelLabel} models could not be loaded:{" "}
          {availableModels.error.message}
        </p>
      )}

      {!availableModels.isPending &&
        !availableModels.error &&
        (availableModels.data?.length ?? 0) === 0 && (
          <div className="rv-inspector-empty-control">
            <strong>No compatible {purpose} models available</strong>
            <p>
              Register or train a compatible {purpose} in Model Hub before
              running batch inference.
            </p>
            <button
              type="button"
              className="secondary"
              onClick={onOpenModelHub}
            >
              Open Model Hub
            </button>
          </div>
        )}

      {(availableModels.data?.length ?? 0) > 0 && (
        <>
          <div className="rv-inference-summary">
            <span>
              {availableModels.data?.length ?? 0}{" "}
              {availableModels.data?.length === 1 ? purpose : purpose + "s"}{" "}
              registered
            </span>
            <span>
              {selectedImageIds.length === 0
                ? "Select Gallery images to enable inference"
                : "Batch ready for configuration"}
            </span>
          </div>

          <label>
            {modelLabel} model
            <select
              value={selectedModelId}
              onChange={(event) => setSelectedModelId(event.target.value)}
            >
              {availableModels.data?.map((model) => (
                <option key={model.id} value={model.id}>
                  {model.display_name}
                </option>
              ))}
            </select>
          </label>

          {selectedModel && (
            <div className="rv-inference-model-meta">
              <span>{selectedModel.framework}</span>
              <span>{selectedModel.task}</span>
              <span>{selectedModel.provider_name}</span>
            </div>
          )}

          <label>
            Confidence threshold
            <input
              type="number"
              min="0"
              max="1"
              step="0.05"
              value={confidenceThreshold}
              aria-invalid={!confidenceValid}
              aria-describedby={confidenceHint}
              onChange={(event) => setConfidenceThreshold(event.target.value)}
            />
          </label>

          <p id={confidenceHint} className="annotation-helper">
            Confidence is the model’s score for a proposal. Lower the threshold
            to inspect more possible objects, including more false positives.
          </p>
          {!confidenceValid && (
            <p className="form-error" role="alert">
              Confidence threshold must be between 0 and 1.
            </p>
          )}

          <label>
            Device
            <select
              value={device}
              onChange={(event) => setDevice(event.target.value)}
            >
              <option value="auto">Auto</option>
              <option value="cuda">CUDA</option>
              <option value="cpu">CPU</option>
            </select>
          </label>

          {tileSupported && (
            <details>
              <summary>Advanced inference settings</summary>
              <label>
                <input
                  type="checkbox"
                  checked={tileEnabled}
                  onChange={(e) => setTileEnabled(e.target.checked)}
                />
                Use rectangular tiles
              </label>
              {tiled && (
                <fieldset>
                  <legend>Detection tiles</legend>
                  {TILE_FIELDS.map(({ key, label, min, max, step }) => (
                    <label key={key}>
                      {label}
                      <input
                        type="number"
                        min={min}
                        max={max}
                        step={step}
                        value={tileFields[key]}
                        onChange={(e) =>
                          setTileFields({
                            ...tileFields,
                            [key]: e.target.value,
                          })
                        }
                      />
                    </label>
                  ))}
                  <label>
                    Per-tile IoU
                    <input
                      type="number"
                      min="0"
                      max="1"
                      step="any"
                      value={perTileIou}
                      onChange={(e) => setPerTileIou(e.target.value)}
                    />
                  </label>
                  <p>
                    Leave the model input size blank to use each crop’s
                    dimensions with model-stride padding. Set a long side to
                    resize proportionally. Overlapping boxes of the same class
                    are merged across tiles. IoU measures the area shared by two
                    boxes divided by the area they cover together.
                  </p>
                  {!tileFieldsValid && (
                    <p className="form-error" role="alert">
                      Check the tile dimensions, overlap, batch size and IoU
                      thresholds.
                    </p>
                  )}
                </fieldset>
              )}
            </details>
          )}
          <div className="rv-inference-actions">
            <button
              type="button"
              disabled={runDisabled}
              onClick={() => inference.mutate()}
            >
              {inference.isPending
                ? "Queueing model…"
                : "Run model on selected images"}
            </button>

            {jobRunning && displayedJob && (
              <button
                type="button"
                className="secondary"
                disabled={cancelInference.isPending}
                onClick={() => cancelInference.mutate(displayedJob.id)}
              >
                {cancelInference.isPending ? "Cancelling…" : "Cancel job"}
              </button>
            )}
          </div>

          {selectedImageIds.length === 0 && (
            <p className="annotation-helper">
              Use the Gallery checkboxes, Select all visible, or Add to batch
              from the focused-image viewer.
            </p>
          )}

          {inference.error && (
            <p className="form-error" role="alert">
              {inference.error.message}
            </p>
          )}

          {cancelInference.error && (
            <p className="form-error" role="alert">
              {cancelInference.error.message}
            </p>
          )}

          {activeJob.error && (
            <p className="form-error" role="alert">
              Model job status could not be loaded: {activeJob.error.message}
            </p>
          )}

          {displayedJob && (
            <div
              className="rv-inference-job"
              aria-live="polite"
              data-job-status={displayedJob.status}
            >
              <div>
                <span>Model job</span>
                <strong>{displayedJob.status}</strong>
              </div>

              <div>
                <span>Progress</span>
                <strong>
                  {displayedJob.progress_current}/{displayedJob.progress_total}
                </strong>
              </div>

              {displayedJob.error_message && (
                <p className="form-error">{displayedJob.error_message}</p>
              )}
            </div>
          )}
        </>
      )}

      <div className="rv-inference-boundary">
        <strong>Scientist review required</strong>
        <p>
          Inference creates reviewable machine output. It does not change
          verified annotations automatically.
        </p>
      </div>

      <div className="rv-inspector-actions">
        <button type="button" className="secondary" onClick={onOpenModelHub}>
          <strong>Model Hub</strong>
          <small>Register, inspect, install, or train compatible models.</small>
        </button>

        <button
          type="button"
          className="secondary"
          onClick={onOpenAdvancedProviders}
        >
          <strong>Advanced Provider Lab</strong>
          <small>
            Open prompted detection, segmentation, depth, OCR, and VLM tools.
          </small>
        </button>
      </div>
    </section>
  );
}
