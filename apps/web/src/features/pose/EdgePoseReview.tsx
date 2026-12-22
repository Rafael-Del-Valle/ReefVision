type Landmark = {
  id: string;
  name: string;
  x: number | null;
  y: number | null;
  visible: boolean;
  confidence: number;
  visibility: number;
};
type PoseImage = {
  camera_id: string;
  utc: string;
  task: string;
  output_details: {
    pose: { landmarks: Landmark[]; track_id: string | null };
    skeleton: [number, number][];
  };
};

export function EdgePoseReview({
  evidence,
  overlay = false,
}: {
  evidence: Record<string, unknown> | null;
  overlay?: boolean;
}) {
  const image = evidence?.image as PoseImage | undefined;
  if (image?.task !== "pose") return null;
  const details = image.output_details;
  const points = details?.pose?.landmarks;
  if (
    !Array.isArray(points) ||
    !Array.isArray(details.skeleton) ||
    !points.every(
      (p) =>
        typeof p?.name === "string" &&
        typeof p.id === "string" &&
        Number.isFinite(p.confidence) &&
        Number.isFinite(p.visibility) &&
        (!p.visible || (Number.isFinite(p.x) && Number.isFinite(p.y))),
    ) ||
    !details.skeleton.every(
      (e) => Array.isArray(e) && points[e[0]] && points[e[1]],
    )
  )
    return null;
  if (overlay) {
    return (
      <g aria-label="ReefPose predicted skeleton">
        {details.skeleton.map(
          ([a, b]) =>
            points[a].visible &&
            points[b].visible && (
              <line
                key={a + "-" + b}
                x1={points[a].x!}
                x2={points[b].x!}
                y1={points[a].y!}
                y2={points[b].y!}
                stroke="#f6bf4f"
                vectorEffect="non-scaling-stroke"
                strokeWidth={2}
              />
            ),
        )}
        {points.map(
          (point) =>
            point.visible && (
              <circle
                key={point.id}
                cx={point.x!}
                cy={point.y!}
                r={0.08}
                stroke="#32edc0"
                vectorEffect="non-scaling-stroke"
                strokeWidth={5}
              >
                <title>
                  {point.name} ({point.id})
                </title>
              </circle>
            ),
        )}
      </g>
    );
  }
  return (
    <details open>
      <summary>Edge pose · unverified</summary>
      <p>
        Camera {String(image.camera_id)} · {String(image.utc)} · local track{" "}
        {String(details.pose.track_id ?? "unassigned")}
      </p>
      {points.map((point) => (
        <p key={point.id}>
          <strong>
            {point.name} ({point.id})
          </strong>{" "}
          {point.visible
            ? point.x!.toFixed(2) + ", " + point.y!.toFixed(2) + " px"
            : "Absent"}{" "}
          · confidence {point.confidence.toFixed(3)} · visibility{" "}
          {point.visibility.toFixed(3)}
        </p>
      ))}
      <p>
        Skeleton ·{" "}
        {details.skeleton
          .map(([a, b]) => points[a].id + " → " + points[b].id)
          .join(", ") || "No edges"}
      </p>
      <p className="annotation-helper">
        Accepting the box leaves the original landmarks and track identity
        unverified.
      </p>
    </details>
  );
}
