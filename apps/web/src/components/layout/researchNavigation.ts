import type { WorkspaceInspectorView } from "./workspaceInspector";

export type ResearchView =
  | WorkspaceInspectorView
  | "overview"
  | "annotate"
  | "pose_review"
  | "video_collection"
  | "analysis"
  | "morphology"
  | "system";
export interface ResearchDestination {
  id: ResearchView;
  label: string;
  description: string;
  keywords?: string;
}
export interface ResearchWorkspace {
  id: string;
  label: string;
  items: ResearchDestination[];
}

export const researchWorkspaces: ResearchWorkspace[] = [
  {
    id: "overview",
    label: "Overview",
    items: [
      {
        id: "overview",
        label: "Project overview",
        description: "Activity, reviewed media, models and current jobs.",
      },
    ],
  },
  {
    id: "media",
    label: "Media",
    items: [
      {
        id: "gallery",
        label: "Images & annotation",
        description:
          "Browse imagery, run inference, and open the annotation editor.",
        keywords: "photos thumbnail table batch",
      },
      {
        id: "video_collection",
        label: "Video collection",
        description: "Import and browse recordings and their telemetry.",
      },
      {
        id: "field_capture",
        label: "Field capture",
        description:
          "Collect local originals and reconcile portable field batches.",
      },
      {
        id: "project_assets",
        label: "Project assets",
        description:
          "Import and review audio recordings and multispectral acquisitions.",
      },
      {
        id: "acquisition_sources",
        label: "Acquisition sources",
        description:
          "Capture observations from recordings, simulations, and approved local cameras.",
      },
      {
        id: "versions",
        label: "Dataset versions",
        description:
          "Create immutable snapshots, splits, comparisons, and exports.",
        keywords: "snapshot splits leakage export YOLO",
      },
      {
        id: "interoperability",
        label: "Interoperability",
        description:
          "Export, inspect, and import versioned ReefVision project packages.",
      },
    ],
  },
  {
    id: "annotation",
    label: "Annotation",
    items: [
      {
        id: "annotate",
        label: "Image annotation",
        description: "Open a source image to draw boxes, polygons or masks.",
      },
      {
        id: "pose_review",
        label: "ReefPose keypoints",
        description:
          "Correct landmarks, skeletons and animal identities on source frames.",
      },
      {
        id: "review_queue",
        label: "Review queue",
        description:
          "Work through ranked human-review items and model proposals.",
      },
      {
        id: "quality_control",
        label: "Quality control",
        description: "Run explainable project or dataset-version QC checks.",
      },
      {
        id: "reviewer_lab",
        label: "Reviewer lab",
        description:
          "Assign blinded project reviews and adjudicate disagreement.",
      },
      {
        id: "classes",
        label: "Classes",
        description:
          "Manage project labels, display colors, order, and activity.",
      },
    ],
  },
  {
    id: "models",
    label: "Models",
    items: [
      {
        id: "models",
        label: "Model Hub",
        description:
          "Train from architectures and register local trained models.",
        keywords: "best.pt weights checkpoint import export model library",
      },
      {
        id: "training",
        label: "Training",
        description: "Launch and inspect reproducible model-training runs.",
      },
      {
        id: "active_learning",
        label: "Active learning",
        description: "Prioritize informative samples for human annotation.",
      },
      {
        id: "model_comparison",
        label: "Model comparison",
        description: "Compare reviewed checkpoints on frozen images or video.",
        keywords: "deployment rollback promote reject evaluation",
      },
      {
        id: "classification",
        label: "Classification",
        description: "Train and run image-level classification workflows.",
      },
      {
        id: "advanced_providers",
        label: "Plugins and providers",
        description:
          "Inspect local manifests and use supported prompt, segmentation, depth, OCR, and VLM provider tools.",
      },
    ],
  },
  {
    id: "analysis",
    label: "Analysis",
    items: [
      {
        id: "analysis",
        label: "Analysis tools",
        description:
          "Select observations and measurements for scientific analysis.",
      },
      {
        id: "video",
        label: "Video & tracking",
        description:
          "Track organisms, inspect activity and occupancy, and exchange tracks.",
        keywords: "tracking behavior pose geographic telemetry GeoJSON",
      },
      {
        id: "morphology",
        label: "Coral morphology",
        description:
          "Measure masks, skeletons and calibrated shapes on source imagery.",
      },
      {
        id: "environmental_context",
        label: "Environmental Context",
        description:
          "Browse project measurements, add data, and run environmental analyses.",
      },
      {
        id: "computed_metrics",
        label: "Computed Metrics",
        description:
          "Define unit-aware formulas and calculate immutable results from scientific records.",
      },
      {
        id: "scientific_heatmaps",
        label: "Scientific Heatmaps",
        description:
          "Explore reviewed objects, verified masks, and predictions in independent spatial layers.",
      },
      {
        id: "ecology",
        label: "Organisms & ecology",
        description:
          "Link identity revisions to documented observations and compare calibrated timepoints.",
        keywords: "taxa organisms surveys identity",
      },
      {
        id: "multimodal",
        label: "Multimodal analysis",
        description: "Align reviewed acoustic and optical survey observations.",
      },
      {
        id: "study_design",
        label: "Study design",
        description:
          "Declare treatments, independent units, exclusions and the statistical plan.",
      },
      {
        id: "monitoring",
        label: "Monitoring",
        description:
          "Assess observation windows, review alerts, and compare local projects.",
      },
      {
        id: "reproducibility",
        label: "Export reproducibility package",
        description:
          "Verify and exchange frozen study, review and model evidence.",
        keywords: "scientific results reports export",
      },
    ],
  },
  {
    id: "workflows",
    label: "Workflows",
    items: [
      {
        id: "workflows",
        label: "Workflow builder",
        description:
          "Visually connect typed analysis nodes, validate, save, and run.",
      },
      {
        id: "workflow_schedules",
        label: "Schedules",
        description:
          "Run saved workflows on a local schedule and review their results.",
      },
    ],
  },
  {
    id: "settings",
    label: "Settings",
    items: [
      {
        id: "system",
        label: "System status",
        description:
          "Application preferences, storage, security, backups and diagnostics.",
        keywords: "storage preferences security backup keyboard shortcuts help",
      },
      {
        id: "compute",
        label: "Jobs and resources",
        description:
          "Set local CPU and GPU limits and recover interrupted jobs.",
        keywords: "notifications CPU GPU cancel resume jobs device hardware",
      },
    ],
  },
];

export function workspaceFor(view: ResearchView) {
  const canonical = view === "research_ecology" ? "ecology" : view;
  return researchWorkspaces.find((group) =>
    group.items.some((item) => item.id === canonical),
  );
}

export function searchDestinations(query: string) {
  const words = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  return researchWorkspaces.flatMap((group) =>
    group.items
      .filter((item) => {
        const text = [group.label, item.label, item.description, item.keywords]
          .join(" ")
          .toLocaleLowerCase();
        return words.every((word) => text.includes(word));
      })
      .map((item) => ({ ...item, workspace: group.label })),
  );
}

export function inspectorView(view: ResearchView): WorkspaceInspectorView {
  switch (view) {
    case "overview":
    case "annotate":
    case "morphology":
      return "gallery";
    case "pose_review":
    case "video_collection":
      return "video";
    case "analysis":
      return "computed_metrics";
    case "system":
      return "compute";
    default:
      return view;
  }
}
