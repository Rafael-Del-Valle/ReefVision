"""Workflow-native provider-neutral pose training."""

from __future__ import annotations

from collections.abc import Callable
from math import isfinite
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from reefvision.config import Settings
from reefvision.db.models import (
    ExperimentRecord,
    Job,
    ModelRegistration,
    PoseLandmarkSchemaRevision,
    PoseModelSchemaBinding,
    PoseTrainingDataset,
    Project,
    TrainingRun,
    WorkflowArtifact,
    WorkflowRun,
)
from reefvision.domain.errors import ValidationError, WorkflowExecutionCancelled
from reefvision.jobs.pose_training import (
    process_pose_training_job,
)
from reefvision.ml.dependencies import provider_spec
from reefvision.ml.reefpose.constants import REEFPOSE_PROVIDER_VERSION
from reefvision.ml.ultralytics_registry import (
    validate_ultralytics_training_configuration,
)
from reefvision.repositories.jobs import JobRepository
from reefvision.services import (
    workflow_runtime_adapters as runtime_adapters,
)
from reefvision.services.pose_holdouts import protect_existing_guided_holdouts
from reefvision.services.pose_training_exports import PoseTrainingExportService
from reefvision.services.project_exchange_pose_training import recover_imported_pose_training
from reefvision.services.workflow_pose_sources import (
    resolve_frozen_pose_dataset,
    verify_pose_dataset_separation,
)
from reefvision.storage.checkpoint_approvals import require_local_execution_approval
from reefvision.storage.datasets import (
    canonical_json_sha256,
)
from reefvision.storage.models import hash_model_file
from reefvision.storage.projects import (
    resolve_managed_project_path,
)
from reefvision.storage.training import free_training_space_gib, verify_pose_checkpoint_digest

PoseTrainingProcessor = Callable[
    [
        Settings,
        sessionmaker[Session],
        str,
    ],
    bool,
]


POSE_TRAINING_WORKFLOW_NODE_TYPES = {
    "pose_model_training",
}

POSE_WORKFLOW_TRAINING_SNAPSHOT_SCHEMA = "pose-workflow-training-snapshot-0001"


DEFAULT_POSE_TRAINING_CONFIG: dict[str, Any] = {
    "epochs": 50,
    "patience": 20,
    "batch": 8,
    "imgsz": 640,
    "optimizer": "auto",
    "workers": 2,
    "cache": False,
    "plots": True,
}

DEFAULT_REEFPOSE_TRAINING_CONFIG: dict[str, Any] = {
    "epochs": 50,
    "batch": 8,
    "input_height": 256,
    "input_width": 256,
    "base_channels": 32,
    "fpn_channels": None,
    "learning_rate": 3e-4,
    "weight_decay": 1e-4,
    "heatmap_sigma": 2.0,
    "workers": 0,
    "gradient_clip_norm": 5.0,
    "deterministic": True,
}

SUPPORTED_POSE_TRAINING_PROVIDERS = frozenset({"reefpose", "ultralytics"})


def _validate_reefpose_training_configuration(configuration: dict[str, Any]) -> None:
    unknown = sorted(set(configuration) - set(DEFAULT_REEFPOSE_TRAINING_CONFIG))
    if unknown:
        raise ValidationError("Unsupported ReefPose training configuration: " + ", ".join(unknown))
    integer_fields = ("epochs", "batch", "input_height", "input_width", "base_channels", "workers")
    for name in integer_fields:
        value = configuration[name]
        minimum = 0 if name == "workers" else 1
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            raise ValidationError(f"ReefPose training field {name} must be an integer >= {minimum}")
    for name in ("input_height", "input_width"):
        if int(configuration[name]) % 32:
            raise ValidationError(f"ReefPose training field {name} must be divisible by 32")
    fpn_channels = configuration["fpn_channels"]
    if fpn_channels is not None and (
        isinstance(fpn_channels, bool) or not isinstance(fpn_channels, int) or fpn_channels < 4
    ):
        raise ValidationError(
            "ReefPose training field fpn_channels must be null or an integer >= 4"
        )
    for name in ("learning_rate", "heatmap_sigma"):
        value = configuration[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) <= 0:
            raise ValidationError(f"ReefPose training field {name} must be positive")
    weight_decay = configuration["weight_decay"]
    if (
        isinstance(weight_decay, bool)
        or not isinstance(weight_decay, (int, float))
        or float(weight_decay) < 0
    ):
        raise ValidationError("ReefPose training field weight_decay cannot be negative")
    gradient_clip_norm = configuration["gradient_clip_norm"]
    if gradient_clip_norm is not None and (
        isinstance(gradient_clip_norm, bool)
        or not isinstance(gradient_clip_norm, (int, float))
        or float(gradient_clip_norm) <= 0
    ):
        raise ValidationError("ReefPose training field gradient_clip_norm must be null or positive")
    if not isinstance(configuration["deterministic"], bool):
        raise ValidationError("ReefPose training field deterministic must be a boolean")


