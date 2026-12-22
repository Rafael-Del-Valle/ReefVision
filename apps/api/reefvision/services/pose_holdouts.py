"""Keep native pose training, tuning and evaluation partitions stable across rounds."""

import io
import zipfile
from itertools import combinations
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import ScalarResult
from sqlalchemy.orm import Session

from reefvision.config import Settings
from reefvision.db.models import (
    Job,
    ModelRegistration,
    PoseActiveLearningRound,
    PoseEvaluationRun,
    PoseTrainingDataset,
    TrainingRun,
)
from reefvision.domain.errors import ValidationError
from reefvision.services.pose_training_exports import (
    PoseTrainingExportService,
    _exported_frame_hashes,
)
from reefvision.services.workflow_pose_sources import verify_pose_source_separation

ROLES = ("training", "validation", "evaluation")


def _reservations(session: Session, project_id: str) -> dict[str, set[str]]:
    ids: dict[str, set[str]] = {role: set() for role in ROLES}

    def reserve(role: str, dataset_id: Any) -> None:
        if isinstance(dataset_id, str) and dataset_id:
            ids[role].add(dataset_id)

    for dataset, source in session.execute(
        select(PoseTrainingDataset, PoseActiveLearningRound)
        .join(
            PoseActiveLearningRound,
            PoseTrainingDataset.source_round_id == PoseActiveLearningRound.id,
        )
        .where(
            PoseTrainingDataset.project_id == project_id, PoseTrainingDataset.status == "complete"
        )
    ):
        manual_manifest = source.selection_manifest_json or {}
        if (
            manual_manifest.get("schema_version") == "first-manual-pose-review-0001"
            and manual_manifest.get("role") in ROLES
        ):
            reserve(manual_manifest["role"], dataset.id)

    for kind, request in session.execute(
        select(Job.job_type, Job.request_json).where(
            Job.project_id == project_id, Job.job_type.in_(("training", "pose_evaluation"))
        )
    ):
        if not isinstance(request, dict):
            raise ValidationError("A historical pose job has unreadable partition provenance")
        if kind == "pose_evaluation":
            reserve("evaluation", request.get("evaluation_dataset_id"))
        else:
            reserve("training", request.get("pose_training_dataset_id"))
            reserve("validation", request.get("pose_validation_dataset_id"))
            reserve(
                "evaluation", (request.get("guided_reefpose") or {}).get("evaluation_dataset_id")
            )
    manifests: ScalarResult[dict[str, Any] | None] = session.scalars(
        select(TrainingRun.artifact_manifest_json).where(
            TrainingRun.project_id == project_id, TrainingRun.task == "pose"
        )
    )
    for manifest in manifests:
        split = (manifest or {}).get("pose_split_manifest") or {}
        for role in ("training", "validation"):
            reserve(role, split.get(role + "_dataset_id"))
    model_metadata: ScalarResult[dict[str, Any]] = session.scalars(
        select(ModelRegistration.metadata_json).where(
            ModelRegistration.project_id == project_id, ModelRegistration.task == "pose"
        )
    )
    for metadata in model_metadata:
        for role in ("training", "validation"):
            reserve(role, (metadata or {}).get("source_pose_" + role + "_dataset_id"))
    for dataset_id in session.scalars(
        select(PoseEvaluationRun.evaluation_dataset_id).where(
            PoseEvaluationRun.project_id == project_id
        )
    ):
        reserve("evaluation", dataset_id)
    return ids


def verify_guided_pose_holdouts(
    session: Session, settings: Settings, project_id: str, proposed: dict[str, PoseTrainingDataset]
) -> None:
    """Compare source groups and actual frozen pixels, including rewrapped recordings."""
    history = _reservations(session, project_id)
    exporter = PoseTrainingExportService(session, settings)
    frames: dict[str, set[bytes]] = {}
    compared: set[frozenset[str]] = set()

    def content(dataset_id: str) -> set[bytes]:
        if dataset_id not in frames:
            export = exporter.export(dataset_id, "ultralytics_pose")
            with zipfile.ZipFile(io.BytesIO(export.content)) as archive:
                frames[dataset_id] = {digest for digest, _ in _exported_frame_hashes(archive)}
            if not frames[dataset_id]:
                raise ValidationError("Frozen pose dataset contains no source frames")
        return frames[dataset_id]

    def compare(dataset: PoseTrainingDataset, other: PoseTrainingDataset, label: str) -> None:
        if dataset.id == other.id or dataset.manifest_sha256 == other.manifest_sha256:
            raise ValidationError(f"Pose split overlaps {label}: same frozen dataset")
        pair = frozenset((dataset.id, other.id))
        if pair in compared:
            return
        try:
            verify_pose_source_separation(session, dataset, other)
        except ValidationError as exc:
            raise ValidationError(f"Pose split overlaps {label}: {exc}") from exc
        if content(dataset.id) & content(other.id):
            raise ValidationError(f"Pose split overlaps {label}: identical decoded source frames")
        compared.add(pair)

    for role, other_role in combinations(proposed, 2):
        compare(proposed[role], proposed[other_role], other_role)
    for role, dataset in proposed.items():
        for other_role, reserved in history.items():
            if role == other_role:
                continue
            for dataset_id in sorted(reserved):
                other = session.get(PoseTrainingDataset, dataset_id)
                if other is None or other.project_id != project_id:
                    raise ValidationError(
                        f"Cannot verify historical {other_role} pose dataset {dataset_id}"
                    )
                compare(dataset, other, f"historical {other_role}")


def protect_existing_guided_holdouts(
    session: Session, settings: Settings, project_id: str, proposed: dict[str, PoseTrainingDataset]
) -> None:
    reserved = session.scalar(
        select(Job.id)
        .where(
            Job.project_id == project_id,
            Job.job_type == "training",
            Job.request_json["guided_reefpose"]["round_id"].as_string().is_not(None),
        )
        .limit(1)
    )
    manual = session.scalar(
        select(PoseActiveLearningRound.id)
        .where(
            PoseActiveLearningRound.project_id == project_id,
            PoseActiveLearningRound.selection_manifest_json["schema_version"].as_string()
            == "first-manual-pose-review-0001",
        )
        .limit(1)
    )
    if reserved or manual:
        verify_guided_pose_holdouts(session, settings, project_id, proposed)
