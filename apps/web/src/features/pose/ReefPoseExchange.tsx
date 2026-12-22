import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import type { ModelRegistration } from "../../api/client";
import { getApiBaseUrl } from "../../runtime";

export function ReefPoseExchange({ model }: { model: ModelRegistration }) {
  const [confidence, setConfidence] = useState("0.25");
  const anatomy = model.metadata_json.reefpose_anatomy_schema as
    | {
        landmarks?: { landmark_id: string; name: string }[];
        skeleton?: { source_id: string; target_id: string }[];
      }
    | undefined;
  const transfer = useMutation({
    mutationFn: async () => {
      const path =
        "/projects/" +
        encodeURIComponent(model.project_id) +
        "/reefpose/models/" +
        encodeURIComponent(model.id) +
        "/edge";
      const response = await fetch(getApiBaseUrl() + path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confidence: Number(confidence) }),
      });
      if (!response.ok) {
        const payload = (await response.json().catch(() => ({}))) as {
          detail?: unknown;
        };
        throw new Error(
          typeof payload.detail === "string"
            ? payload.detail
            : "ReefPose export failed. Verify the registered checkpoint and anatomy.",
        );
      }
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.download = "reefvision-edge-reefpose.zip";
      link.href = url;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
    },
  });
  const complete =
    Array.isArray(anatomy?.landmarks) &&
    anatomy.landmarks.length > 0 &&
    Array.isArray(anatomy?.skeleton);
  return (
    <details>
      <summary>Deploy ReefPose to Edge</summary>
      <p>
        One animal per frame, full image. The ZIP contains ONNX weights and the
        checkpoint anatomy. Check held-out results before field use.
      </p>
      {complete ? (
        <p>
          {anatomy.landmarks
            ?.map(
              (point) =>
                String(point?.name) + " (" + String(point?.landmark_id) + ")",
            )
            .join(", ")}
          {" · "}
          {anatomy.skeleton
            ?.map(
              (edge) =>
                String(edge?.source_id) + " → " + String(edge?.target_id),
            )
            .join(", ") || "No skeleton edges declared"}
        </p>
      ) : (
        <p role="alert">
          Incomplete registered anatomy. Recover the original checkpoint and
          verify its landmark IDs and skeleton before export.
        </p>
      )}
      <label>
        Minimum landmark confidence
        <input
          type="number"
          min="0"
          max="1"
          step="0.01"
          value={confidence}
          onChange={(e) => {
            setConfidence(e.target.value);
            transfer.reset();
          }}
          disabled={transfer.isPending}
        />
      </label>
      <button
        type="button"
        className="secondary"
        disabled={
          !complete ||
          transfer.isPending ||
          confidence === "" ||
          !(Number(confidence) >= 0 && Number(confidence) <= 1)
        }
        onClick={() => transfer.mutate()}
      >
        {transfer.isPending
          ? "Preparing ReefPose…"
          : "Export ReefPose for Edge"}
      </button>
      {transfer.error && <p role="alert">{transfer.error.message}</p>}
      {transfer.isSuccess && (
        <p role="status">Download started. Import the intact ZIP in Edge.</p>
      )}
    </details>
  );
}