def _single_payload(
    inputs: dict[
        str,
        list[WorkflowArtifact],
    ],
    port_id: str,
) -> dict[str, Any]:
    artifacts = list(
        inputs.get(
            port_id,
            [],
        )
    )

    if len(artifacts) != 1:
        raise ValidationError(f"Pose Model Training requires exactly one '{port_id}' artifact")

    return dict(artifacts[0].payload_json or {})


def _optional_payload(
    inputs: dict[
        str,
        list[WorkflowArtifact],
    ],
    port_id: str,
) -> dict[str, Any] | None:
    artifacts = list(
        inputs.get(
            port_id,
            [],
        )
    )

    if not artifacts:
        return None

    if len(artifacts) != 1:
        raise ValidationError(f"Pose Model Training accepts at most one '{port_id}' artifact")

    return dict(artifacts[0].payload_json or {})


def _seed_pose_model(
    session: Session,
    settings: Settings,
    *,
    project_id: str,
    payload: dict[str, Any],
    dataset: PoseTrainingDataset,
    provider_id: str = "ultralytics",
) -> ModelRegistration:
    model_id = str(payload.get("model_id") or "")

    if not model_id:
        raise ValidationError("Pose retraining requires a registered seed model")

    model = session.get(
        ModelRegistration,
        model_id,
    )

    if model is None or model.project_id != project_id:
        raise ValidationError("Pose retraining seed does not belong to this project")

    if model.purpose != "detector" or model.task != "pose" or model.provider_name != provider_id:
        raise ValidationError(f"Pose retraining seed must be a registered {provider_id} pose model")

    binding = session.get(
        PoseModelSchemaBinding,
        model.id,
    )

    if binding is None:
        raise ValidationError("Pose retraining seed requires a bound ReefVision landmark schema")

    revision = session.scalar(
        select(PoseLandmarkSchemaRevision).where(
            PoseLandmarkSchemaRevision.schema_id == binding.schema_id,
            PoseLandmarkSchemaRevision.revision == binding.schema_revision,
        )
    )

    if revision is None:
        raise ValidationError("Pose retraining seed schema revision no longer exists")

    if revision.content_hash != dataset.pose_schema_content_hash:
        raise ValidationError(
            "Pose retraining seed landmark schema does not match the frozen training dataset"
        )

    checkpoint = resolve_managed_project_path(
        settings,
        model.managed_path,
    )

    if not checkpoint.is_file():
        raise ValidationError("Pose retraining seed checkpoint is missing")

    actual_sha, _ = hash_model_file(checkpoint)

    if actual_sha != model.sha256:
        raise ValidationError("Pose retraining seed checkpoint checksum changed")
    require_local_execution_approval(settings, model, checkpoint)

    return model


