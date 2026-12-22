import { useMemo } from "react";
import type { DatasetSplit } from "../../api/client";

const partitions: Record<DatasetSplit, string> = {
  train: "Training",
  validation: "Validation",
  test: "Test",
  unassigned: "Unassigned",
};
const partitionKeys = Object.keys(partitions) as DatasetSplit[];
type Counts = { boxes: number; masks: number };
function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
function count(value: unknown) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? value
    : 0;
}
function summarize(manifest: Record<string, unknown>) {
  if (!Array.isArray(manifest.items) || !Array.isArray(manifest.class_map))
    return null;
  const classes = new Map<
    string,
    { name: string; counts: Map<DatasetSplit, Counts> }
  >();
  for (const label of manifest.class_map) {
    if (
      !record(label) ||
      typeof label.id !== "string" ||
      typeof label.name !== "string"
    )
      return null;
    classes.set(label.id, { name: label.name, counts: new Map() });
  }
  const totals = { train: 0, validation: 0, test: 0, unassigned: 0 };
  const groups = new Map<string, Set<DatasetSplit>>();
  let ungrouped = 0,
    unreviewed = 0,
    empty = 0;
  for (const item of manifest.items) {
    if (
      !record(item) ||
      typeof item.split !== "string" ||
      !Object.hasOwn(partitions, item.split)
    )
      return null;
    const split = item.split as DatasetSplit;
    totals[split]++;
    if (typeof item.group_key === "string" && item.group_key.trim()) {
      const assignments = groups.get(item.group_key) ?? new Set<DatasetSplit>();
      assignments.add(split);
      groups.set(item.group_key, assignments);
    } else ungrouped++;
    if (item.annotation_status !== "reviewed") unreviewed++;
    if (!count(item.annotation_count) && !count(item.mask_annotation_count))
      empty++;
    for (const [kind, counts] of [
      ["boxes", item.per_class_counts],
      ["masks", item.per_mask_class_counts],
    ] as const) {
      if (!record(counts)) continue;
      for (const [id, n] of Object.entries(counts)) {
        const label = classes.get(id);
        if (!label) return null;
        const pair = label.counts.get(split) ?? { boxes: 0, masks: 0 };
        pair[kind] += count(n);
        label.counts.set(split, pair);
      }
    }
  }
  const overlaps = [...groups.values()].filter((s) => s.size > 1).length;
  return {
    totals,
    groups: groups.size,
    overlaps,
    ungrouped,
    unreviewed,
    empty,
    classes: [...classes.entries()],
  };
}
function quantity(n: number, singular: string, plural: string) {
  return n + " " + (n === 1 ? singular : plural);
}
export function FrozenPartitionReview({
  manifest,
}: {
  manifest: Record<string, unknown>;
}) {
  const summary = useMemo(() => summarize(manifest), [manifest]);
  if (!summary)
    return (
      <p>
        This version does not include per-image membership in a supported
        format. Inspect its exported manifest for the original evidence.
      </p>
    );
  const splits = partitionKeys.filter(
    (s) => s !== "unassigned" || summary.totals.unassigned > 0,
  );
  return (
    <section aria-label="Frozen partition review">
      <h4>Frozen partition review</h4>
      <p>
        {splits
          .map(
            (s) =>
              partitions[s] +
              " " +
              quantity(summary.totals[s], "image", "images"),
          )
          .join(" · ")}
      </p>
      {summary.groups > 0 && summary.overlaps === 0 && (
        <p>
          Each of the {quantity(summary.groups, "named group", "named groups")}{" "}
          stays in one split.
        </p>
      )}
      {summary.overlaps > 0 && (
        <p>
          {quantity(summary.overlaps, "group appears", "groups appear")} in
          multiple splits. Review the grouping before interpreting held-out
          results.
        </p>
      )}
      {summary.ungrouped > 0 && (
        <p>
          {quantity(summary.ungrouped, "image has", "images have")} no group
          key. Check for repeated animals, recordings, or sites across splits.
        </p>
      )}
      {summary.unreviewed > 0 && (
        <p>
          {quantity(summary.unreviewed, "image has", "images have")} a status
          other than reviewed. Verify its annotations before using it as
          reference truth.
        </p>
      )}
      {summary.empty > 0 && (
        <p>
          {quantity(summary.empty, "image has", "images have")} no frozen boxes
          or masks. Confirm whether each is an intentional background example.
        </p>
      )}
      {splits
        .filter((s) => !summary.totals[s])
        .map((s) => (
          <p key={s}>{partitions[s]} has no images.</p>
        ))}
      {summary.classes.length > 0 && (
        <details>
          <summary>Object classes by split</summary>
          <p>
            Counts refer to annotated boxes and masks. Check that target classes
            are represented in training and in each evaluation partition.
          </p>
          <div className="version-distribution-scroll">
            <table aria-label="Frozen class distribution by split">
              <thead>
                <tr>
                  <th scope="col">Object class</th>
                  {splits.map((s) => (
                    <th scope="col" key={s}>
                      {partitions[s]}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {summary.classes.map(([id, c]) => (
                  <tr key={id}>
                    <th scope="row">{c.name}</th>
                    {splits.map((s) => {
                      const value = c.counts.get(s) ?? { boxes: 0, masks: 0 };
                      return (
                        <td key={s}>
                          {quantity(value.boxes, "box", "boxes")} ·{" "}
                          {quantity(value.masks, "mask", "masks")}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  );
}
