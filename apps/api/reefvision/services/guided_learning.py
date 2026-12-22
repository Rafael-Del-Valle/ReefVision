"""Prepare continued training from two verified immutable snapshots."""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from reefvision import __version__
from reefvision.config import Settings
from reefvision.db.models import (
    ActiveLearningRound,
    DatasetVersion,
    DatasetVersionItem,
    Job,
    ModelRegistration,
    TrainingRun,
)
from reefvision.db.models.project import utc_now
from reefvision.domain.errors import ConflictError, ValidationError
from reefvision.repositories.dataset_versions import DatasetVersionRepository
from reefvision.schemas.active_learning import (
    GuidedDecisionRequest,
    GuidedProgressResponse,
    GuidedRoundContext,
    GuidedTrainingResponse,
)
from reefvision.schemas.training import TrainingDraftWriteRequest
from reefvision.services.frozen_dataset_integrity_16 import validate_frozen_dataset_manifest
from reefvision.services.mask_aware_dataset_versions import mask_dataset_manifest
from reefvision.services.segmentation_training import SegmentationTrainingService
from reefvision.storage.datasets import canonical_json_sha256


def frozen_study(
    session: Session, project: str, ident: str
) -> tuple[DatasetVersion, list[DatasetVersionItem]]:
    version = session.get(DatasetVersion, ident)
    if version is None or version.project_id != project or version.status != "complete":
        raise ValidationError("Select a complete frozen dataset from this project")
    repo = DatasetVersionRepository(session)
    items = repo.items_for_version(ident)
    validate_frozen_dataset_manifest(version, items)
    blocker = repo.feedback_training_blocker(version, items)
    if blocker:
        raise ConflictError(blocker)
    return version, items


def guided_roster(
    session: Session, project: str, guided: GuidedRoundContext, model_ids: list[str]
) -> set[str]:
    model = session.get(ModelRegistration, guided.incumbent_model_id)
    if (
        model is None
        or model.project_id != project
        or model.task != guided.task
        or model.provider_name != "ultralytics"
        or model.purpose != {"detect": "detector", "segment": "segmenter"}[guided.task]
    ):
        raise ValidationError("Choose a project Ultralytics checkpoint matching the guided task")
    if model_ids and model_ids != [model.id]:
        raise ValidationError("A guided acquisition model filter must match its incumbent")
    base, items = frozen_study(session, project, guided.training_parent_version_id)
    splits = {i.split for i in items}
    if not {"train", "validation"} <= splits or "unassigned" in splits:
        raise ValidationError(
            "Use a frozen training parent with train and validation splits and no unassigned images"
        )
    classes = {e["id"] for e in base.class_map_json}
    mapping = (model.class_map_json or {}).get("mapping") or {}
    if not mapping or any(v not in classes for v in mapping.values()):
        raise ValidationError(
            "The checkpoint class mapping must resolve to the frozen study classes"
        )
    train = {i.image_id for i in items if i.split == "train"}
    versions = DatasetVersionRepository(session)
    if train & versions.project_holdout_image_ids(project):
        raise ConflictError(
            "The training parent assigns a historical validation/test identity to training"
        )
    if guided.previous_round_id:
        previous = session.get(ActiveLearningRound, guided.previous_round_id)
        if previous is None or previous.project_id != project or previous.status != "complete":
            raise ValidationError("Select a completed previous round from this project")
        prep = (previous.feedback_summary_json or {}).get("guided_training") or {}
        if prep.get("training_dataset_version_id") != base.id or prep.get("task") != guided.task:
            raise ConflictError("Continue with the previous round's prepared dataset and task")
        decisions = (previous.feedback_summary_json or {}).get("guided_decisions", [])
        if not decisions or decisions[-1].get("model_id") != model.id:
            raise ConflictError("Record the previous round's researcher decision before continuing")
        if model.id != prep.get("incumbent_model_id"):
            trained = session.scalar(
                select(TrainingRun.id).where(
                    TrainingRun.project_id == project,
                    TrainingRun.draft_id == prep.get("training_draft_id"),
                    TrainingRun.dataset_version_id == base.id,
                    TrainingRun.registered_model_id == model.id,
                    TrainingRun.initial_checkpoint_model_id == prep.get("incumbent_model_id"),
                    TrainingRun.status == "completed",
                )
            )
            if not trained or (model.metadata_json or {}).get("active_for_predictions") is not True:
                raise ConflictError(
                    "Choose the retained incumbent or the promoted successor from this round"
                )
    return versions.project_training_image_ids(project)


