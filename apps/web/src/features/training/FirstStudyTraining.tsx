import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import {
  createTrainingDraft,
  getModels,
  runTrainingPreflight,
  type DatasetVersionRecord,
  type ModelCatalogEntry,
  type TrainingDraft,
} from "../../api/client";

export type FirstStudyTrainingIntent = {
  task: "detect" | "segment";
  datasetVersionId: string;
  initialModelId?: string;
};
type Props = {
  projectId: string;
  versions: DatasetVersionRecord[];
  entries: ModelCatalogEntry[];
  firstStudy?: FirstStudyTrainingIntent;
  onDraft: (draft: TrainingDraft) => void;
};

export function FirstStudyTraining(props: Props) {
  const [opened, setOpened] = useState(false);
  if (!props.firstStudy && !opened)
    return (
      <button
        type="button"
        className="secondary"
        onClick={() => setOpened(true)}
      >
        Plan a training draft
      </button>
    );
  return (
    <StudySettings
      key={JSON.stringify([props.projectId, props.firstStudy])}
      {...props}
    />
  );
}
function StudySettings({
  projectId,
  versions,
  entries,
  firstStudy,
  onDraft,
}: Props) {
  const [task, setTask] = useState<"detect" | "segment">(
    firstStudy?.task ?? "detect",
  );
  const [versionId, setVersionId] = useState(
    firstStudy?.datasetVersionId ?? "",
  );
  const [preset, setPreset] = useState("");
  const [budget, setBudget] = useState("baseline");
  const frozen = versions.filter(
    (v) => v.status === "complete" && v.project_id === projectId,
  );
  const version = frozen.find((v) => v.id === versionId);
  const architectures = entries.filter(
    (e) =>
      e.category === "architecture" &&
      e.trainable &&
      e.provider === "ultralytics" &&
      e.task === task &&
      ["Available", "Ready"].includes(e.installation_state),
  );
  const preferred =
    architectures.find(
      (e) =>
        e.architecture_reference ===
        (task === "segment" ? "yolo11n-seg.yaml" : "yolo11n.yaml"),
    ) ??
    architectures.find((e) => ["nano", "n"].includes(e.model_size ?? "")) ??
    architectures[0];
  const architecture =
    architectures.find((e) => e.catalog_id === preset) ?? preferred;
  const seedId = firstStudy?.initialModelId;
  const models = useQuery({
    queryKey: ["models", projectId],
    queryFn: ({ signal }) => getModels(projectId, undefined, signal),
    enabled: !!seedId,
  });
  const seed = models.data?.find(
    (m) =>
      m.id === seedId &&
      m.project_id === projectId &&
      m.task === task &&
      m.purpose === (task === "segment" ? "segmenter" : "detector") &&
      m.provider_name === "ultralytics",
  );
  const initialization = seedId
    ? {
        catalog_model_id: null,
        initial_checkpoint_source: "registered_model" as const,
        initial_checkpoint_model_id: seedId,
      }
    : {
        catalog_model_id: architecture?.catalog_id ?? null,
        initial_checkpoint_source: "scratch" as const,
        initial_checkpoint_model_id: null,
      };
  const canInspect = !!version && (seedId ? !!seed : !!architecture);
  const inspect = useQuery({
    queryKey: [
      "first-study-training-preflight",
      projectId,
      versionId,
      task,
      initialization.catalog_model_id,
      seedId ?? null,
    ],
    queryFn: () =>
      runTrainingPreflight(projectId, {
        name: "First study settings",
        task,
        provider_id: "ultralytics",
        dataset_version_id: versionId,
        ...initialization,
        device: "auto",
        precision: "fp32",
        tiling_config: { mode: "none" },
      }),
    enabled: canInspect,
    staleTime: 60_000,
  });
  const preflight = inspect.data;
  const split = preflight?.dataset.split_counts;
  const system = preflight?.resource_snapshot;
  const gpu = system?.cuda_available === true;
  const device = gpu
    ? "cuda"
    : system?.cuda_available === false
      ? "cpu"
      : "auto";
  const firstGpu = Array.isArray(system?.cuda_devices)
    ? system.cuda_devices[0]
    : undefined;
  const vram =
    typeof firstGpu?.vram_total_gb === "number"
      ? firstGpu.vram_total_gb
      : undefined;
  const smallGpu = vram !== undefined && vram < 8;
  const budgetBatch = gpu ? (smallGpu ? 2 : task === "segment" ? 4 : 8) : 2;
  const batch = Math.max(1, Math.min(budgetBatch, split?.train ?? budgetBatch));
  const typicalEdge = preflight?.dataset.training_long_edge_median_px;
  const hardwareLimit = gpu && !smallGpu ? 640 : 320;
  const inputSize = typicalEdge
    ? Math.min(hardwareLimit, Math.max(64, Math.ceil(typicalEdge / 32) * 32))
    : hardwareLimit;
  const epochs = budget === "check" ? 3 : 25;
  const count =
    task === "segment"
      ? version?.mask_annotation_count
      : version?.annotation_count;
  const create = useMutation({
    mutationFn: () =>
      createTrainingDraft(projectId, {
        name:
          (task === "segment" ? "Mask" : "Detector") +
          " training · " +
          version!.name,
        run_name: (task === "segment" ? "Mask" : "Detector") + " baseline",
        dataset_version_id: versionId,
        task,
        provider_id: "ultralytics",
        ...initialization,
        device,
        precision: "fp32",
        random_seed: 11,
        tiling_config: { mode: "none" },
        training_config: {
          epochs,
          batch,
          imgsz: inputSize,
          workers: 0,
          patience: 10,
        },
        evaluation_config: { split: "validation" },
      }),
    onSuccess: onDraft,
  });
  return (
    <section className="system-card" aria-label="Plan training">
      <h4>
        {seedId
          ? "Continue training a checkpoint"
          : "Train a model from scratch"}
      </h4>
      <p>
        {seedId
          ? "Continue from the selected project weights on the reviewed frozen version."
          : "Choose an architecture for the geometry you reviewed. Scratch training starts with random weights."}
      </p>
      <div className="training-form-grid">
        <label>
          Study task
          <select
            value={task}
            disabled={!!firstStudy}
            onChange={(e) => {
              setTask(e.target.value as typeof task);
              setPreset("");
            }}
          >
            <option value="detect">Object detection · boxes</option>
            <option value="segment">Instance segmentation · masks</option>
          </select>
        </label>
        <label>
          Reviewed dataset
          <select
            value={versionId}
            disabled={!!firstStudy}
            onChange={(e) => setVersionId(e.target.value)}
          >
            <option value="">Choose a frozen version</option>
            {frozen.map((v) => (
              <option key={v.id} value={v.id}>
                v{v.version_number} · {v.name}
              </option>
            ))}
          </select>
        </label>
        {!seedId && (
          <label>
            Starting architecture
            <select
              value={architecture?.catalog_id ?? ""}
              onChange={(e) => setPreset(e.target.value)}
            >
              {!architectures.length && (
                <option value="">No local architecture available</option>
              )}
              {architectures.map((e) => (
                <option key={e.catalog_id} value={e.catalog_id}>
                  {e.display_name}
                  {e.catalog_id === preferred?.catalog_id
                    ? " · recommended starting size"
                    : ""}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          Training budget
          <select value={budget} onChange={(e) => setBudget(e.target.value)}>
            <option value="baseline">Initial training · 25 epochs</option>
            <option value="check">Short run · 3 epochs</option>
          </select>
        </label>
      </div>
      {seed && (
        <p>
          Starting checkpoint <strong>{seed.display_name}</strong> · SHA-256{" "}
          <code>{seed.sha256}</code>
        </p>
      )}
      {!seedId && architecture && (
        <p>
          {task === "segment"
            ? "A mask model outlines each object."
            : "A detector locates each object with a box."}{" "}
          Smaller networks require less memory. The architecture comes from the
          installed Ultralytics catalog.
        </p>
      )}
      {!version && (
        <p>
          Choose a completed immutable version with reviewed{" "}
          {task === "segment" ? "masks" : "boxes"} in the training and
          validation splits.
        </p>
      )}
      {seedId && !models.isPending && !seed && (
        <p role="alert">
          The selected checkpoint is unavailable for this project, task or
          training provider.
        </p>
      )}
      {!seedId && !architecture && (
        <p role="alert">
          The installed catalog has no locally trainable architecture for this
          task.
        </p>
      )}
      {canInspect && inspect.isPending && (
        <p role="status">
          Checking the frozen splits and local training hardware…
        </p>
      )}
      {inspect.error && <p role="alert">{inspect.error.message}</p>}
      {models.error && <p role="alert">{models.error.message}</p>}
      {preflight && (
        <>
          <p>
            {split?.train ?? 0} training · {split?.validation ?? 0} validation ·{" "}
            {split?.test ?? 0} test images
            {typeof count === "number"
              ? " · " +
                count +
                (task === "segment" ? " frozen masks" : " frozen boxes")
              : ""}
          </p>
          <p>
            {gpu
              ? (firstGpu?.name ?? "Local CUDA GPU") +
                (vram !== undefined ? " · " + vram + " GB VRAM" : "")
              : device === "cpu"
                ? "CPU · CUDA unavailable"
                : "Automatic device · hardware detection unavailable"}
            . Suggested batch {batch}, {inputSize} px input, FP32 and {epochs}{" "}
            epochs. Batch size is capped at the training-set count.{" "}
            {budget === "check"
              ? "Use this short budget to check that the pipeline works."
              : "Inspect validation metrics before extending the training budget."}
          </p>
          <p>
            {typicalEdge
              ? "The median long edge across frozen training images is " +
                typicalEdge +
                " px. "
              : ""}
            Increase input size in Basic settings when small structures
            disappear after resizing. The final preflight checks the draft again
            before training.
          </p>
          {preflight.blockers.map((b) => (
            <p role="alert" key={b}>
              {b}
            </p>
          ))}
        </>
      )}
      <button
        type="button"
        disabled={!canInspect || !preflight || create.isPending}
        onClick={() => create.mutate()}
      >
        {create.isPending
          ? "Preparing draft…"
          : "Create draft with these settings"}
      </button>
      {create.error && <p role="alert">{create.error.message}</p>}
    </section>
  );
}
