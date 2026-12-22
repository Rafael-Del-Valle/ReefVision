export const studyTasks = {
  detect: "Detection · count objects with boxes",
  segment: "Segmentation · trace object outlines",
  pose: "ReefPose · track anatomical landmarks",
} as const;
export const studyIntents = {
  train: "Train a new model from scratch",
  improve: "Improve an existing trained model",
  import: "Import an existing model for inference",
} as const;
export type StudyTask = keyof typeof studyTasks;
export type StudyIntent = keyof typeof studyIntents;
export type StudyChoice = {
  task: StudyTask;
  intent: StudyIntent;
  datasetId?: string;
  modelId?: string;
};
export const defaultStudy: StudyChoice = { task: "detect", intent: "train" };
export type StudyEvidence = {
  model_schema_confirmed?: boolean;
  inference_training_dataset_id?: string | null;
  reviewed_groups: number;
  incumbent_id: string | null;
  candidate_id?: string | null;
  round_training_draft_id?: string | null;
  round_dataset_id?: string | null;
  media_count: number;
  label_count: number;
  schema_count: number;
  reviewed_count: number;
  positive_count: number;
  qc_status: string | null;
  findings: number;
  dataset_id: string | null;
  dataset_name: string | null;
  split_counts: Record<string, number>;
  train_run_id: string | null;
  train_name: string | null;
  train_status: string | null;
  model_id: string | null;
  model_name: string | null;
  evaluation_id: string | null;
  evaluation_status: string | null;
  inference_id: string | null;
  inference_status: string | null;
  round_id: string | null;
  round_status: string | null;
};
export type StudyAction =
  | "media"
  | "labels"
  | "importLabels"
  | "review"
  | "quality"
  | "dataset"
  | "train"
  | "evaluate"
  | "model"
  | "register"
  | "inference"
  | "export"
  | "round";
export type StudyStep = {
  key: StudyAction;
  title: string;
  action: string;
  detail: string;
  done: boolean;
  record?: string | null;
};
const completed = (status: string | null) =>
  ["completed", "succeeded", "success", "complete", "finished"].includes(
    status ?? "",
  );
