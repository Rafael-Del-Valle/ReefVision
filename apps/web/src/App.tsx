import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  FormEvent,
  lazy,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { version as applicationVersion } from "../package.json";

import {
  archiveProject,
  createProject,
  getHealth,
  getProject,
  getProjectSummaries,
  request,
  type Project,
  type ProjectSummary,
  type QualityControlIssue,
  type ReviewQueueItem,
} from "./api/client";
import { AdvancedProviderWorkspace } from "./features/advanced-providers/AdvancedProviderWorkspace";
import type { AcquisitionStudyContext } from "./features/active-learning/ActiveLearningWorkspace";
import { ReefVisionAssistant } from "./features/assistant/ReefVisionAssistant";
import { SegmentationExportLauncher } from "./features/dataset-versions/SegmentationExportLauncher";
import { EnhancedAnnotationEditor } from "./features/annotation-editor/EnhancedAnnotationEditor";
import { ClassManagerPanel } from "./features/classes/ClassManagerPanel";
import { ClassificationWorkspace } from "./features/classification/ClassificationWorkspace";
import { ComputedMetricsPanel } from "./features/computed-metrics/ComputedMetricsPanel";
import { ComputeWorkspace } from "./features/compute/ComputeWorkspace";
import { DatasetVersionsPanel } from "./features/dataset-versions/DatasetVersionsPanel";
import { FieldCaptureWorkspace } from "./features/field-capture/FieldCaptureWorkspace";
import { Gallery } from "./features/gallery/Gallery";
import {
  StudyFields,
  StudyGuide,
  useStudyProgress,
} from "./features/study-guide/StudyGuide";
import {
  defaultStudy,
  type StudyChoice,
  type StudyAction,
} from "./features/study-guide/studySteps";
import { ScientificHeatmapsPanel } from "./features/scientific-heatmaps/ScientificHeatmapsPanel";
import { InteroperabilityWorkspace } from "./features/interoperability/InteroperabilityWorkspace";
import {
  OnboardingModal,
  type OnboardingWorkspace,
} from "./features/onboarding/OnboardingModal";
import { QualityControlDashboard } from "./features/quality-control/QualityControlDashboard";
import { MultimodalWorkspace } from "./features/multimodal/MultimodalWorkspace";
import { ReproducibilityWorkspace } from "./features/reproducibility/ReproducibilityWorkspace";
import type { WorkflowGraphRecord } from "./features/workflow-graphs/workflowGraphApi";
import { getApiBaseUrl } from "./runtime";
import { ReviewerLab } from "./features/reviewer-lab/ReviewerLab";
import { ReviewQueueDashboard } from "./features/review-queues/ReviewQueueDashboard";
import { SystemPanel } from "./features/system/SystemPanel";
import { VideoTrackExchangePanel } from "./features/video/VideoTrackExchangePanel";
import type {
  VideoWorkspaceCommand,
  VideoWorkspaceContext,
} from "./features/video/videoWorkspaceBridge";
import { WorkflowSchedulesWorkspace } from "./features/workflow-schedules/WorkflowSchedulesWorkspace";
import { AcquisitionSourcesWorkspace } from "./features/acquisition-sources/AcquisitionSourcesWorkspace";
import { MonitoringWorkspace } from "./features/monitoring/MonitoringWorkspace";
import { ProjectAssetsWorkspace } from "./features/project-assets/ProjectAssetsWorkspace";
import {
  EmptyState,
  ErrorState,
  LoadingState,
} from "./components/ui/AsyncState";
import { StatusBadge } from "./components/ui/StatusBadge";
import { useActionConfirmation } from "./components/ui/ActionConfirmation";
import { KeyboardShortcutsDialog } from "./components/ui/KeyboardShortcutsDialog";
import { ProjectLauncher } from "./components/layout/ProjectLauncher";
import { ProjectImportDialog } from "./components/layout/ProjectImportDialog";
import { ScientistWorkspaceInspector } from "./components/layout/ScientistWorkspaceInspector";
import {
  ContextNavigation,
  FindTool,
  PrimaryNavigation,
} from "./components/layout/WorkspaceNavigation";
import {
  inspectorView,
  workspaceFor,
  type ResearchView,
} from "./components/layout/researchNavigation";
import {
  ProjectDashboard,
  ProjectJobs,
  AnalysisDirectory,
} from "./components/layout/ProjectDashboard";
import { ProjectWorkbenchShell } from "./components/layout/ProjectWorkbenchShell";
import { DetachedInspectorWindow } from "./components/layout/DetachedInspectorWindow";
import {
  detachedPanelChannelName,
  isDetachedInspectorMessage,
  parseDetachedPanelRequest,
  type DetachedInspectorMessage,
  type DetachedInspectorSnapshot,
} from "./components/layout/detachedPanelBridge";
import {
  workspacePreset,
  type WorkspacePresetId,
} from "./components/layout/workspacePresets";
import "./styles/design-system.css";
import { StudyDesignWorkspace } from "./features/ecology/StudyDesignPanel";
import { ModelComparisonWorkspace } from "./features/models/ModelComparisonWorkspace";

import "./styles/app.css";
import "./styles/phase12-workspace.css";

const VideoTrackingWorkspace = lazy(() =>
  import("./features/video/VideoTrackingWorkspace").then((module) => ({
    default: module.VideoTrackingWorkspace,
  })),
);
const WorkflowGraphWorkspace = lazy(() =>
  import("./features/workflow-graphs/WorkflowGraphWorkspace").then(
    (module) => ({ default: module.WorkflowGraphWorkspace }),
  ),
);
const EcologyWorkspace = lazy(() =>
  import("./features/ecology/EcologyWorkspace").then((module) => ({
    default: module.EcologyWorkspace,
  })),
);
const ModelManager = lazy(() =>
  import("./features/models/ModelManager").then((module) => ({
    default: module.ModelManager,
  })),
);
const TrainingWorkspace = lazy(() =>
  import("./features/training/TrainingWorkspace").then((module) => ({
    default: module.TrainingWorkspace,
  })),
);
const ActiveLearningWorkspace = lazy(() =>
  import("./features/active-learning/ActiveLearningWorkspace").then(
    (module) => ({ default: module.ActiveLearningWorkspace }),
  ),
);
const EnvironmentalContextPanel = lazy(() =>
  import("./features/environmental-context/EnvironmentalContextPanel").then(
    (module) => ({ default: module.EnvironmentalContextPanel }),
  ),
);

interface AnnotationLaunchState {
  imageId: string;
  returnLabel: string;
  contextTitle?: string;
  contextDescription?: string;
  highlightAnnotationIds?: string[];
  highlightPredictionIds?: string[];
  initialWorkspace?: "boxes" | "masks" | "raster";
}

type ProjectView = ResearchView;
const ONBOARDING_DISMISS_KEY = "reefvision.onboarding.dismissed.2.0.6";