def _completed_workflow_pose_training_run(
    session: Session,
    *,
    project_id: str,
    workflow_run_id: str | None,
    workflow_node_run_id: str | None,
    dataset: PoseTrainingDataset,
    validation_dataset: PoseTrainingDataset | None,
    split_manifest_sha256: str,
    seed_model: ModelRegistration | None,
    architecture: str,
    device: str,
    precision: str,
    random_seed: int | None,
    training_config: dict[str, Any],
    provider_id: str,
) -> TrainingRun | None:
    """Find completed child science created by this exact workflow node."""

    if not workflow_run_id or not workflow_node_run_id:
        return None

    candidates = list(
        session.scalars(
            select(TrainingRun)
            .where(
                TrainingRun.project_id == project_id,
                TrainingRun.task == "pose",
            )
            .order_by(
                TrainingRun.created_at.desc(),
                TrainingRun.id,
            )
        )
    )

    expected_validation_id = validation_dataset.id if validation_dataset is not None else None

    for candidate in candidates:
        snapshot = dict(candidate.draft_snapshot_json or {})

        if (
            str(snapshot.get("workflow_run_id") or "") != workflow_run_id
            or str(snapshot.get("workflow_node_run_id") or "") != workflow_node_run_id
        ):
            continue

        if (
            snapshot.get("pose_training_dataset_id") != dataset.id
            or snapshot.get("pose_validation_dataset_id") != expected_validation_id
        ):
            raise ValidationError("Recovered pose-training node dataset identity changed")

        recover_imported_pose_training(session, candidate)
        if candidate.split_manifest_sha256 != split_manifest_sha256:
            raise ValidationError("Recovered pose-training node split manifest changed")

        if candidate.provider_id != provider_id:
            raise ValidationError("Recovered pose-training node provider changed")

        if candidate.initial_checkpoint_model_id != (
            seed_model.id if seed_model else None
        ) or candidate.resolved_model_checksum != (seed_model.sha256 if seed_model else None):
            raise ValidationError("Recovered pose-training seed model changed")

        if (
            candidate.architecture != architecture
            or candidate.device != device
            or candidate.precision != precision
            or candidate.random_seed != random_seed
            or dict(candidate.training_config_json or {}) != training_config
        ):
            raise ValidationError("Recovered pose-training node configuration changed")

        if candidate.status == "completed":
            return candidate

    return None


def _reused_pose_training_result(
    session: Session,
    settings: Settings,
    *,
    run: TrainingRun,
    dataset: PoseTrainingDataset,
    validation_dataset: PoseTrainingDataset | None,
    workflow_run_id: str | None,
    workflow_node_run_id: str | None,
) -> dict[str, Any]:
    """Recreate the workflow artifact from a completed persisted pose run."""

    if run.job_id is None or not run.result_checkpoint_path:
        raise ValidationError("Recovered pose training is missing its completed job/checkpoint")

    job = session.get(
        Job,
        run.job_id,
    )

    if job is None or job.status != "succeeded" or run.status != "completed":
        raise ValidationError("Recovered pose training is not durably complete")

    checkpoint = resolve_managed_project_path(
        settings,
        run.result_checkpoint_path,
    )

    if not checkpoint.is_file():
        raise ValidationError("Recovered pose training checkpoint is missing")

    checkpoint_sha256, checkpoint_size = hash_model_file(checkpoint)
    verify_pose_checkpoint_digest(
        run.artifact_manifest_json or {}, run.result_checkpoint_path, checkpoint_sha256
    )

    experiment = session.scalar(
        select(ExperimentRecord).where(ExperimentRecord.training_run_id == run.id)
    )
    snapshot = run.draft_snapshot_json or {}
    requires_experiment = (
        snapshot.get("schema_version") == POSE_WORKFLOW_TRAINING_SNAPSHOT_SCHEMA
        or "pose_training_dataset_manifest_sha256" in snapshot
    )
    if experiment is None:
        # Historical snapshots without a frozen manifest pin may lack this record.
        if requires_experiment:
            raise ValidationError("Recovered pose-training experiment registry record is missing")
    elif (
        experiment.project_id != run.project_id
        or experiment.dataset_version_id != run.dataset_version_id
        or experiment.dataset_manifest_sha256 != run.dataset_manifest_sha256
        or experiment.split_manifest_sha256 != run.split_manifest_sha256
        or experiment.task != run.task
        or experiment.provider_id != run.provider_id
        or experiment.architecture != run.architecture
        or (
            requires_experiment
            and (
                experiment.summary_metrics_json != run.metrics_json
                or experiment.comparison_warnings_json != run.warnings_json
                or experiment.artifact_manifest_json != run.artifact_manifest_json
            )
        )
    ):
        raise ValidationError("Recovered pose-training experiment provenance changed")

    if validation_dataset is not None:
        PoseTrainingExportService(session, settings).verify_completed_frame_separation(
            dataset.id, validation_dataset.id, run.artifact_manifest_json or {}
        )
    validation_mode = str(dict(run.evaluation_config_json or {}).get("validation_mode") or "none")

    return {
        "schema_version": ("workflow-training-result-0001"),
        "project_id": run.project_id,
        "created_by_workflow": True,
        "workflow_run_id": (workflow_run_id),
        "workflow_node_run_id": (workflow_node_run_id),
        "training_run_id": run.id,
        "training_job_id": job.id,
        "training_draft_id": None,
        "experiment_id": (experiment.id if experiment is not None else None),
        "dataset_version_id": None,
        "dataset_manifest_sha256": (run.dataset_manifest_sha256),
        "split_manifest_sha256": (run.split_manifest_sha256),
        "pose_training_dataset_id": (dataset.id),
        "pose_validation_dataset_id": (
            validation_dataset.id if validation_dataset is not None else None
        ),
        "pose_schema_id": (dataset.pose_schema_id),
        "pose_schema_revision": (dataset.pose_schema_revision),
        "pose_schema_content_hash": (dataset.pose_schema_content_hash),
        "validation_mode": (validation_mode),
        "task": run.task,
        "provider_id": run.provider_id,
        "architecture": run.architecture,
        "initialization_mode": (
            "registered_model" if run.initial_checkpoint_model_id else "random"
        ),
        "initial_checkpoint_source": (run.initial_checkpoint_source),
        "initial_checkpoint_model_id": (run.initial_checkpoint_model_id),
        "resolved_model_asset_id": (run.resolved_model_asset_id),
        "resolved_model_checksum": (run.resolved_model_checksum),
        "parameter_registry_version": (run.parameter_registry_version),
        "device": run.device,
        "precision": run.precision,
        "run_name": run.run_name,
        "random_seed": run.random_seed,
        "metrics": dict(run.metrics_json or {}),
        "metrics_history": dict(run.metrics_history_json or {}),
        "warnings": list(run.warnings_json or []),
        "artifact_manifest": dict(run.artifact_manifest_json or {}),
        "logs_path": run.logs_path,
        "result_checkpoint_path": (run.result_checkpoint_path),
        "result_checkpoint_sha256": (checkpoint_sha256),
        "result_checkpoint_size_bytes": (checkpoint_size),
    }


