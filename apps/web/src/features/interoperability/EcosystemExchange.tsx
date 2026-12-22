import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { getDatasetVersions, getModels } from "../../api/client";
import { getApiBaseUrl } from "../../runtime";

type Action = "model" | "dataset" | "failures" | "import";

const operations = {
  model: "Model export",
  dataset: "Dataset export",
  failures: "Training diagnostics",
  import: "Package import",
  evaluations: "Evaluation attachment",
} as const;

async function receive<T>(
  step: keyof typeof operations,
  response: Promise<T>,
): Promise<T> {
  try {
    return await response;
  } catch {
    const next =
      step === "import" || step === "evaluations"
        ? "Check the project before retrying."
        : "Do not use a partial download.";
    throw new Error(
      operations[step] +
        " could not be confirmed. " +
        next +
        " Check the local service logs and reopen the project.",
    );
  }
}

export function EcosystemExchange({ projectId }: { projectId: string }) {
  const queryClient = useQueryClient();
  const [action, setAction] = useState<Action>("import");
  const [experimental, setExperimental] = useState(false);
  const [modelId, setModelId] = useState("");
  const [versionId, setVersionId] = useState("");
  const [profile, setProfile] = useState("full_frame");
  const [inputSize, setInputSize] = useState(640);
  const [confidence, setConfidence] = useState(0.25);
  const [iou, setIou] = useState(0.45);
  const [file, setFile] = useState<File | null>(null);
  const [evaluations, setEvaluations] = useState<File[]>([]);
  const models = useQuery({
    queryKey: ["ecosystem-deployment", projectId, action],
    queryFn: ({ signal }) =>
      getModels(projectId, action === "model" ? undefined : "detector", signal),
    enabled: action === "model" || action === "failures",
  });
  const masks = models.data?.find((m) => m.id === modelId)?.task === "segment";
  const datasets = useQuery({
    queryKey: ["dataset-versions", projectId],
    queryFn: ({ signal }) => getDatasetVersions(projectId, signal),
    enabled: action === "dataset" || action === "failures",
  });
  const transfer = useMutation({
    mutationFn: async () => {
      const body = new FormData();
      if (file) body.append("package", file);
      const base =
        getApiBaseUrl() +
        "/projects/" +
        encodeURIComponent(projectId) +
        "/ecosystem/";
      const parameters = new URLSearchParams({
        input_size: String(inputSize),
        confidence: String(confidence),
        iou: String(iou),
      });
      let suffix = experimental ? "import?allow_experimental=true" : "import";
      let settings: RequestInit = { method: "POST", body };
      if (action === "model") {
        suffix = "model/" + encodeURIComponent(modelId);
        if (evaluations.length) {
          const reports = new FormData();
          evaluations.forEach((report) => reports.append("reports", report));
          const linked = await receive(
            "evaluations",
            fetch(base + suffix + "/evaluations", {
              method: "POST",
              body: reports,
            }),
          );
          if (!linked.ok) {
            const message = (await linked.json().catch(() => ({}))) as {
              detail?: string;
            };
            throw new Error(
              message.detail ??
                "Could not link the evaluation report to this detector",
            );
          }
        }
        settings = {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            input_size: inputSize,
            confidence,
            iou,
            profile,
          }),
        };
      } else if (action === "dataset") {
        suffix = "dataset/" + encodeURIComponent(versionId);
        settings = {};
      } else if (action === "failures") {
        suffix =
          "failures/" +
          encodeURIComponent(versionId) +
          "/" +
          encodeURIComponent(modelId) +
          "?" +
          parameters;
        settings = {};
      }
      const response = await receive(action, fetch(base + suffix, settings));
      if (!response.ok) {
        const payload = (await response.json().catch(() => ({}))) as {
          detail?: unknown;
        };
        throw new Error(
          typeof payload.detail === "string"
            ? payload.detail
            : "Package transfer failed (" + response.status + ")",
        );
      }
      if (action === "import") {
        const receipt = (await receive(action, response.json())) as {
          image_ids: string[];
          proposals: number;
          annotations: number;
          masks: number;
          qualification?: string;
          empty_masks?: number;
        };
        await queryClient.invalidateQueries();
        return (
          "Imported " +
          receipt.image_ids.length +
          " image records, " +
          receipt.proposals +
          " pending proposals, " +
          receipt.annotations +
          " boxes and " +
          receipt.masks +
          " masks." +
          (receipt.empty_masks
            ? " Empty masks retained as pending boxes with evidence " +
              receipt.empty_masks +
              "."
            : "") +
          (receipt.qualification === "experimental"
            ? " Experimental training only. Biological review is pending. Held-out splits and re-export are blocked."
            : receipt.qualification === "legacy"
              ? " Legacy package. Independent review status is unknown."
              : "")
        );
      }
      const url = URL.createObjectURL(await receive(action, response.blob()));
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "reefvision-" + action + ".zip";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
      return "Package download started.";
    },
  });
  const usesModel = action === "model" || action === "failures";
  const usesDataset = action === "dataset" || action === "failures";
  return (
    <section className="panel-card" aria-label="Edge and Synthesis exchange">
      <h4>Edge and Synthesis exchange</h4>
      <fieldset disabled={transfer.isPending}>
        <label>
          Transfer{" "}
          <select
            value={action}
            onChange={(event) => {
              transfer.reset();
              setExperimental(false);
              setFile(null);
              setModelId("");
              setProfile("full_frame");
              setEvaluations([]);
              setAction(event.target.value as Action);
            }}
          >
            <option value="import">
              Import field observations or a Synthesis dataset
            </option>
            <option value="dataset">
              Send reviewed training data to Synthesis
            </option>
            <option value="model">
              Deploy a detector or segmenter to Edge
            </option>
            <option value="failures">
              Send measured detector errors to Synthesis
            </option>
          </select>
        </label>
        {action === "import" && (
          <>
            <label>
              Exchange ZIP{" "}
              <input
                type="file"
                accept=".zip"
                onChange={(event) => {
                  transfer.reset();
                  setExperimental(false);
                  setFile(event.target.files?.[0] ?? null);
                }}
              />
            </label>
            <p>
              Field predictions stay pending. Synthesis supplements must match
              the frozen training sources in this project.
            </p>
            <label>
              <input
                type="checkbox"
                checked={experimental}
                onChange={(event) => {
                  transfer.reset();
                  setExperimental(event.target.checked);
                }}
              />{" "}
              Allow explicitly experimental training data. I understand that
              biological review is pending.
            </label>
          </>
        )}
        {usesDataset && (
          <label>
            Frozen dataset{" "}
            <select
              value={versionId}
              onChange={(event) => setVersionId(event.target.value)}
            >
              <option value="">Choose a dataset version</option>
              {datasets.data?.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name} · version {v.version_number}
                </option>
              ))}
            </select>
          </label>
        )}
        {usesModel && (
          <>
            <label>
              {action === "model"
                ? "Registered detector or segmenter"
                : "Registered detector"}{" "}
              <select
                value={modelId}
                onChange={(event) => {
                  const v = event.target.value;
                  setModelId(v);
                  setEvaluations([]);
                  if (
                    models.data?.find((m) => m.id === v)?.task === "segment"
                  ) {
                    setInputSize(160);
                    setProfile("full_frame");
                  }
                }}
              >
                <option value="">Choose a registered model</option>
                {models.data
                  ?.filter(
                    (m) =>
                      m.provider_name === "ultralytics" &&
                      (m.task === "detect" ||
                        (action === "model" && m.task === "segment")),
                  )
                  .map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.display_name}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Model input side (pixels){" "}
              <input
                type="number"
                min="32"
                max={masks ? 320 : 4096}
                step="32"
                value={inputSize}
                onChange={(e) => setInputSize(Number(e.target.value))}
              />
            </label>
            <label>
              Minimum confidence{" "}
              <input
                type="number"
                min="0"
                max="1"
                step="0.01"
                value={confidence}
                onChange={(e) => setConfidence(Number(e.target.value))}
              />
            </label>
            <label>
              Suppression IoU{" "}
              <input
                type="number"
                min="0.01"
                max="1"
                step="0.01"
                value={iou}
                onChange={(e) => setIou(Number(e.target.value))}
              />
            </label>
          </>
        )}
        {action === "model" && (
          <label>
            Deployment profile{" "}
            <select
              disabled={masks}
              value={profile}
              onChange={(e) => {
                setProfile(e.target.value);
                if (e.target.value === "thesis_tiling") setInputSize(1920);
              }}
            >
              <option value="full_frame">Full frame</option>
              <option value="thesis_tiling">
                Thesis tiling · 1920 × 1344, 40% overlap
              </option>
            </select>
          </label>
        )}
        {action === "failures" && (
          <p>
            Measure detections on up to 16 reviewed training images from this
            frozen version. Images are selected in SHA-256 order.
          </p>
        )}
        {masks && (
          <p>
            Instance masks use full-frame RGB, centered letterboxing and a
            32–320 pixel input side. Edge receives per-instance masks and class
            scores.
          </p>
        )}
        {action === "model" && !masks && (
          <label>
            Local evaluation reports (optional)
            <input
              type="file"
              accept=".json"
              multiple
              onChange={(e) => setEvaluations(Array.from(e.target.files ?? []))}
            />
          </label>
        )}
        {action === "dataset" && (
          <p>
            The ZIP includes reviewed training images, source-pixel annotations
            and origin records. Historical evaluation groups are excluded.
          </p>
        )}
        <button
          type="button"
          disabled={
            (usesModel && !modelId) ||
            (usesDataset && !versionId) ||
            (action === "import" && !file)
          }
          onClick={() => transfer.mutate()}
        >
          {transfer.isPending
            ? "Processing package…"
            : action === "import"
              ? "Import package"
              : "Download package"}
        </button>
      </fieldset>
      {(transfer.error ||
        (usesModel && models.error) ||
        (usesDataset && datasets.error)) && (
        <p role="alert" className="form-error">
          {transfer.error?.message ||
            models.error?.message ||
            datasets.error?.message}
        </p>
      )}
      {transfer.data && <p role="status">{transfer.data}</p>}
    </section>
  );
}
