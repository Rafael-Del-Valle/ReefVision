export function jobStageLabel(status: string, stage: string): string {
  const label = stage.replaceAll("_", " ");
  return status === "failed" && stage !== "failed"
    ? `Failed during ${label}`
    : label;
}