def guided_progress(session: Session, record: ActiveLearningRound) -> GuidedProgressResponse:
    prep = (record.feedback_summary_json or {}).get("guided_training") or {}
    if not prep:
        return GuidedProgressResponse(evaluation_ids=[], deployment_ids={})
    candidates = set(
        session.scalars(
            select(TrainingRun.registered_model_id).where(
                TrainingRun.project_id == record.project_id,
                TrainingRun.draft_id == prep["training_draft_id"],
                TrainingRun.dataset_version_id == prep["training_dataset_version_id"],
                TrainingRun.initial_checkpoint_model_id == prep["incumbent_model_id"],
                TrainingRun.status == "completed",
                TrainingRun.registered_model_id.is_not(None),
            )
        )
    )
    is_segment = prep["task"] == "segment"
    evaluation_type = "segmentation_learning_evaluation" if is_segment else "learning_evaluation"
    deployment_type = "segmentation_learning_deployment" if is_segment else "learning_deployment"
    evaluations = []
    deployments = {}
    audit = session.scalars(
        select(Job)
        .where(
            Job.project_id == record.project_id,
            Job.job_type.in_([evaluation_type, deployment_type]),
        )
        .order_by(Job.created_at, Job.id)
    )
    for job in audit:
        request = job.request_json or {}
        if job.job_type == evaluation_type and (
            request.get("candidate_model_id") in candidates
            and request.get("incumbent_model_id") == prep["incumbent_model_id"]
            and request.get("dataset_version_id") == prep["training_dataset_version_id"]
            and request.get("split") == "validation"
        ):
            evaluations.append(job.id)
        elif job.job_type == deployment_type and request.get("evaluation_id") in evaluations:
            deployments[request["evaluation_id"]] = job.id
    return GuidedProgressResponse(
        evaluation_ids=list(reversed(evaluations)), deployment_ids=deployments
    )


def record_guided_decision(
    session: Session, record: ActiveLearningRound, decision: GuidedDecisionRequest
) -> None:
    summary = dict(record.feedback_summary_json or {})
    prep = summary.get("guided_training") or {}
    if record.status != "complete" or not prep:
        raise ConflictError("Prepare this round's training study before recording a decision")
    if not decision.reviewer.strip() or not decision.reason.strip():
        raise ValidationError("A named reviewer and reason are required")
    progress = guided_progress(session, record)
    job = session.get(Job, decision.evaluation_id) if decision.evaluation_id else None
    if decision.evaluation_id and (
        decision.evaluation_id not in progress.evaluation_ids
        or not job
        or job.status not in {"completed", "failed", "cancelled"}
    ):
        raise ConflictError("Choose a finished validation comparison belonging to this round")
    action = "retain" if decision.model_id == prep["incumbent_model_id"] else "use_promoted"
    active = [
        m.id
        for m in session.scalars(
            select(ModelRegistration).where(
                ModelRegistration.project_id == record.project_id,
                ModelRegistration.task == prep["task"],
            )
        )
        if (m.metadata_json or {}).get("active_for_predictions") is True
    ]
    if active and active != [decision.model_id]:
        raise ConflictError(
            "Review or roll back the conflicting deployed model before recording this decision"
        )
    if action == "use_promoted" and (
        not job
        or job.request_json.get("candidate_model_id") != decision.model_id
        or not (job.result_json or {}).get("promotion_eligible")
        or active != [decision.model_id]
        or job.id not in progress.deployment_ids
    ):
        raise ConflictError(
            "Use a successor only after its eligible paired validation and explicit promotion"
        )
    entry = {**decision.model_dump(mode="json"), "action": action, "at": utc_now().isoformat()}
    decisions = list(summary.get("guided_decisions") or [])
    if decisions and all(
        decisions[-1].get(key) == value for key, value in entry.items() if key != "at"
    ):
        return
    record.feedback_summary_json = {**summary, "guided_decisions": [*decisions, entry]}
    session.commit()