function ReefVisionMainApp() {
  const { confirm, confirmationDialog } = useActionConfirmation();
  const queryClient = useQueryClient();
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(
    null,
  );
  const [showCreate, setShowCreate] = useState(false);
  const [guideCreation, setGuideCreation] = useState(true);
  const [newStudy, setNewStudy] = useState<StudyChoice>(defaultStudy);

  const [studyAction, setStudyAction] = useState<StudyAction | null>(null);
  const [guidedView, setGuidedView] = useState<ProjectView | null>(null);
  const [importRequest, setImportRequest] = useState(0);
  const [studyRunId, setStudyRunId] = useState<string>();
  const [roundHandoff, setRoundHandoff] = useState<AcquisitionStudyContext>();
  const [datasetHandoff, setDatasetHandoff] = useState<{
    projectId: string;
    task: "detect" | "segment";
    datasetVersionId: string;
  } | null>(null);

  const [showImport, setShowImport] = useState(false);
  const [researchGraph, setResearchGraph] =
    useState<WorkflowGraphRecord | null>(null);
  const [automationRevision, setAutomationRevision] = useState<{
    projectId: string;
    openedFromId?: string;
    recordId: string;
  }>();
  const [scheduledRunId, setScheduledRunId] = useState<string | null>(null);
  const [workflowReviewOrigin, setWorkflowReviewOrigin] = useState<
    string | null
  >(null);
  const [editorLaunch, setEditorLaunch] =
    useState<AnnotationLaunchState | null>(null);
  const [guidedDraft, setGuidedDraft] = useState<{
    project: string;
    id: string;
  } | null>(null);
  const [trainingCatalogModelId, setTrainingCatalogModelId] = useState<
    string | null
  >(null);
  const [poseArchitecture, setPoseArchitecture] = useState<string | null>(null);
  const [classificationArchitecture, setClassificationArchitecture] = useState<
    string | null
  >(null);
  const [updatesFocus, setUpdatesFocus] = useState(0);
  const [activeView, setActiveView] = useState<ProjectView>("gallery");
  const [environmentProjectId, setEnvironmentProjectId] = useState<
    string | null
  >(null);
  useEffect(() => {
    if (activeView === "environmental_context") {
      setEnvironmentProjectId(selectedProjectId);
    } else if (
      environmentProjectId !== selectedProjectId &&
      environmentProjectId !== null
    ) {
      setEnvironmentProjectId(null);
    }
  }, [activeView, selectedProjectId, environmentProjectId]);
  const [projectName, setProjectName] = useState("");
  const [description, setDescription] = useState("");
  const [showOnboarding, setShowOnboarding] = useState(false);
  const [density, setDensity] = useState(() =>
    window.localStorage.getItem("reefvision.ui.density") === "compact"
      ? "compact"
      : "comfortable",
  );
  useEffect(() => {
    document.documentElement.dataset.density = density;
    window.localStorage.setItem("reefvision.ui.density", density);
  }, [density]);
  const [offerGuide, setOfferGuide] = useState(
    () => window.localStorage.getItem(ONBOARDING_DISMISS_KEY) !== "true",
  );

  const [focusLauncherAfterWelcome, setFocusLauncherAfterWelcome] =
    useState(false);
  const [focusWorkspaceAfterWelcome, setFocusWorkspaceAfterWelcome] =
    useState<OnboardingWorkspace | null>(null);
  const mainContentRef = useRef<HTMLElement>(null);
  const systemSurfaceRef = useRef<HTMLElement>(null);
  const [showKeyboardShortcuts, setShowKeyboardShortcuts] = useState(false);
  const shortcutOpener = useRef<HTMLElement | null>(null);
  function openShortcuts() {
    shortcutOpener.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    setShowKeyboardShortcuts(true);
  }
  const [workspacePresetId, setWorkspacePresetId] =
    useState<WorkspacePresetId>("annotation");
  const [inferenceSelectedImageIds, setInferenceSelectedImageIds] = useState<
    string[]
  >([]);
  const [focusedGalleryImageId, setFocusedGalleryImageId] = useState<
    string | null
  >(null);
  const [selectedReviewQueueId, setSelectedReviewQueueId] = useState<
    string | null
  >(null);
  const [workflowQueue, setWorkflowQueue] = useState<{
    projectId: string;
    queueId: string;
    datasetVersionId?: string;
  } | null>(null);
  const [qcCoordinationOpen, setQcCoordinationOpen] = useState(false);
  const [qcNavigationBlocked, setQcNavigationBlocked] = useState(false);
  const handleQcCoordinationChange = useCallback((open: boolean) => {
    setQcCoordinationOpen(open);
    if (!open) setQcNavigationBlocked(false);
  }, []);
  const preventQcNavigation = useCallback(() => {
    if (activeView !== "review_queue" || !qcCoordinationOpen) return false;
    setQcNavigationBlocked(true);
    return true;
  }, [activeView, qcCoordinationOpen]);
  const navigateToView = useCallback(
    (view: ProjectView, fromStudy = false) => {
      if (view !== activeView && preventQcNavigation()) return false;
      if (!fromStudy) {
        setGuidedView(null);
        setStudyAction(null);
        setStudyRunId(undefined);
        setDatasetHandoff(null);
      }
      setActiveView(view);
      return true;
    },
    [activeView, preventQcNavigation],
  );
  const [videoWorkspaceContext, setVideoWorkspaceContext] =
    useState<VideoWorkspaceContext | null>(null);
  const [videoWorkspaceCommand, setVideoWorkspaceCommand] =
    useState<VideoWorkspaceCommand | null>(null);
  const videoWorkspaceCommandSequenceRef = useRef(0);
  const [poseOrganismOrigin, setPoseOrganismOrigin] = useState<{
    projectId: string;
    organismKey: string;
  } | null>(null);
  const detachedInspectorSnapshotRef = useRef<DetachedInspectorSnapshot | null>(
    null,
  );

  const health = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => getHealth(signal),
    refetchInterval: 15_000,
    retry: false,
  });
  const projectSummaries = useQuery({
    queryKey: ["project_summaries"],
    queryFn: ({ signal }) => getProjectSummaries(signal),
  });
  const selectedProjectQuery = useQuery({
    queryKey: ["project", selectedProjectId],
    queryFn: ({ signal }) => getProject(selectedProjectId as string, signal),
    enabled: selectedProjectId !== null,
  });
  const persistedChoice = selectedProjectQuery.data?.study_preferences;
  const study = useMemo<StudyChoice | null>(
    () =>
      persistedChoice
        ? {
            task: persistedChoice.task,
            intent: persistedChoice.intent,
            modelId: persistedChoice.model_id ?? undefined,
            datasetId: persistedChoice.dataset_id ?? undefined,
          }
        : null,
    [persistedChoice],
  );
  const progress = useStudyProgress(selectedProjectId, study);
  const { mutate: persistChoice, error: studySaveError } = useMutation({
    scope: { id: "study-choices-" + selectedProjectId },
    mutationFn: ({ id, value }: { id: string; value: StudyChoice | null }) =>
      request<Project>("/projects/" + id, {
        method: "PATCH",
        body: JSON.stringify({
          study_preferences: value
            ? {
                task: value.task,
                intent: value.intent,
                dataset_id: value.datasetId ?? null,
                model_id: value.modelId ?? null,
              }
            : null,
        }),
      }),
    onSuccess: (project) =>
      queryClient.setQueryData(["project", project.id], project),
  });
  useEffect(() => {
    if (selectedProjectId && study)
      void queryClient.invalidateQueries({
        queryKey: ["study-progress", selectedProjectId],
      });
  }, [queryClient, activeView, selectedProjectId, study]);
  useEffect(() => {
    const incumbent = progress.data?.incumbent_id;
    if (
      selectedProjectId &&
      study?.intent === "improve" &&
      !study.modelId &&
      incumbent
    ) {
      persistChoice({
        id: selectedProjectId,
        value: { ...study, modelId: incumbent },
      });
    }
  }, [selectedProjectId, study, progress.data?.incumbent_id, persistChoice]);
  const createMutation = useMutation({
    mutationFn: () =>
      createProject({
        name: projectName,
        description,
        template: "blank",
        study_preferences: guideCreation
          ? { task: newStudy.task, intent: newStudy.intent }
          : null,
      }),
    onSuccess: async (created) => {
      setShowCreate(false);
      setProjectName("");
      setDescription("");

      switchProject(created.id);
      setNewStudy(defaultStudy);
      setGuideCreation(true);
      queryClient.setQueryData(["project", created.id], created);
      await queryClient.invalidateQueries({ queryKey: ["project_summaries"] });
    },
  });
  const archiveMutation = useMutation({
    mutationFn: (projectId: string) => archiveProject(projectId),
    onSuccess: async () => {
      setSelectedProjectId(null);
      setEditorLaunch(null);
      await queryClient.invalidateQueries({ queryKey: ["project_summaries"] });
    },
  });

  const selectedProjectSummary = useMemo(
    () =>
      projectSummaries.data?.find(
        (project) => project.id === selectedProjectId,
      ) ?? null,
    [projectSummaries.data, selectedProjectId],
  );
  const selectedProject = selectedProjectQuery.data ?? null;

  useEffect(() => {
    if (!focusLauncherAfterWelcome || showOnboarding) return;
    if (showCreate || selectedProjectId || activeView !== "gallery") {
      setFocusLauncherAfterWelcome(false);
      return;
    }
    if (projectSummaries.isPending || projectSummaries.isFetching) return;
    // Preserve focus when the researcher moved while summaries were loading.
    if (document.activeElement === document.body) {
      const launcher = mainContentRef.current;
      const action =
        launcher?.querySelector<HTMLButtonElement>(
          ".rv-project-launcher-open",
        ) ??
        launcher?.querySelector<HTMLButtonElement>(
          ".rv-launcher-actions button",
        );
      action?.focus();
    }
    setFocusLauncherAfterWelcome(false);
  }, [
    activeView,
    focusLauncherAfterWelcome,
    projectSummaries.isFetching,
    projectSummaries.isPending,
    selectedProjectId,
    showCreate,
    showOnboarding,
  ]);

  useEffect(() => {
    if (!focusWorkspaceAfterWelcome || showOnboarding) return;
    setFocusWorkspaceAfterWelcome(null);
    if (activeView !== focusWorkspaceAfterWelcome) return;
    if (activeView === "system") {
      systemSurfaceRef.current?.focus();
    } else {
      const main = mainContentRef.current;
      const control = main?.querySelector<HTMLElement>(
        ".rv-project-nav-items [aria-selected='true'], button[aria-label='Show project navigation']",
      );
      (control ?? main)?.focus();
    }
  }, [activeView, focusWorkspaceAfterWelcome, showOnboarding]);

  useEffect(() => {
    setInferenceSelectedImageIds([]);
    setFocusedGalleryImageId(null);
    setSelectedReviewQueueId(null);
    setScheduledRunId(null);
    setWorkflowQueue(null);
    setVideoWorkspaceContext(null);
    setVideoWorkspaceCommand(null);

    if (!selectedProjectId) {
      setWorkspacePresetId("annotation");
      return;
    }
    const saved = window.localStorage.getItem(
      `reefvision.ui.workspace-preset.${selectedProjectId}.v1`,
    );
    setWorkspacePresetId(
      workspacePreset((saved ?? "annotation") as WorkspacePresetId).id,
    );
  }, [selectedProjectId]);

  useEffect(() => {
    if (activeView !== "workflows") setScheduledRunId(null);
  }, [activeView]);

  const handleInferenceSelectionChange = useCallback((imageIds: string[]) => {
    setInferenceSelectedImageIds(imageIds);
  }, []);

  const handleFocusedGalleryImageChange = useCallback(
    (imageId: string | null) => {
      setFocusedGalleryImageId(imageId);
    },
    [],
  );

  const handleSelectedReviewQueueChange = useCallback(
    (queueId: string | null) => {
      setSelectedReviewQueueId(queueId);
    },
    [],
  );

  function openProjectQueue(queueId: string, datasetVersionId?: string) {
    if (!selectedProject) return;
    setWorkflowQueue({
      projectId: selectedProject.id,
      queueId,
      datasetVersionId,
    });
    setActiveView("review_queue");
  }

  const handleOpenReviewItem = useCallback(
    (item: ReviewQueueItem) => {
      if (preventQcNavigation()) return;
      setEditorLaunch({
        imageId: item.image_id,
        returnLabel: "Back to Review Queue",
        contextTitle: `Review score ${item.score.toFixed(2)}`,
        contextDescription:
          item.reason_summary ?? "This image was ranked for human review.",
      });
    },
    [preventQcNavigation],
  );

  const handleVideoWorkspaceContextChange = useCallback(
    (context: VideoWorkspaceContext | null) => {
      setVideoWorkspaceContext(context);
    },
    [],
  );

  const handleVideoSelect = useCallback((videoId: string) => {
    videoWorkspaceCommandSequenceRef.current += 1;
    setVideoWorkspaceCommand({
      id: videoWorkspaceCommandSequenceRef.current,
      type: "select_video",
      videoId,
    });
  }, []);

  const handleVideoFrameChange = useCallback((frameIndex: number) => {
    videoWorkspaceCommandSequenceRef.current += 1;
    setVideoWorkspaceCommand({
      id: videoWorkspaceCommandSequenceRef.current,
      type: "seek_frame",
      frameIndex,
    });
  }, []);

  const handleVideoTrackChange = useCallback((trackId: string) => {
    videoWorkspaceCommandSequenceRef.current += 1;
    setVideoWorkspaceCommand({
      id: videoWorkspaceCommandSequenceRef.current,
      type: "select_track",
      trackId,
    });
  }, []);

  const handlePoseModelSelect = useCallback((modelId: string) => {
    videoWorkspaceCommandSequenceRef.current += 1;
    setVideoWorkspaceCommand({
      id: videoWorkspaceCommandSequenceRef.current,
      type: "select_model",
      modelId,
    });
    setActiveView("video");
  }, []);

  const handleVideoWorkspaceCommandHandled = useCallback(
    (commandId: number) => {
      setVideoWorkspaceCommand((current) =>
        current?.id === commandId ? null : current,
      );
    },
    [],
  );

  function selectWorkspacePreset(presetId: WorkspacePresetId): void {
    if (preventQcNavigation()) return;
    const preset = workspacePreset(presetId);
    setWorkspacePresetId(preset.id);
    if (selectedProjectId) {
      window.localStorage.setItem(
        `reefvision.ui.workspace-preset.${selectedProjectId}.v1`,
        preset.id,
      );
    }
    if (preset.id !== "custom") {
      setActiveView(preset.defaultView);
    }
  }

  function submitProject(event: FormEvent) {
    event.preventDefault();
    createMutation.mutate();
  }

  function dismissOnboardingPermanently() {
    window.localStorage.setItem(ONBOARDING_DISMISS_KEY, "true");
    setOfferGuide(false);
    setShowOnboarding(false);
  }

  function openSystemStatus() {
    if (preventQcNavigation()) return false;
    setUpdatesFocus(0);
    setEditorLaunch(null);
    setActiveView("system");
    return true;
  }

  function openOnboardingWorkspace(workspace: OnboardingWorkspace) {
    if (workspace === "system" || workspace === "updates") {
      if (!openSystemStatus()) return false;
      if (workspace === "updates") setUpdatesFocus(Date.now());
    } else {
      if (!navigateToView(workspace)) return false;
      setEditorLaunch(null);
    }
    setFocusWorkspaceAfterWelcome(workspace);
    return true;
  }

  const activeProjectGroup = workspaceFor(activeView);
  const activeProjectItem = activeProjectGroup?.items.find(
    (item) =>
      item.id === (activeView === "research_ecology" ? "ecology" : activeView),
  );
  const [inferenceLaunch, setInferenceLaunch] = useState<{
    project: string;
    modelId?: string;
  } | null>(null);
  function openPrediction(modelId?: string, fromStudy = false) {
    setInferenceLaunch(
      selectedProjectId ? { project: selectedProjectId, modelId } : null,
    );
    navigateToView("gallery", fromStudy);
  }
  useEffect(() => {
    if (activeView !== "gallery") setInferenceLaunch(null);
  }, [activeView]);
  function switchProject(id: string | null) {
    if (preventQcNavigation()) return;

    setStudyAction(null);
    setImportRequest(0);
    setDatasetHandoff(null);
    setStudyRunId(undefined);
    setSelectedProjectId(id);
    setEditorLaunch(null);
    setInferenceSelectedImageIds([]);
    setFocusedGalleryImageId(null);
    setSelectedReviewQueueId(null);
    setVideoWorkspaceContext(null);
    setVideoWorkspaceCommand(null);
    setTrainingCatalogModelId(null);
    setPoseArchitecture(null);
    setClassificationArchitecture(null);
    setResearchGraph(null);
    setActiveView(id ? "overview" : "gallery");
  }

  function changeStudy(value: StudyChoice | null) {
    if (!selectedProjectId) return;
    persistChoice({ id: selectedProjectId, value });
    setDatasetHandoff(null);
    setStudyRunId(undefined);
    setStudyAction(null);
    setGuidedView(null);
    setImportRequest(0);
  }
  function openStudyAction(action: StudyAction) {
    if (!study || preventQcNavigation()) return;
    if (action === "round" && study.task !== "pose" && !progress.data) return;
    setStudyAction(action);
    setEditorLaunch(null);
    function show(view: ProjectView) {
      setGuidedView(view);
      navigateToView(view, true);
    }
    if (study.task === "pose") {
      show("pose_review");
      return;
    }
    if (action === "round") {
      setRoundHandoff({
        task: study.task,
        modelId: study.modelId ?? progress.data?.model_id ?? null,
        versionId: progress.data?.dataset_id ?? null,
        roundId: progress.data?.round_id ?? null,
      });
      show("active_learning");
      return;
    }
    if (action === "inference") {
      setGuidedView("gallery");
      openPrediction(progress.data?.model_id ?? undefined, true);
      return;
    }
    if (action === "importLabels") {
      setImportRequest((i) => i + 1);
      show("gallery");
      return;
    }
    if (action === "model" && study.intent !== "train") {
      show("models");
      return;
    }
    if (
      action === "train" ||
      action === "evaluate" ||
      action === "model" ||
      action === "register"
    ) {
      const draftId =
        study.intent === "improve"
          ? progress.data?.round_training_draft_id
          : null;
      setStudyRunId(progress.data?.train_run_id ?? undefined);
      setGuidedDraft(
        draftId && selectedProjectId
          ? { project: selectedProjectId, id: draftId }
          : null,
      );
      setTrainingCatalogModelId(null);
      show("training");
      return;
    }
    const destinations = {
      media: "gallery",
      labels: "classes",
      review: "annotate",
      quality: "quality_control",
      dataset: "versions",
      export: "versions",
    } as const;
    show(destinations[action]);
  }
  const guideProps = selectedProjectId
    ? {
        projectId: selectedProjectId,
        choice: study,
        data: progress.data,
        failed: progress.isError,
        currentAction:
          activeView === guidedView ? (studyAction ?? undefined) : undefined,
        onRetry: () => void progress.refetch(),
        onAction: openStudyAction,
        onChange: changeStudy,
        onOverview: () => navigateToView("overview"),
      }
    : null;
  const selectedStudyDataset =
    progress.data?.round_dataset_id ??
    study?.datasetId ??
    progress.data?.dataset_id;
  const poseStep =
    studyAction === "labels" && study?.intent === "import"
      ? "inference"
      : studyAction === "register"
        ? "train"
        : studyAction === "model"
          ? study?.intent === "train"
            ? "train"
            : "model"
          : studyAction === "export"
            ? "dataset"
            : studyAction === "quality"
              ? "review"
              : studyAction === "importLabels"
                ? undefined
                : (studyAction ?? undefined);
  const detachedInspectorSnapshot =
    useMemo<DetachedInspectorSnapshot | null>(() => {
      if (!selectedProject || activeView === "system") {
        return null;
      }

      return {
        projectId: selectedProject.id,
        projectName: selectedProject.name,
        contextTitle: activeProjectItem?.label ?? "Project workspace",
        contextDescription:
          activeProjectItem?.description ??
          "Work with project data, models, review, and reproducible outputs.",
        activeView: inspectorView(activeView),
        initialInferenceModelId:
          activeView === "gallery" &&
          inferenceLaunch?.project === selectedProject.id
            ? inferenceLaunch.modelId
            : undefined,
        activePreset: workspacePresetId,
        activeClassCount: selectedProject.label_classes.filter(
          (item) => item.is_active,
        ).length,
        annotationType: selectedProject.default_annotation_type,
        inferenceSelectedImageIds,
        focusedImageId: focusedGalleryImageId,
        selectedReviewQueueId,
        videoWorkspaceContext,
      };
    }, [
      activeProjectItem,
      inferenceLaunch,
      activeView,
      focusedGalleryImageId,
      inferenceSelectedImageIds,
      selectedProject,
      selectedReviewQueueId,
      videoWorkspaceContext,
      workspacePresetId,
    ]);

  useEffect(() => {
    detachedInspectorSnapshotRef.current = detachedInspectorSnapshot;

    if (!detachedInspectorSnapshot || typeof BroadcastChannel === "undefined") {
      return;
    }

    const channel = new BroadcastChannel(
      detachedPanelChannelName(detachedInspectorSnapshot.projectId),
    );

    const message: DetachedInspectorMessage = {
      kind: "snapshot",
      projectId: detachedInspectorSnapshot.projectId,
      snapshot: detachedInspectorSnapshot,
    };

    channel.postMessage(message);
    channel.close();
  }, [detachedInspectorSnapshot]);

  useEffect(() => {
    if (!selectedProject || typeof BroadcastChannel === "undefined") {
      return;
    }

    const projectId = selectedProject.id;
    const channel = new BroadcastChannel(detachedPanelChannelName(projectId));

    const receive = (event: MessageEvent<unknown>) => {
      if (!isDetachedInspectorMessage(event.data)) {
        return;
      }

      if (event.data.projectId !== projectId) {
        return;
      }

      if (event.data.kind === "ready") {
        const snapshot = detachedInspectorSnapshotRef.current;

        if (snapshot && snapshot.projectId === projectId) {
          const response: DetachedInspectorMessage = {
            kind: "snapshot",
            projectId,
            snapshot,
          };

          channel.postMessage(response);
        }

        return;
      }

      if (event.data.kind !== "command") {
        return;
      }

      const command = event.data.command;

      switch (command.type) {
        case "navigate":
          if (command.view !== activeView && preventQcNavigation()) break;
          setEditorLaunch(null);
          setActiveView(command.view);
          break;

        case "open_measurements":
          if (preventQcNavigation()) break;
          setEditorLaunch({
            imageId: command.imageId,
            returnLabel: "Back to morphometrics",
            contextTitle: "Morphometrics & scale calibration",
            contextDescription:
              "Review masks, calibration, measurements, and skeleton-derived morphology.",
            initialWorkspace: "masks",
          });
          break;

        case "open_review_item":
          handleOpenReviewItem(command.item);
          break;

        case "video_select":
          handleVideoSelect(command.videoId);
          break;

        case "video_frame":
          handleVideoFrameChange(command.frameIndex);
          break;

        case "video_track":
          handleVideoTrackChange(command.trackId);
          break;

        case "dock":
          // ProjectWorkbenchShell owns local layout
          // state and handles this same channel event.
          break;
      }
    };

    channel.addEventListener("message", receive);

    return () => {
      channel.removeEventListener("message", receive);
      channel.close();
    };
  }, [
    handleOpenReviewItem,
    handleVideoFrameChange,
    handleVideoSelect,
    handleVideoTrackChange,
    activeView,
    preventQcNavigation,
    selectedProject,
  ]);

  return (
    <main className="app-shell">
      {confirmationDialog}
      <a className="rv-skip-link" href="#reefvision-main-content">
        Skip to main content
      </a>
      <header className="rv-global-bar">
        <div className="rv-global-brand">
          <span className="rv-brand-mark" aria-hidden="true">
            RV
          </span>
          <h1>ReefVision</h1>
        </div>
        <select
          title={selectedProject?.name ?? "All projects"}
          className="rv-project-switch"
          aria-label="Current project"
          value={selectedProjectId ?? ""}
          onChange={(e) => switchProject(e.target.value || null)}
        >
          <option value="">All projects</option>
          {projectSummaries.data?.map((p) => (
            <option value={p.id} key={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <div className="rv-global-actions">
          {selectedProject && <FindTool onOpen={navigateToView} />}
          {selectedProject && (
            <ProjectJobs
              projectId={selectedProject.id}
              onOpen={() => navigateToView("compute")}
            />
          )}
          <details className="rv-global-menu">
            <summary>Tools &amp; help</summary>
            <div>
              <button
                type="button"
                className="secondary"
                onClick={() => setShowOnboarding(true)}
              >
                Help
              </button>
              <button
                type="button"
                className="secondary"
                onClick={openShortcuts}
              >
                Keyboard shortcuts
              </button>
              <button
                type="button"
                className="secondary"
                onClick={openSystemStatus}
              >
                System status
              </button>
              <SegmentationExportLauncher editorOpen={editorLaunch !== null} />
              {selectedProject && !editorLaunch && (
                <ReefVisionAssistant
                  project={selectedProject}
                  activeView={activeView}
                  onNavigate={(view) => navigateToView(view as ProjectView)}
                />
              )}
            </div>
          </details>
          <div className="api-status" aria-live="polite">
            <StatusBadge
              status={
                health.isPending
                  ? "pending"
                  : health.isError
                    ? "unavailable"
                    : "ready"
              }
              label={
                health.isPending
                  ? "Connecting"
                  : health.isError
                    ? "Service unavailable"
                    : `Local service ${health.data?.version}`
              }
            />
          </div>
        </div>
      </header>

      <section
        id="reefvision-main-content"
        ref={mainContentRef}
        className="rv-phase12-surface"
        tabIndex={-1}
      >
        {!selectedProjectId && activeView !== "system" && (
          <ProjectLauncher
            offerGuide={offerGuide}
            projects={projectSummaries.data ?? []}
            libraryStatus={projectSummaries.status}
            libraryError={projectSummaries.error}
            onRetryLibrary={() => void projectSummaries.refetch()}
            version={health.data?.version ?? applicationVersion}
            serviceState={
              health.isPending
                ? "pending"
                : health.isError
                  ? "unavailable"
                  : "ready"
            }
            onCreateProject={() => setShowCreate(true)}

            onOpenProject={switchProject}
            onImportPackage={() => {
              setShowImport(true);
            }}
            onOpenSystem={openSystemStatus}
            onOpenOnboarding={() => setShowOnboarding(true)}
          />
        )}

        {activeView === "system" && !selectedProjectId && (
          <section
            className="rv-system-surface"
            aria-label="System status workspace"
            ref={systemSurfaceRef}
            tabIndex={-1}
          >
            <SystemPanel
              density={density}
              onDensityChange={setDensity}
              onOpenShortcuts={openShortcuts}
              updatesFocus={updatesFocus}
              onOpenOnboarding={() => setShowOnboarding(true)}
            />
          </section>
        )}

        {selectedProjectId &&
          !selectedProject &&
          selectedProjectQuery.isPending && (
            <div className="rv-system-surface">
              <LoadingState
                title={`Opening ${selectedProjectSummary?.name ?? "project"}`}
                description="Loading classes, settings, and workspace details."
              />
            </div>
          )}

        {selectedProjectId && selectedProjectQuery.error && (
          <div className="rv-system-surface">
            <ErrorState
              title="The requested project could not be loaded"
              message={`${selectedProjectSummary?.name ?? "This project"} is currently unavailable.`}
              error={selectedProjectQuery.error}
              onRetry={() => void selectedProjectQuery.refetch()}
              onBack={() => {
                setSelectedProjectId(null);
                setActiveView("gallery");
              }}
            />
          </div>
        )}

        {selectedProject && (
          <ProjectWorkbenchShell
            project={selectedProject}
            contextTitle={activeProjectItem?.label ?? "Project workspace"}
            contextDescription={
              activeProjectItem?.description ??
              "Work with project data, models, review, and reproducible outputs."
            }
            activePreset={workspacePresetId}
            activeInspectorView={inspectorView(activeView)}
            onPresetChange={selectWorkspacePreset}
            onHome={() => {
              if (preventQcNavigation()) return;
              setSelectedProjectId(null);
              setEditorLaunch(null);
              setActiveView("gallery");
            }}
            onSystem={openSystemStatus}
            onArchive={async () => {
              if (preventQcNavigation()) return;
              if (
                await confirm({
                  title: "Archive project?",
                  message: `Hide “${selectedProject.name}” from the project launcher? Its files and research records will be retained.`,
                  confirmLabel: "Archive project",
                  destructive: true,
                })
              ) {
                archiveMutation.mutate(selectedProject.id);
              }
            }}
            inspector={
              <ScientistWorkspaceInspector
                activeView={inspectorView(activeView)}
                activePreset={workspacePresetId}
                activeClassCount={
                  selectedProject.label_classes.filter((item) => item.is_active)
                    .length
                }
                annotationType={selectedProject.default_annotation_type}
                projectId={selectedProject.id}
                initialInferenceModelId={
                  inferenceLaunch?.project === selectedProject.id
                    ? inferenceLaunch.modelId
                    : undefined
                }
                inferenceSelectedImageIds={inferenceSelectedImageIds}
                focusedImageId={focusedGalleryImageId}
                selectedReviewQueueId={selectedReviewQueueId}
                videoWorkspaceContext={videoWorkspaceContext}
                onOpenReviewItem={handleOpenReviewItem}
                onVideoSelect={handleVideoSelect}
                onVideoFrameChange={handleVideoFrameChange}
                onVideoTrackChange={handleVideoTrackChange}
                onOpenMeasurements={(imageId) => {
                  if (preventQcNavigation()) return;
                  setEditorLaunch({
                    imageId,
                    returnLabel: "Back to morphometrics",
                    contextTitle: "Morphometrics & scale calibration",
                    contextDescription:
                      "Review masks, calibration, measurements, and skeleton-derived morphology.",
                    initialWorkspace: "masks",
                  });
                }}
                onNavigate={(view) => {
                  if (navigateToView(view)) setEditorLaunch(null);
                }}
              />
            }
            navigation={
              <PrimaryNavigation view={activeView} onOpen={navigateToView} />
            }
            contextNavigation={
              <ContextNavigation view={activeView} onOpen={navigateToView} />
            }
            workspaceLabel={activeProjectGroup?.label}
            inferenceRequest={
              activeView === "gallery" &&
              inferenceLaunch?.project === selectedProject.id
                ? inferenceLaunch
                : undefined
            }
            fullWidth={
              activeView === "overview" ||
              activeView === "analysis" ||
              activeView === "system"
            }
          >
            {studySaveError && (
              <p role="alert">
                Study choices could not be saved. {studySaveError.message}
              </p>
            )}
            {activeView !== "overview" && study && guideProps && (
              <StudyGuide
                key={"study-" + selectedProject.id}
                {...guideProps}
                compact
              />
            )}
            {activeView === "overview" && (
              <ProjectDashboard
                project={selectedProject}
                studyGuide={
                  guideProps && (
                    <StudyGuide key={selectedProject.id} {...guideProps} />
                  )
                }
                onOpen={navigateToView}
              />
            )}
            {activeView === "analysis" && (
              <AnalysisDirectory
                projectId={selectedProject.id}
                onOpen={navigateToView}
              />
            )}
            {activeView === "system" && (
              <section
                aria-label="System status workspace"
                ref={systemSurfaceRef}
                tabIndex={-1}
              >
                <SystemPanel
                  density={density}
                  onDensityChange={setDensity}
                  onOpenShortcuts={openShortcuts}
                  updatesFocus={updatesFocus}
                  onOpenOnboarding={() => setShowOnboarding(true)}
                />
              </section>
            )}
            {(["gallery", "annotate", "morphology"] as ResearchView[]).includes(
              activeView,
            ) && (
              <Gallery
                key={selectedProject.id}
                annotationImportRequest={
                  studyAction === "importLabels" ? importRequest : 0
                }
                project={selectedProject}
                purpose={activeView === "gallery" ? "media" : "annotation"}
                onOpenPoseSource={(videoId) => {
                  handleVideoSelect(videoId);
                  setActiveView("pose_review");
                }}
                onInferenceSelectionChange={handleInferenceSelectionChange}
                onFocusedImageChange={handleFocusedGalleryImageChange}
                onOpenAnnotation={(imageId) =>
                  setEditorLaunch({
                    imageId,
                    returnLabel:
                      activeView === "morphology"
                        ? "Back to morphology"
                        : "Back to gallery",
                    initialWorkspace:
                      activeView === "morphology" ||
                      (activeView === "annotate" && study?.task === "segment")
                        ? "masks"
                        : undefined,
                  })
                }
              />
            )}
            {activeView === "versions" && (
              <DatasetVersionsPanel
                key={
                  selectedProject.id +
                  "-versions-" +
                  (studyAction === "export" ? (selectedStudyDataset ?? "") : "")
                }
                initialVersionId={
                  studyAction === "export"
                    ? (selectedStudyDataset ?? undefined)
                    : undefined
                }
                project={selectedProject}
                onTrainDataset={(id, suggestedTask) => {
                  if (study) changeStudy({ ...study, datasetId: id });
                  setDatasetHandoff({
                    projectId: selectedProject.id,
                    task:
                      study?.task === "segment"
                        ? "segment"
                        : study?.task === "detect"
                          ? "detect"
                          : suggestedTask,
                    datasetVersionId: id,
                  });
                  setStudyAction("train");
                  setGuidedView("training");
                  setGuidedDraft(null);
                  setTrainingCatalogModelId(null);
                  navigateToView("training", true);
                }}
              />
            )}
            {activeView === "acquisition_sources" && (
              <AcquisitionSourcesWorkspace
                key={selectedProject.id}
                projectId={selectedProject.id}
              />
            )}
            {activeView === "field_capture" && (
              <FieldCaptureWorkspace
                key={selectedProject.id}
                projectId={selectedProject.id}
                onOpenQC={() => setActiveView("quality_control")}
                onOpenWorkflow={() => setActiveView("workflows")}
              />
            )}
            {activeView === "project_assets" && (
              <ProjectAssetsWorkspace
                key={selectedProject.id}
                projectId={selectedProject.id}
                onOpenWorkflow={() => setActiveView("workflows")}
              />
            )}
            {activeView === "interoperability" && (
              <InteroperabilityWorkspace project={selectedProject} />
            )}
            {(activeView === "environmental_context" ||
              environmentProjectId === selectedProject.id) && (
              <div hidden={activeView !== "environmental_context"}>
                <EnvironmentalContextPanel
                  key={selectedProject.id}
                  project={selectedProject}
                />
              </div>
            )}
            {activeView === "computed_metrics" && (
              <ComputedMetricsPanel
                key={selectedProject.id}
                project={selectedProject}
              />
            )}
            {(activeView === "ecology" ||
              activeView === "research_ecology") && (
              <EcologyWorkspace
                key={selectedProject.id}
                projectId={selectedProject.id}
                classes={selectedProject.label_classes}
                onOpenWorkflow={() => setActiveView("workflows")}
                onOpenReviewerLab={() => setActiveView("reviewer_lab")}
                initialPoseOrganism={
                  poseOrganismOrigin?.projectId === selectedProject.id
                    ? poseOrganismOrigin.organismKey
                    : undefined
                }
                onOpenPoseEvidence={(evidence, organismKey) => {
                  setPoseOrganismOrigin({
                    projectId: selectedProject.id,
                    organismKey,
                  });
                  videoWorkspaceCommandSequenceRef.current += 1;
                  setVideoWorkspaceCommand({
                    id: videoWorkspaceCommandSequenceRef.current,
                    type: "open_pose_evidence",
                    ...evidence,
                  });
                  setActiveView("video");
                }}
                onOpenVideo={(videoId) => {
                  handleVideoSelect(videoId);
                  setActiveView("video");
                }}
              />
            )}
            {activeView === "multimodal" && (
              <MultimodalWorkspace
                key={selectedProject.id}
                projectId={selectedProject.id}
              />
            )}
            {activeView === "reproducibility" && (
              <ReproducibilityWorkspace
                key={selectedProject.id}
                projectId={selectedProject.id}
                onOpenProject={(projectId) => {
                  switchProject(projectId);
                  setActiveView("reproducibility");
                  void queryClient.invalidateQueries({
                    queryKey: ["project_summaries"],
                  });
                }}
                onOpenWorkflow={(graph) => {
                  setResearchGraph(graph);
                  setActiveView("workflows");
                }}
              />
            )}
            {activeView === "monitoring" && (
              <MonitoringWorkspace
                key={selectedProject.id}
                projectId={selectedProject.id}
                onOpenWorkflow={() => setActiveView("workflows")}
              />
            )}
            {activeView === "study_design" && (
              <StudyDesignWorkspace
                key={selectedProject.id}
                projectId={selectedProject.id}
              />
            )}
            {activeView === "scientific_heatmaps" && (
              <ScientificHeatmapsPanel
                key={selectedProject.id}
                project={selectedProject}
              />
            )}
            {activeView === "classification" && (
              <ClassificationWorkspace
                project={selectedProject}
                initialArchitecture={classificationArchitecture}
              />
            )}
            {activeView === "compute" && (
              <ComputeWorkspace
                key={selectedProject.id}
                projectId={selectedProject.id}
              />
            )}
            {activeView === "advanced_providers" && (
              <AdvancedProviderWorkspace
                project={selectedProject}
                onOpenPluginWorkflow={(graph) => {
                  if (graph.project_id !== selectedProject.id) return;
                  setResearchGraph(graph);
                  setScheduledRunId(null);
                  setActiveView("workflows");
                }}
              />
            )}
            {activeView === "workflow_schedules" && (
              <WorkflowSchedulesWorkspace
                projectId={selectedProject.id}
                onOpenWorkflowGraph={(graph) => {
                  if (graph.project_id !== selectedProject.id) return;
                  setResearchGraph(graph);
                  setScheduledRunId(null);
                  setActiveView("workflows");
                }}
                onOpenWorkflowRun={(runId, graph) => {
                  setResearchGraph(
                    graph?.project_id === selectedProject.id ? graph : null,
                  );
                  setScheduledRunId(runId);
                  setActiveView("workflows");
                }}
              />
            )}
            {activeView === "workflows" && (
              <WorkflowGraphWorkspace
                key={selectedProject.id}
                project={selectedProject}
                initialPoseArchitecture={poseArchitecture}
                initialRunId={scheduledRunId}
                initialGraph={
                  researchGraph?.project_id === selectedProject.id
                    ? researchGraph.graph_json
                    : undefined
                }
                onSelectSavedRevision={(record) =>
                  setAutomationRevision({
                    projectId: record.project_id,
                    openedFromId: researchGraph?.id,
                    recordId: record.id,
                  })
                }
                onOpenScience={setActiveView}
                onOpenPoseReview={(target) => {
                  setScheduledRunId(target.runId);
                  setWorkflowReviewOrigin(selectedProject.id);
                  setVideoWorkspaceCommand({
                    id: ++videoWorkspaceCommandSequenceRef.current,
                    type: "open_workflow_pose_review",
                    ...target,
                  });
                  setActiveView("video");
                }}
                onOpenReviewQueue={openProjectQueue}
              />
            )}
            {(
              ["video", "video_collection", "pose_review"] as ResearchView[]
            ).includes(activeView) && (
              <>
                {workflowReviewOrigin === selectedProject.id && (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      setWorkflowReviewOrigin(null);
                      setActiveView("workflows");
                    }}
                  >
                    Back to workflow review
                  </button>
                )}
                {poseOrganismOrigin?.projectId === selectedProject.id && (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => setActiveView("ecology")}
                  >
                    Back to organism {poseOrganismOrigin.organismKey}
                  </button>
                )}
                <VideoTrackingWorkspace
                  guidedStudy={
                    study?.task === "pose" && activeView === "pose_review"
                  }
                  studyStep={study?.task === "pose" ? poseStep : undefined}
                  studyModelId={
                    study?.task === "pose" && activeView === "pose_review"
                      ? (study.modelId ?? progress.data?.model_id ?? undefined)
                      : undefined
                  }
                  entryIntent={
                    activeView === "pose_review"
                      ? "pose"
                      : activeView === "video_collection"
                        ? "media"
                        : "tracking"
                  }
                  project={selectedProject}
                  onWorkspaceContextChange={handleVideoWorkspaceContextChange}
                  workspaceCommand={videoWorkspaceCommand}
                  onWorkspaceCommandHandled={handleVideoWorkspaceCommandHandled}
                />
                <VideoTrackExchangePanel project={selectedProject} />
              </>
            )}
            {activeView === "active_learning" && (
              <ActiveLearningWorkspace
                studyContext={
                  studyAction === "round" ? roundHandoff : undefined
                }
                onOpenPredictionWorkspace={openPrediction}
                onOpenPoseWorkspace={() => navigateToView("pose_review")}
                key={JSON.stringify([
                  selectedProject.id,
                  studyAction === "round" ? roundHandoff : null,
                ])}
                project={selectedProject}
                onOpenTrainingDraft={(id) => {
                  setGuidedDraft({ project: selectedProject.id, id });
                  setTrainingCatalogModelId(null);
                  setActiveView("training");
                }}
                onOpenReviewQueue={openProjectQueue}
              />
            )}
            {activeView === "model_comparison" && (
              <ModelComparisonWorkspace
                key={selectedProject.id}
                projectId={selectedProject.id}
                onWorkflow={() => setActiveView("workflows")}
                onOpen={(kind, id, frame, seconds) => {
                  if (kind === "image") {
                    setEditorLaunch({
                      imageId: id,
                      returnLabel: "Back to model comparison",
                      contextTitle: "Paired comparison evidence",
                    });
                  } else {
                    setVideoWorkspaceCommand({
                      id: ++videoWorkspaceCommandSequenceRef.current,
                      type: "open_comparison_frame",
                      videoId: id,
                      frameIndex: frame,
                      seconds,
                    });
                    setActiveView("video");
                  }
                }}
              />
            )}
            {activeView === "models" && (
              <ModelManager
                guidedRegistration={
                  studyAction === "model" &&
                  study?.intent !== "train" &&
                  study?.task !== "pose"
                    ? study?.task
                    : undefined
                }
                onOpenPredictionWorkspace={openPrediction}
                project={selectedProject}
                onTrainPoseArchitecture={(architecture) => {
                  setPoseArchitecture(architecture);
                  setActiveView("workflows");
                }}
                onTrainClassificationArchitecture={(architecture) => {
                  setClassificationArchitecture(architecture);
                  setActiveView("classification");
                }}
                onSelectCatalogModel={(catalogId) => {
                  setTrainingCatalogModelId(catalogId);
                  setActiveView("training");
                }}
                onUsePoseModel={handlePoseModelSelect}
                onOpenComparisonImage={(imageId) =>
                  setEditorLaunch({
                    imageId,
                    returnLabel: "Back to count comparison",
                    contextTitle: "Static comparison source",
                    contextDescription:
                      "The comparison counts and reviewed revisions come from the frozen dataset version.",
                  })
                }
              />
            )}
            {activeView === "training" && (
              <TrainingWorkspace
                project={selectedProject}
                initialRunId={studyRunId}
                firstStudy={
                  !guidedDraft && !trainingCatalogModelId
                    ? guidedView === "training" &&
                      study &&
                      study.task !== "pose" &&
                      selectedStudyDataset
                      ? {
                          task: study.task,
                          datasetVersionId: selectedStudyDataset,
                          initialModelId:
                            study.intent === "improve"
                              ? (study.modelId ??
                                progress.data?.model_id ??
                                undefined)
                              : undefined,
                        }
                      : datasetHandoff?.projectId === selectedProject.id
                        ? datasetHandoff
                        : undefined
                    : undefined
                }
                onOpenPredictionWorkspace={openPrediction}
                initialDraftId={
                  guidedDraft?.project === selectedProject.id
                    ? guidedDraft.id
                    : null
                }
                initialCatalogModelId={trainingCatalogModelId}
                onCatalogSelectionConsumed={() =>
                  setTrainingCatalogModelId(null)
                }
              />
            )}
            {activeView === "quality_control" && (
              <QualityControlDashboard
                project={selectedProject}
                onOpenImage={(issue: QualityControlIssue) =>
                  setEditorLaunch({
                    imageId: issue.image_id as string,
                    returnLabel: "Back to Quality Control",
                    contextTitle: issue.title,
                    contextDescription: issue.explanation,
                    highlightAnnotationIds: issue.annotation_ids_json,
                    highlightPredictionIds: issue.prediction_ids_json,
                  })
                }
              />
            )}
            {activeView === "reviewer_lab" && (
              <ReviewerLab
                key={selectedProject.id}
                projectId={selectedProject.id}
                onOpenWorkflow={() => setActiveView("workflows")}
              />
            )}
            {activeView === "review_queue" && (
              <>
                {qcNavigationBlocked && (
                  <p role="alert" className="form-error">
                    Resolve any uncertain audit request and close reviewer
                    coordination before leaving the review queue.
                  </p>
                )}
                <ReviewQueueDashboard
                  project={selectedProject}
                  initialQueue={
                    workflowQueue?.projectId === selectedProject.id
                      ? workflowQueue
                      : undefined
                  }
                  onOpenImage={handleOpenReviewItem}
                  onSelectedQueueChange={handleSelectedReviewQueueChange}
                  onCoordinationOpenChange={handleQcCoordinationChange}
                />
              </>
            )}
            {activeView === "classes" && (
              <ClassManagerPanel project={selectedProject} />
            )}
          </ProjectWorkbenchShell>
        )}
      </section>

      {showCreate && (
        <div className="modal-backdrop" role="presentation">
          <section
            className="modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="new-project-title"
          >
            <div className="section-heading">
              <h2 id="new-project-title">Create project</h2>
              <button
                type="button"
                className="icon-button"
                aria-label="Close create-project dialog"
                onClick={() => setShowCreate(false)}
              >
                Close
              </button>
            </div>
            <form onSubmit={submitProject}>
              <label>
                Project name
                <input
                  required
                  autoFocus
                  value={projectName}
                  onChange={(event) => setProjectName(event.target.value)}
                />
              </label>
              <label>
                Description
                <textarea
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                />
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={guideCreation}
                  onChange={(e) => setGuideCreation(e.target.checked)}
                />
                Use guided study
              </label>
              {guideCreation && (
                <StudyFields choice={newStudy} onChange={setNewStudy} />
              )}
              <div className="rv-project-baseline-note">
                <strong>Empty class list</strong>
                <p>
                  {guideCreation && newStudy.task === "pose"
                    ? "Define your study animal and its anatomical landmarks in ReefPose after creating the project."
                    : guideCreation && newStudy.intent === "import"
                      ? "Register your model to read its class names. Check how they map to your study before running inference."
                      : "Add the classes you observe in your study or bring them in with an existing annotation file."}
                </p>
              </div>
              <div className="modal-actions">
                <button
                  type="button"
                  className="secondary"
                  onClick={() => setShowCreate(false)}
                >
                  Cancel
                </button>
                <button type="submit" disabled={createMutation.isPending}>
                  {createMutation.isPending ? "Creating..." : "Create project"}
                </button>
              </div>
              {createMutation.error && (
                <p className="form-error">{createMutation.error.message}</p>
              )}
            </form>
          </section>
        </div>
      )}
      {showImport && (
        <ProjectImportDialog
          onClose={() => setShowImport(false)}
          onImported={(projectId) => {
            setShowImport(false);
            switchProject(projectId);
          }}
        />
      )}
      {showOnboarding && (
        <OnboardingModal
          version={health.data?.version ?? applicationVersion}
          hasProject={Boolean(selectedProject)}
          automationApiBaseUrl={getApiBaseUrl()}
          automationProject={selectedProject ?? undefined}
          preferredWorkflowRevisionId={
            automationRevision &&
            automationRevision.projectId === selectedProject?.id &&
            automationRevision.openedFromId === researchGraph?.id
              ? automationRevision.recordId
              : researchGraph?.project_id === selectedProject?.id
                ? researchGraph?.id
                : undefined
          }
          onStartProject={(action) => {
            if (preventQcNavigation()) return;
            setSelectedProjectId(null);
            setEditorLaunch(null);
            setActiveView("gallery");
            if (action === "create") {
              setShowCreate(true);
            } else {
              setFocusLauncherAfterWelcome(true);
            }
          }}
          onOpenWorkspace={openOnboardingWorkspace}
          onClose={() => setShowOnboarding(false)}
          onDismissPermanently={dismissOnboardingPermanently}
        />
      )}
      {showKeyboardShortcuts && (
        <KeyboardShortcutsDialog
          onClose={() => {
            setShowKeyboardShortcuts(false);
            window.requestAnimationFrame(() => shortcutOpener.current?.focus());
          }}
        />
      )}
      {selectedProject && editorLaunch && (
        <EnhancedAnnotationEditor
          project={selectedProject}
          initialImageId={editorLaunch.imageId}
          launchContext={editorLaunch}
          onClose={() => setEditorLaunch(null)}
        />
      )}
    </main>
  );
}

export function App() {
  const detachedRequest = parseDetachedPanelRequest(window.location.search);

  if (detachedRequest?.panelId === "inspector") {
    return <DetachedInspectorWindow projectId={detachedRequest.projectId} />;
  }

  return <ReefVisionMainApp />;
}