def create_pose_workflow_training_result(
    session: Session,
    settings: Settings,
    *,
    project_id: str,
    dataset_payload: dict[str, Any],
    initial_model_payload: dict[str, Any] | None = None,
    parameters: dict[str, Any],
    validation_dataset_payload: dict[str, Any] | None = None,
    workflow_run_id: str | None = None,
    workflow_node_run_id: str | None = None,
    guided_request: dict[str, Any] | None = None,
    processor: PoseTrainingProcessor = process_pose_training_job,
) -> dict[str, Any]:
    """Execute real provider-native pose training from immutable verified truth."""

    project = session.get(
        Project,
        project_id,
    )

    if project is None:
        raise ValidationError("Pose training project was not found")

    dataset = resolve_frozen_pose_dataset(
        session,
        project_id=project_id,
        payload=dataset_payload,
        role="training",
    )

    validation_dataset = (
        resolve_frozen_pose_dataset(
            session,
            project_id=project_id,
            payload=(validation_dataset_payload or {}),
            role="validation",
        )
        if validation_dataset_payload is not None
        else None
    )

    require_validation = bool(
        parameters.get(
            "require_validation_dataset",
            False,
        )
    )

    if require_validation and validation_dataset is None:
        raise ValidationError(
            "This pose retraining configuration requires a separate frozen validation dataset"
        )
    if validation_dataset is not None:
        verify_pose_dataset_separation(session, dataset, validation_dataset)
    if guided_request is None:
        partitions = {"training": dataset}
        if validation_dataset is not None:
            partitions["validation"] = validation_dataset
        protect_existing_guided_holdouts(session, settings, project_id, partitions)

    provider_id = str(parameters.get("provider_id") or "ultralytics").strip().casefold()
    if provider_id not in SUPPORTED_POSE_TRAINING_PROVIDERS:
        raise ValidationError("Pose training provider_id must be reefpose or ultralytics")

    initialization_mode = str(
        parameters.get("initialization_mode")
        or ("registered_model" if initial_model_payload else "random")
    )
    if initialization_mode not in {"random", "registered_model"}:
        raise ValidationError("Pose initialization_mode must be random or registered_model")
    if initialization_mode == "random" and initial_model_payload:
        raise ValidationError("Random initialization cannot use an initial model")
    seed_model = (
        _seed_pose_model(
            session,
            settings,
            project_id=project_id,
            payload=initial_model_payload or {},
            dataset=dataset,
            provider_id=provider_id,
        )
        if initialization_mode == "registered_model"
        else None
    )

    precision = str(
        parameters.get(
            "precision",
            "fp32",
        )
    ).strip()

    if precision not in {
        "fp32",
        "amp",
    }:
        raise ValidationError("Pose training precision must be fp32 or amp")

    supplied_config = parameters.get(
        "training_config",
        {},
    )

    if supplied_config is None:
        supplied_config = {}

    if not isinstance(
        supplied_config,
        dict,
    ):
        raise ValidationError("Pose training_config must be an object")

    if provider_id == "ultralytics":
        training_config = {
            **DEFAULT_POSE_TRAINING_CONFIG,
            **dict(supplied_config),
        }
        # ReefVision controls this from the explicit validation input.
        training_config["val"] = validation_dataset is not None
        validate_ultralytics_training_configuration(
            task="pose",
            mode="train",
            parameters=training_config,
            search_space=[],
            expected_ultralytics_version=(provider_spec("ultralytics").provider_version),
            settings=settings,
        )
    else:
        training_config = {
            **DEFAULT_REEFPOSE_TRAINING_CONFIG,
            **dict(supplied_config),
        }
        if guided_request is not None and seed_model is not None:
            from reefvision.ml.reefpose.checkpoints import load_checkpoint

            # Read the actual native architecture for older registrations as well.
            path = resolve_managed_project_path(settings, seed_model.managed_path)
            native_config = load_checkpoint(path, device="cpu").model.config
            for field in ("input_height", "input_width", "base_channels", "fpn_channels"):
                value = getattr(native_config, field)
                if field in supplied_config and supplied_config[field] != value:
                    raise ValidationError(f"Guided seed checkpoint requires {field}={value}")
                training_config[field] = value
        _validate_reefpose_training_configuration(training_config)

    epochs = int(
        training_config.get(
            "epochs",
            50,
        )
    )

    if epochs < 1:
        raise ValidationError("Pose training epochs must be at least 1")

    split_manifest = {
        "schema_version": ("pose-training-split-0001"),
        "training_dataset_id": dataset.id,
        "training_dataset_manifest_sha256": (dataset.manifest_sha256),
        "validation_dataset_id": (
            validation_dataset.id if validation_dataset is not None else None
        ),
        "validation_dataset_manifest_sha256": (
            validation_dataset.manifest_sha256 if validation_dataset is not None else None
        ),
        "validation_mode": (
            "separate_frozen_pose_dataset" if validation_dataset is not None else "none"
        ),
        "pose_schema_id": (dataset.pose_schema_id),
        "pose_schema_revision": (dataset.pose_schema_revision),
        "pose_schema_content_hash": (dataset.pose_schema_content_hash),
    }

    split_manifest_sha256 = canonical_json_sha256(split_manifest)

    metadata = dict(seed_model.metadata_json or {}) if seed_model else {}

    default_architecture = "reefpose-s" if provider_id == "reefpose" else "yolo11n-pose.yaml"
    architecture = str(
        parameters.get("architecture")
        or metadata.get("source_architecture")
        or (seed_model.source_filename if seed_model else default_architecture)
    ).strip()

    if provider_id == "reefpose" and architecture != "reefpose-s":
        raise ValidationError("ReefPose training requires architecture reefpose-s")
    if (
        provider_id == "ultralytics"
        and seed_model is None
        and architecture not in {f"yolo11{scale}-pose.yaml" for scale in "nslmx"}
    ):
        raise ValidationError("Random pose training requires a YOLO11 n/s/m/l/x pose architecture")

    run_name = str(parameters.get("run_name") or "workflow-pose-retrain").strip()

    if not run_name:
        raise ValidationError("Pose training run_name cannot be blank")

    device = str(
        parameters.get(
            "device",
            "auto",
        )
    )

    random_seed = (
        int(parameters["random_seed"]) if parameters.get("random_seed") is not None else None
    )

    warning_list: list[str] = []

    if validation_dataset is None:
        warning_list.append(
            "No separate frozen validation dataset was supplied. "
            "Validation is disabled and training metrics must not be "
            "reported as independent validation performance."
        )

    existing_completed_run = _completed_workflow_pose_training_run(
        session,
        project_id=project_id,
        workflow_run_id=(workflow_run_id),
        workflow_node_run_id=(workflow_node_run_id),
        dataset=dataset,
        validation_dataset=(validation_dataset),
        split_manifest_sha256=(split_manifest_sha256),
        seed_model=seed_model,
        architecture=architecture,
        device=device,
        precision=precision,
        random_seed=random_seed,
        training_config=(training_config),
        provider_id=provider_id,
    )

    if existing_completed_run is not None:
        return _reused_pose_training_result(
            session,
            settings,
            run=existing_completed_run,
            dataset=dataset,
            validation_dataset=(validation_dataset),
            workflow_run_id=(workflow_run_id),
            workflow_node_run_id=(workflow_node_run_id),
        )

    resource_limits = parameters.get("resource_limits")
    if resource_limits is None:
        resource_limits = {}
    if not isinstance(resource_limits, dict):
        raise ValidationError("Pose training resource_limits must be an object")
    disk_budget = resource_limits.get("max_disk_usage_gb", 0)
    try:
        required_gib = float(disk_budget)
    except (OverflowError, TypeError, ValueError) as error:
        raise ValidationError(
            "Pose training disk budget must be a finite nonnegative number"
        ) from error
    if isinstance(disk_budget, bool) or not isfinite(required_gib) or required_gib < 0:
        raise ValidationError("Pose training disk budget must be a finite nonnegative number")
    try:
        free_gib = free_training_space_gib(settings.resolved_data_dir)
    except OSError as error:
        raise ValidationError(
            "Could not verify the available disk space for pose training"
        ) from error
    if free_gib <= 0 or free_gib < required_gib:
        raise ValidationError(
            "Requested pose training disk budget exceeds the available disk space "
            "in the ReefVision data directory"
        )

    # Publish the training and job together while the parent's Cancel action is serialized.
    parent_job_id = session.scalar(
        select(WorkflowRun.job_id).where(WorkflowRun.id == workflow_run_id)
    )
    if parent_job_id is not None:
        parent_job = JobRepository(session).get_for_update(parent_job_id)
        if parent_job is not None and parent_job.status in {"cancel_requested", "cancelled"}:
            raise WorkflowExecutionCancelled("Workflow was cancelled before pose training started")

    run = TrainingRun(
        project_id=project_id,
        draft_id=None,
        dataset_version_id=None,
        dataset_manifest_sha256=(dataset.manifest_sha256),
        split_manifest_sha256=(split_manifest_sha256),
        task="pose",
        catalog_model_id=None,
        provider_id=provider_id,
        architecture=architecture,
        initial_checkpoint_source=("registered_model" if seed_model else "scratch"),
        initial_checkpoint_model_id=(seed_model.id if seed_model else None),
        resolved_model_asset_id=(
            f"registered_model:{seed_model.id}"
            if seed_model
            else f"builtin_architecture:{architecture}"
        ),
        resolved_model_checksum=(seed_model.sha256 if seed_model else None),
        parameter_registry_version=(
            REEFPOSE_PROVIDER_VERSION
            if provider_id == "reefpose"
            else provider_spec(provider_id).provider_version
        ),
        selected_preset=None,
        installation_state="ready",
        device=device,
        precision=precision,
        run_name=run_name,
        notes=(str(parameters.get("notes")).strip() if parameters.get("notes") else None),
        random_seed=random_seed,
        tiling_config_json={"mode": "none"},
        training_config_json=(training_config),
        tuning_config_json={"mode": "disabled"},
        evaluation_config_json={"validation_mode": (split_manifest["validation_mode"])},
        resource_limits_json=resource_limits,
        preflight_report_json={
            "status": "ready_with_warnings" if warning_list else "ready",
            "warnings": warning_list,
            "task": "pose",
            "provider_id": provider_id,
            "truth_policy": ("scientist_verified_only"),
            "validation_mode": (split_manifest["validation_mode"]),
        },
        draft_snapshot_json={
            "schema_version": POSE_WORKFLOW_TRAINING_SNAPSHOT_SCHEMA,
            "pose_training_dataset_id": (dataset.id),
            "pose_training_dataset_manifest_sha256": (dataset.manifest_sha256),
            "pose_validation_dataset_id": (
                validation_dataset.id if validation_dataset is not None else None
            ),
            "pose_validation_dataset_manifest_sha256": (
                validation_dataset.manifest_sha256 if validation_dataset is not None else None
            ),
            "pose_schema_id": (dataset.pose_schema_id),
            "pose_schema_revision": (dataset.pose_schema_revision),
            "pose_schema_content_hash": (dataset.pose_schema_content_hash),
            "split_manifest": (split_manifest),
            "initialization_mode": initialization_mode,
            "seed_model_id": (seed_model.id if seed_model else None),
            "seed_model_sha256": (seed_model.sha256 if seed_model else None),
            "workflow_run_id": (workflow_run_id),
            "workflow_node_run_id": (workflow_node_run_id),
        },
        status="queued",
        stage="queued",
        progress_epoch=0,
        progress_total_epochs=epochs,
        warnings_json=warning_list,
        artifact_manifest_json={
            "pose_training_dataset_id": (dataset.id),
            "pose_validation_dataset_id": (
                validation_dataset.id if validation_dataset is not None else None
            ),
            "pose_schema_id": (dataset.pose_schema_id),
            "pose_schema_revision": (dataset.pose_schema_revision),
            "pose_schema_content_hash": (dataset.pose_schema_content_hash),
            "pose_split_manifest": (split_manifest),
            "pose_split_manifest_sha256": (split_manifest_sha256),
        },
    )

    session.add(run)
    session.flush()

    job = Job(
        project_id=project_id,
        job_type="training",
        status="queued",
        progress_current=0,
        progress_total=epochs,
        request_json={
            "training_run_id": run.id,
            "pose_training_dataset_id": (dataset.id),
            "pose_validation_dataset_id": (
                validation_dataset.id if validation_dataset is not None else None
            ),
            **({"guided_reefpose": guided_request} if guided_request is not None else {}),
            "created_by_workflow": guided_request is None,
            "workflow_run_id": (workflow_run_id),
            "workflow_node_run_id": (workflow_node_run_id),
        },
        result_json={
            "stage": "queued",
            "task": "pose",
        },
    )

    session.add(job)
    session.flush()

    run.job_id = job.id

    session.commit()

    if guided_request is not None:
        return {"training_run_id": run.id, "training_job_id": job.id}

    child_factory = sessionmaker(
        bind=session.get_bind(),
        expire_on_commit=False,
    )

    processed = processor(
        settings,
        child_factory,
        job.id,
    )

    session.expire_all()

    refreshed_job = session.get(
        Job,
        job.id,
    )

    refreshed_run = session.get(
        TrainingRun,
        run.id,
    )

    if refreshed_job is None or refreshed_run is None:
        raise ValidationError("Pose training child job did not complete")

    job = refreshed_job
    run = refreshed_run

    if job.status == "cancelled":
        raise WorkflowExecutionCancelled(
            run.error_message or job.error_message or "Pose training was cancelled"
        )
    if job.status != "succeeded" or run.status != "completed":
        detail = run.error_message or job.error_message or (f"job={job.status}, run={run.status}")

        raise ValidationError("Pose training child job failed: " + detail)

    if not processed:
        raise ValidationError("Pose training child processor did not report completion")

    if not run.result_checkpoint_path:
        raise ValidationError("Completed pose training did not produce a checkpoint")

    checkpoint = resolve_managed_project_path(
        settings,
        run.result_checkpoint_path,
    )

    if not checkpoint.is_file():
        raise ValidationError("Completed pose training checkpoint is missing")

    checkpoint_sha256, checkpoint_size = hash_model_file(checkpoint)
    verify_pose_checkpoint_digest(
        run.artifact_manifest_json or {}, run.result_checkpoint_path, checkpoint_sha256
    )

    experiment = session.scalar(
        select(ExperimentRecord).where(ExperimentRecord.training_run_id == run.id)
    )

    return {
        "schema_version": ("workflow-training-result-0001"),
        "project_id": project_id,
        "created_by_workflow": True,
        "workflow_run_id": (workflow_run_id),
        "workflow_node_run_id": (workflow_node_run_id),
        "training_run_id": run.id,
        "training_job_id": job.id,
        "training_draft_id": None,
        "experiment_id": (experiment.id if experiment is not None else None),
        "dataset_version_id": None,
        "dataset_manifest_sha256": (run.dataset_manifest_sha256),
        "split_manifest_sha256": (run.split_manifest_sha256),
        "pose_training_dataset_id": (dataset.id),
        "pose_validation_dataset_id": (
            validation_dataset.id if validation_dataset is not None else None
        ),
        "pose_schema_id": (dataset.pose_schema_id),
        "pose_schema_revision": (dataset.pose_schema_revision),
        "pose_schema_content_hash": (dataset.pose_schema_content_hash),
        "validation_mode": (split_manifest["validation_mode"]),
        "task": run.task,
        "provider_id": run.provider_id,
        "architecture": run.architecture,
        "initialization_mode": (
            "registered_model" if run.initial_checkpoint_model_id else "random"
        ),
        "initial_checkpoint_source": (run.initial_checkpoint_source),
        "initial_checkpoint_model_id": (run.initial_checkpoint_model_id),
        "resolved_model_asset_id": (run.resolved_model_asset_id),
        "resolved_model_checksum": (run.resolved_model_checksum),
        "parameter_registry_version": (run.parameter_registry_version),
        "device": run.device,
        "precision": run.precision,
        "run_name": run.run_name,
        "random_seed": run.random_seed,
        "metrics": dict(run.metrics_json or {}),
        "metrics_history": dict(run.metrics_history_json or {}),
        "warnings": list(run.warnings_json or []),
        "artifact_manifest": dict(run.artifact_manifest_json or {}),
        "logs_path": run.logs_path,
        "result_checkpoint_path": (run.result_checkpoint_path),
        "result_checkpoint_sha256": (checkpoint_sha256),
        "result_checkpoint_size_bytes": (checkpoint_size),
    }