export function studySteps(choice: StudyChoice, p: StudyEvidence): StudyStep[] {
  const pose = choice.task === "pose";
  const specimen =
    choice.task === "detect" ? "boxes" : pose ? "landmarks" : "masks";
  const media: StudyStep = {
    key: "media",
    title: pose ? "Bring in recordings" : "Bring in images",
    action: pose ? "Import recordings" : "Import images",
    detail: pose
      ? "Import recordings or still images showing the landmarks you want to follow."
      : "Choose source images, including examples from different specimens or dives. Keep a few independent samples for testing.",
    done: p.media_count > 0,
    record:
      p.media_count +
      " " +
      (pose ? "media sources" : p.media_count === 1 ? "image" : "images"),
  };
  const labels: StudyStep = {
    key: "labels",
    title: pose ? "Define the anatomy" : "Name what to recognize",
    action: pose ? "Configure anatomical schema" : "Define classes",
    detail: pose
      ? "Name the landmarks in a consistent order and connect the anatomical pairs. Use the same schema for review and inference."
      : "A class is a name for one kind of object. Use the same names and class numbers as any labels or model you import.",
    done: (pose ? p.schema_count > 0 : true) && p.label_count > 0,
    record: pose
      ? p.schema_count + " schemas"
      : p.label_count +
        (p.label_count === 1 ? " active class" : " active classes"),
  };
  const model: StudyStep = {
    key: "model",
    title:
      choice.intent === "train"
        ? "Register the trained model"
        : "Choose a registered model",
    action:
      choice.intent === "train"
        ? "Register trained checkpoint"
        : "Open model registration",
    detail:
      choice.intent === "train"
        ? "Inspect the run, then register its saved weights so you can select them for evaluation and inference."
        : "Bring in your checkpoint (the saved model weights). Check its task, class or landmark mapping and provenance before approving trust on this device.",
    done: !!p.model_id,
    record: p.model_name,
  };
  const inference: StudyStep = {
    key: "inference",
    title: "Try the model on new media",
    action: "Begin inference",
    detail:
      choice.intent === "import" && !p.inference_training_dataset_id
        ? "Apply your registered model to source media. If its training history is unknown, prior exposure to these images cannot be ruled out. Review each proposal before accepting it."
        : "Apply your model to a source outside its frozen dataset. Inspect its proposals before accepting them.",
    done: completed(p.inference_status),
    record: p.inference_status,
  };
  if (choice.intent === "import") {
    const mapping: StudyStep = pose
      ? {
          key: "labels",
          title: "Confirm checkpoint anatomy",
          action: "Review checkpoint landmarks",
          detail:
            "Open a source in the pose editor. In native inference controls, inspect the checkpoint landmarks in order, then save the matching schema for this model.",
          done: !!p.model_schema_confirmed,
        }
      : labels;
    return [model, media, mapping, inference];
  }
  const review: StudyStep = {
    key: "review",
    title: "Annotate and review examples",
    action: pose ? "Review landmarks" : "Open annotation editor",
    detail: pose
      ? "Mark visible landmarks, record missing ones and verify examples from independent recordings."
      : "Draw " +
        specimen +
        " on positive examples and review any true negatives. You can also import existing labels or review model proposals. Mark each finished image as reviewed.",
    done: p.positive_count > 0,
    record: p.reviewed_count + " reviewed · " + p.positive_count + " positive",
  };
  if (!pose) {
    review.done = review.done && p.reviewed_groups >= 3;
    review.detail +=
      " Review examples from at least two independent sources for training and validation. Reserve a third source for testing.";
  }
  const dataset: StudyStep = {
    key: "dataset",
    title: "Freeze independent splits",
    action: "Prepare dataset version",
    detail:
      "Training examples teach the model. Validation examples guide choices. Reserve test examples for the final assessment. Give related specimens or recordings the same group key before freezing.",
    done:
      !!p.dataset_id &&
      (p.split_counts.train ?? p.split_counts.training ?? 0) > 0 &&
      (p.split_counts.validation ?? p.split_counts.val ?? 0) > 0 &&
      (p.split_counts.test ?? p.split_counts.evaluation ?? 0) > 0,
    record: p.dataset_name,
  };
  const train: StudyStep = {
    key: "train",
    title: "Train a candidate model",
    action: p.train_run_id ? "Inspect training run" : "Configure training",
    detail:
      "Choose an architecture and review preflight before starting. An epoch is one pass through the training data. Batch size is the number of examples per training update.",
    done: completed(p.train_status),
    record: p.train_status,
  };
  const evaluation: StudyStep = {
    key: "evaluate",
    title: "Evaluate on held-out examples",
    action: "Evaluate model",
    detail:
      "Inspect performance and sample counts on independent examples. A successful run on a small or unrepresentative sample cannot establish performance in the field.",
    done: completed(p.evaluation_status),
    record: p.evaluation_status,
  };
  const quality: StudyStep = {
    key: "quality",
    title: "Check dataset quality",
    action: "Run quality checks",
    detail:
      "Inspect findings for missing reviews, duplicate samples, class imbalance and invalid geometry. Address findings that could affect your study.",
    done: completed(p.qc_status),
    record: p.qc_status ? p.qc_status + " · " + p.findings + " findings" : null,
  };
  const round: StudyStep = {
    key: "round",
    title: "Review new examples for improvement",
    action: "Open active learning",
    detail:
      "Select an acquisition batch with your current model. Review the examples and prepare the next frozen training dataset in the round.",
    done: pose ? !!p.round_id : !!p.round_training_draft_id,
    record: p.round_status,
  };
  const prep = pose ? [review, dataset] : [review, quality, dataset];
  const register: StudyStep = {
    key: "register",
    title: "Register the candidate checkpoint",
    action: "Register improved model",
    detail:
      "Inspect the completed improvement run and register its candidate for independent evaluation.",
    done: !!p.candidate_id,
  };
  return choice.intent === "improve"
    ? [
        media,
        labels,
        model,
        ...prep,
        round,
        train,
        ...(pose ? [] : [register]),
        evaluation,
        inference,
      ]
    : [media, labels, ...prep, train, model, evaluation, inference];
}
export const glossary = [
  ["Epoch", "One pass through the training examples."],
  [
    "Batch size",
    "The number of examples processed before a training update. Larger batches require more memory.",
  ],
  [
    "Precision",
    "Of the objects the model reported, the fraction that matched a reference object.",
  ],
  ["Recall", "Of the reference objects, the fraction the model found."],
  [
    "Compute precision",
    "FP32 and FP16 describe the number format the hardware uses during training. They are separate from the precision score used to evaluate detections.",
  ],
  [
    "IoU (intersection over union)",
    "The area two boxes or masks share divided by their combined area. Larger values mean closer agreement.",
  ],
  [
    "mAP (mean average precision)",
    "Average precision across classes. mAP50 uses a 0.50 overlap threshold. mAP50–95 averages over several stricter thresholds.",
  ],
  [
    "Confidence",
    "The score assigned to a prediction. It is not a calibrated probability unless calibration was independently tested.",
  ],
  [
    "Validation dataset",
    "Independent examples used to compare settings during development. Keep the final test set separate.",
  ],
  [
    "Overfitting",
    "The model learns details peculiar to its training examples and performs worse on new specimens. Compare training and validation results.",
  ],
] as const;