def prepare_guided_training(
    session: Session, settings: Settings, record: ActiveLearningRound
) -> GuidedTrainingResponse:
    if record.status != "complete":
        raise ConflictError("Complete the guided review round before preparing training")
    summary = dict(record.feedback_summary_json or {})
    if summary.get("guided_training"):
        return GuidedTrainingResponse.model_validate(summary["guided_training"])
    raw = record.strategy_config_json.get("guided")
    if not raw or not summary.get("feedback_dataset_version_id"):
        raise ConflictError("A completed guided round with reviewed additions is required")
    guided = GuidedRoundContext.model_validate(raw)
    base, previous = frozen_study(session, record.project_id, guided.training_parent_version_id)
    added, new = frozen_study(session, record.project_id, summary["feedback_dataset_version_id"])
    completed = set(summary.get("completed_image_ids", []))
    if {i.image_id for i in new} != completed or any(
        i.split != "train" or i.image_annotation_status != "reviewed" for i in new
    ):
        raise ConflictError("Feedback must contain exactly the completed reviewed training images")
    if {i.image_id for i in previous} & completed or {i.image_sha256 for i in previous} & {
        i.image_sha256 for i in new
    }:
        raise ConflictError("Feedback duplicates an image in the training parent")
    if len({i.image_sha256 for i in [*previous, *new]}) != len(previous) + len(new):
        raise ConflictError("The combined study contains duplicate source image checksums")
    if base.class_map_json != added.class_map_json:
        raise ConflictError(
            "The frozen class maps differ; reconcile class identity before training"
        )
    protected = DatasetVersionRepository(session).project_holdout_image_ids(record.project_id)
    if any(i.image_id in protected for i in [*previous, *new] if i.split == "train"):
        raise ConflictError("A training image was reserved for validation or testing")
    v = _merge(session, record, base, previous, added, new)
    engine = SegmentationTrainingService(session, settings)
    draft = engine.create_draft(
        record.project_id,
        TrainingDraftWriteRequest(
            name=(record.name[:130] + " — successor training"),
            task=guided.task,
            provider_id="ultralytics",
            initial_checkpoint_source="registered_model",
            initial_checkpoint_model_id=guided.incumbent_model_id,
            dataset_version_id=v.id,
        ),
        commit=False,
    )
    result = GuidedTrainingResponse(
        training_dataset_version_id=v.id,
        training_manifest_sha256=v.manifest_sha256,
        training_parent_version_id=base.id,
        feedback_dataset_version_id=added.id,
        training_draft_id=draft.id,
        incumbent_model_id=guided.incumbent_model_id,
        task=guided.task,
    )
    record.feedback_summary_json = {**summary, "guided_training": result.model_dump(mode="json")}
    session.commit()
    return result


def _merge(
    session: Session,
    record: ActiveLearningRound,
    base: DatasetVersion,
    baseline: list[DatasetVersionItem],
    feedback: DatasetVersion,
    additions: list[DatasetVersionItem],
) -> DatasetVersion:
    rows = [*baseline, *additions]
    counts = Counter(i.split for i in rows)
    repo = DatasetVersionRepository(session)
    statuses = sorted({i.image_annotation_status for i in rows})
    v = DatasetVersion(
        project_id=base.project_id,
        parent_version_id=base.id,
        name=record.name[:140] + " — training",
        notes=f"Frozen study {base.id} plus reviewed feedback {feedback.id}",
        version_number=repo.next_version_number(base.project_id),
        status="complete",
        requested_split_method="manual",
        resolved_split_method="manual",
        reuse_parent_assignments=True,
        eligible_annotation_statuses_json=statuses,
        achieved_ratios_json={s: counts[s] / len(rows) for s in ("train", "validation", "test")},
        missing_group_key_count=sum(i.group_key is None for i in rows),
        class_map_json=base.class_map_json,
        manifest_json={},
        manifest_sha256="",
        image_count=len(rows),
        annotation_count=sum(i.annotation_count for i in rows),
        mask_annotation_count=sum(i.mask_annotation_count for i in rows),
        created_by=record.created_by,
        reefvision_version=__version__,
        schema_version="0007",
        completed_at=utc_now(),
    )
    session.add(v)
    session.flush()
    manifest_rows: list[dict[str, Any]] = []
    inputs = {
        r["image_id"]: r for source in (base, feedback) for r in source.manifest_json["items"]
    }
    copies = []
    for i in sorted(rows, key=lambda r: r.image_id):
        payload = {
            **inputs[i.image_id],
            "mask_annotation_count": i.mask_annotation_count,
            "per_mask_class_counts": i.per_mask_class_counts_json,
            "mask_annotations": i.mask_annotation_snapshot_json,
        }
        payload.pop("snapshot_sha256")
        digest = canonical_json_sha256(payload)
        copy = DatasetVersionItem(
            dataset_version_id=v.id,
            image_id=i.image_id,
            image_sha256=i.image_sha256,
            original_filename=i.original_filename,
            width_px=i.width_px,
            height_px=i.height_px,
            image_annotation_status=i.image_annotation_status,
            split=i.split,
            group_key=i.group_key,
            annotation_snapshot_json=i.annotation_snapshot_json,
            mask_annotation_snapshot_json=i.mask_annotation_snapshot_json,
            per_class_counts_json=i.per_class_counts_json,
            per_mask_class_counts_json=i.per_mask_class_counts_json,
            annotation_count=i.annotation_count,
            mask_annotation_count=i.mask_annotation_count,
            snapshot_sha256=digest,
        )
        session.add(copy)
        copies.append(copy)
        manifest_rows.append({**payload, "snapshot_sha256": digest})
    manifest = mask_dataset_manifest(v, base.manifest_json["project"], manifest_rows)
    manifest["guided_learning"] = {
        "round_id": record.id,
        "training_parent_sha256": base.manifest_sha256,
        "feedback_version_id": feedback.id,
        "feedback_sha256": feedback.manifest_sha256,
    }
    v.manifest_json = manifest
    v.manifest_sha256 = canonical_json_sha256(v.manifest_json)
    validate_frozen_dataset_manifest(v, copies)
    return v