def execute_pose_model_training_adapter(
    session: Session,
    settings: Settings,
    project_id: str,
    parameters: dict[str, Any],
    inputs: dict[
        str,
        list[WorkflowArtifact],
    ],
) -> list[dict[str, Any]]:
    dataset = _single_payload(
        inputs,
        "dataset",
    )

    initial_model = _optional_payload(
        inputs,
        "initial_model",
    )

    validation_dataset = _optional_payload(
        inputs,
        "validation_dataset",
    )

    result = create_pose_workflow_training_result(
        session,
        settings,
        project_id=project_id,
        dataset_payload=dataset,
        validation_dataset_payload=(validation_dataset),
        initial_model_payload=(initial_model),
        parameters=parameters,
        workflow_run_id=str(parameters.get("__workflow_run_id") or "") or None,
        workflow_node_run_id=str(parameters.get("__workflow_node_run_id") or "") or None,
    )

    return [
        {
            "port_id": "training",
            "data_type": "training_result",
            "payload": result,
        }
    ]


def execute_pose_training_dataset_adapter(
    session: Session,
    settings: Settings,
    project_id: str,
    parameters: dict[str, Any],
    inputs: dict[str, list[WorkflowArtifact]],
) -> list[dict[str, Any]]:
    dataset = resolve_frozen_pose_dataset(
        session, project_id=project_id, payload=parameters, role="training"
    )
    return [
        {
            "port_id": "dataset",
            "data_type": "pose_training_dataset",
            "payload": {
                "project_id": project_id,
                "dataset_id": dataset.id,
                "manifest_sha256": dataset.manifest_sha256,
                "pose_schema_id": dataset.pose_schema_id,
                "pose_schema_revision": dataset.pose_schema_revision,
                "pose_schema_content_hash": dataset.pose_schema_content_hash,
            },
        }
    ]


_POSE_TRAINING_ADAPTERS = {
    "pose_training_dataset": execute_pose_training_dataset_adapter,
    "pose_model_training": (execute_pose_model_training_adapter),
}


def register_pose_training_workflow_adapter() -> None:
    runtime_adapters.RUNTIME_ADAPTER_NODE_TYPES.update(_POSE_TRAINING_ADAPTERS)

    runtime_adapters._ADAPTERS.update(_POSE_TRAINING_ADAPTERS)
