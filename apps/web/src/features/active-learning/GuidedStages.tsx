import { useId, useState } from "react";
import "./guidedStages.css";

const labels = [
  "Select model",
  "Select image pool",
  "Configure acquisition",
  "Generate predictions",
  "Review annotations",
  "Freeze training dataset",
  "Train successor",
  "Evaluate successor",
  "Approve or reject promotion",
  "Begin the next round",
] as const;

export interface StageDetail {
  text: string;
  target?: string;
  action?: () => void;
  actionLabel?: string;
}

export function focusStudyTarget(id: string) {
  const target = document.getElementById(id);
  if (!target) return;
  let parent: HTMLElement | null = target;
  while (parent) {
    if (parent instanceof HTMLDetailsElement) parent.open = true;
    parent = parent.parentElement;
  }
  target.focus();
  target.scrollIntoView?.({ block: "center" });
}

export function GuidedStages({
  title,
  current,
  details,
  children,
}: {
  title: string;
  current: number;
  details: StageDetail[];
  children?: React.ReactNode;
}) {
  const descriptionId = useId();
  const [inspection, setInspection] = useState<number | null>(null);
  const viewed = inspection ?? current;
  const detail = details[viewed - 1];
  return (
    <nav className="rv-study-stages" aria-label="Guided study stages">
      <div className="rv-study-heading">
        <div>
          <h4>{title}</h4>
          <p>
            Current stage {current} of {labels.length} ·{" "}
            <strong>{labels[current - 1]}</strong>
          </p>
        </div>
        {children}
      </div>
      <ol>
        {labels.map((label, index) => (
          <li key={label}>
            <button
              type="button"
              className="secondary"
              aria-current={current === index + 1 ? "step" : undefined}
              aria-pressed={viewed === index + 1}
              aria-controls={descriptionId}
              onClick={() =>
                setInspection(index + 1 === current ? null : index + 1)
              }
            >
              <span aria-hidden="true">{index + 1}</span> {label}
            </button>
          </li>
        ))}
      </ol>
      <div id={descriptionId} className="rv-study-detail">
        <p>
          <strong>{labels[viewed - 1]}.</strong> {detail.text}
        </p>
        {(detail.action || detail.target) && (
          <button
            type="button"
            className="secondary"
            onClick={detail.action ?? (() => focusStudyTarget(detail.target!))}
          >
            {detail.actionLabel ?? "Go to controls"}
          </button>
        )}
      </div>
    </nav>
  );
}
