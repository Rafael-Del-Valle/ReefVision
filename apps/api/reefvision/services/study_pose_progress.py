"""Read first-study milestones from project-owned native pose records."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from reefvision.db.models import (
    ImageAsset,
    Job,
    LabelClass,
    ModelRegistration,
    PoseActiveLearningRound,
    PoseLandmarkSchema,
    PoseModelSchemaBinding,
    PoseTrainingDataset,
    PoseTrainingDatasetItem,
    TrainingRun,
    VideoAsset,
    VideoTrack,
)
from reefvision.domain.errors import NotFoundError
from reefvision.schemas.study_progress import StudyIntent, StudyProgress


def _still_fingerprints(source: dict[str, Any]) -> set[str]:
    return {
        f"{key}:{str(source[key]).strip().casefold()}"
        for key in ("image_id", "image_sha256", "rgb_sha256", "group_key")
        if source.get(key)
    }


def read_pose_progress(
    session: Session,
    project_id: str,
    intent: StudyIntent,
    dataset_id: str | None,
    model_id: str | None,
) -> StudyProgress:
    videos = {
        v.id: v
        for v in session.scalars(select(VideoAsset).where(VideoAsset.project_id == project_id))
    }
    sources = {
        v.id: (v.metadata_json or {}).get("pose_still_source") or {} for v in videos.values()
    }
    result = StudyProgress(
        media_count=(
            session.scalar(
                select(func.count(ImageAsset.id)).where(ImageAsset.project_id == project_id)
            )
            or 0
        )
        + sum(not source.get("image_id") for source in sources.values()),
        schema_count=session.scalar(
            select(func.count(PoseLandmarkSchema.id)).where(
                PoseLandmarkSchema.project_id == project_id
            )
        )
        or 0,
        label_count=session.scalar(
            select(func.count(LabelClass.id)).where(
                LabelClass.project_id == project_id, LabelClass.is_active.is_(True)
            )
        )
        or 0,
    )
    reviewed = set()
    groups = set()
    tracks = session.scalars(
        select(VideoTrack)
        .join(VideoAsset, VideoAsset.id == VideoTrack.video_id)
        .where(
            VideoAsset.project_id == project_id,
            VideoTrack.status == "verified",
            VideoTrack.deleted_at.is_(None),
        )
    )
    for track in tracks:
        if not (track.metadata_json or {}).get("pose_landmark_schema"):
            continue
        for frame in track.keyframes_json:
            if any(
                o.get("source") == "manual" and o.get("status") in ("visible", "occluded")
                for o in frame.get("pose_observations") or []
            ):
                reviewed.add((track.video_id, frame["frame"]))
                groups.add(sources[track.video_id].get("group_key") or track.video_id)
    result.reviewed_count = result.positive_count = len(reviewed)
    result.reviewed_groups = len(groups)
    datasets = list(
        session.execute(
            select(PoseTrainingDataset, PoseActiveLearningRound)
            .join(
                PoseActiveLearningRound,
                PoseTrainingDataset.source_round_id == PoseActiveLearningRound.id,
            )
            .where(
                PoseTrainingDataset.project_id == project_id,
                PoseTrainingDataset.status == "complete",
            )
            .order_by(PoseTrainingDataset.created_at.desc(), PoseTrainingDataset.id)
        ).all()
    )
    models = select(ModelRegistration).where(
        ModelRegistration.project_id == project_id,
        ModelRegistration.provider_name == "reefpose",
        ModelRegistration.task == "pose",
    )
    selected = None
    if model_id or intent in ("improve", "import"):
        scope = models.where(ModelRegistration.id == model_id) if model_id else models
        options = list(session.scalars(scope.limit(2)))
        selected = options[0] if len(options) == 1 else None
        if model_id and selected is None:
            raise NotFoundError("The selected native ReefPose model does not belong to this study")
    if dataset_id and not any(d.id == dataset_id for d, _ in datasets):
        raise NotFoundError("The selected frozen pose dataset does not belong to this study")
    jobs = select(Job).where(Job.project_id == project_id).order_by(Job.created_at.desc(), Job.id)
    training = None
    if intent == "improve" and selected:
        result.incumbent_id = selected.id
        rounds = session.scalars(
            select(PoseActiveLearningRound)
            .where(PoseActiveLearningRound.project_id == project_id)
            .order_by(PoseActiveLearningRound.created_at.desc(), PoseActiveLearningRound.id)
        )
        for acquisition in rounds:
            if selected.id not in (acquisition.model_ids_json or []):
                continue
            cohort = next((d for d, r in datasets if r.id == acquisition.id), None)
            if dataset_id and (not cohort or cohort.id != dataset_id):
                continue
            result.round_id, result.round_status = acquisition.id, acquisition.status
            if cohort:
                training = cohort
                result.round_dataset_id = cohort.id
            break
    elif intent == "train":
        training = next(
            (
                d
                for d, r in datasets
                if (not dataset_id or d.id == dataset_id)
                and (r.selection_manifest_json or {}).get("role", "training") == "training"
            ),
            None,
        )
    candidate = None
    train_job = None
    pins: dict[str, Any] = {}
    if training:
        result.dataset_id, result.dataset_name = training.id, training.name
        train_jobs = jobs.where(
            Job.job_type == "training",
            Job.request_json["guided_reefpose"]["training_dataset_id"].as_string() == training.id,
        )
        for job in session.scalars(train_jobs):
            config = job.request_json.get("guided_reefpose") or {}
            if (
                config.get("round_id") != training.source_round_id
                or config.get("seed_model_id") != result.incumbent_id
            ):
                continue
            run = session.get(TrainingRun, job.request_json.get("training_run_id"))
            if not run or run.project_id != project_id or run.task != "pose":
                continue
            if (
                intent == "train"
                and (
                    run.initial_checkpoint_source != "scratch"
                    or run.initial_checkpoint_model_id is not None
                )
            ) or (intent == "improve" and run.initial_checkpoint_model_id != result.incumbent_id):
                continue
            if intent == "train" and selected and run.registered_model_id != selected.id:
                continue
            train_job, pins = job, config
            result.train_run_id, result.train_name, result.train_status = (
                run.id,
                run.run_name,
                job.status,
            )
            if run.registered_model_id:
                candidate = session.scalar(
                    models.where(ModelRegistration.id == run.registered_model_id)
                )
                if candidate:
                    result.candidate_id = candidate.id
            break
        for item, origin in datasets:
            if (
                item.pose_schema_id != training.pose_schema_id
                or item.pose_schema_content_hash != training.pose_schema_content_hash
            ):
                continue
            if train_job:
                role = next(
                    (
                        r
                        for r in ("training", "validation", "evaluation")
                        if pins.get(r + "_dataset_id") == item.id
                    ),
                    None,
                )
            else:
                role = (origin.selection_manifest_json or {}).get("role")
                if role == "training" and item.id != training.id:
                    continue
            if role in ("training", "validation", "evaluation"):
                result.split_counts.setdefault(role, item.item_count)
    model = selected if intent == "import" else candidate
    display = model or (selected if intent == "improve" else None)
    if display:
        result.model_id, result.model_name = display.id, display.display_name
        result.model_schema_confirmed = session.get(PoseModelSchemaBinding, display.id) is not None
    if model:
        frozen_ids = {
            pins.get(role + "_dataset_id") for role in ("training", "validation", "evaluation")
        }
        native_metadata = model.metadata_json or {}
        frozen_ids.update(
            native_metadata.get(key)
            for key in (
                "source_pose_training_dataset_id",
                "source_pose_validation_dataset_id",
                "source_pose_evaluation_dataset_id",
            )
        )
        fingerprints: set[str] = set()
        for frozen_item in session.scalars(
            select(PoseTrainingDatasetItem)
            .join(PoseTrainingDataset)
            .where(
                PoseTrainingDataset.project_id == project_id,
                PoseTrainingDatasetItem.dataset_id.in_([i for i in frozen_ids if i]),
            )
        ):
            provenance = frozen_item.acquisition_provenance_json or {}
            fingerprints.update((frozen_item.video_id, frozen_item.video_sha256))
            fingerprints.update(_still_fingerprints(provenance.get("pose_still_source") or {}))
        for inference in session.scalars(
            jobs.where(
                Job.job_type == "video_tracking",
                Job.request_json["model_id"].as_string() == model.id,
            )
        ):
            job_request = inference.request_json or {}
            video = videos.get(job_request.get("video_id", ""))
            if (
                not video
                or job_request.get("created_by_workflow")
                or job_request.get("parent_job_id")
                or job_request.get("scoring_job_id")
            ):
                continue
            identity = {video.id, video.sha256} | _still_fingerprints(sources[video.id])
            if fingerprints.isdisjoint(identity):
                result.inference_id, result.inference_status = inference.id, inference.status
                break
        for comparison in session.scalars(jobs.where(Job.job_type == "pose_evaluation")):
            request = comparison.request_json or {}
            if model.id not in (request.get("model_ids") or []):
                continue
            if training and (
                request.get("guided_round_id") != training.source_round_id
                or request.get("evaluation_dataset_id") != pins.get("evaluation_dataset_id")
            ):
                continue
            result.evaluation_id, result.evaluation_status = comparison.id, comparison.status
            break
    return result
