import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, it, expect } from "vitest";
import { FrozenPartitionReview } from "./FrozenPartitionReview";

const map = [
  { id: "fish", name: "Fish" },
  { id: "coral", name: "Coral" },
];
function item(split: string, group: string | null, reviewed = true) {
  return {
    split,
    group_key: group,
    annotation_status: reviewed ? "reviewed" : "annotated",
    annotation_count: 2,
    per_class_counts: { fish: 2 },
    mask_annotation_count: 1,
    per_mask_class_counts: { coral: 1 },
  };
}
describe("frozen partition review", () => {
  it("reads per-split classes from the frozen item counts and distinguishes masks from boxes", () => {
    render(
      <FrozenPartitionReview
        manifest={{
          class_map: map,
          items: [
            item("train", "colony"),
            item("validation", "colony"),
            item("test", null, false),
          ],
        }}
      />,
    );
    fireEvent.click(screen.getByText("Object classes by split"));
    const classes = screen.getByRole("table", {
      name: "Frozen class distribution by split",
    });
    expect(
      within(classes).getByRole("row", { name: /Fish/ }),
    ).toHaveTextContent(/Fish.*2.*2.*2/);
    expect(
      within(classes).getByRole("row", { name: /Coral/ }),
    ).toHaveTextContent(/Coral.*1.*1.*1/);
    expect(
      screen.getByText(/1 group appears in multiple splits/),
    ).toBeVisible();
    expect(screen.getByText(/1 image has no group key/)).toBeVisible();
    expect(
      screen.getByText(/1 image has a status other than reviewed/),
    ).toBeVisible();
  });
  it("retains background and zero-support classes and accepts historical box-only manifests", () => {
    render(
      <FrozenPartitionReview
        manifest={{
          class_map: map,
          items: [
            {
              split: "train",
              group_key: "a",
              annotation_status: "reviewed",
              annotation_count: 0,
              per_class_counts: {},
            },
          ],
        }}
      />,
    );
    expect(
      screen.getByText(/1 image has no frozen boxes or masks/),
    ).toBeVisible();
    expect(screen.getByText(/Validation has no images/)).toBeVisible();
    expect(screen.getByText(/Test has no images/)).toBeVisible();
    fireEvent.click(screen.getByText("Object classes by split"));
    expect(screen.getByRole("row", { name: /Coral/ })).toBeInTheDocument();
  });
  it("reports unavailable membership for unsupported manifests rather than presenting zero counts", () => {
    render(
      <FrozenPartitionReview manifest={{ summary: { image_count: 12 } }} />,
    );
    expect(
      screen.getByText(/does not include per-image membership/i),
    ).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});
