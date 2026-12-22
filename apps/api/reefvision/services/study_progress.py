"""Project-scoped projections of the original scientific records for Overview."""

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from reefvision.db.models.active_learning_round import ActiveLearningRound
from reefvision.db.models.annotation import Annotation
from reefvision.db.models.dataset_version import DatasetVersion
from reefvision.db.models.dataset_version_item import DatasetVersionItem
from reefvision.db.models.image import ImageAsset
from reefvision.db.models.job import Job
from reefvision.db.models.label_class import LabelClass
from reefvision.db.models.mask_annotation import MaskAnnotation
from reefvision.db.models.model_registration import ModelRegistration
from reefvision.db.models.quality_control_run import QualityControlRun
from reefvision.db.models.training_run import TrainingRun
from reefvision.domain.errors import NotFoundError
from reefvision.schemas.study_progress import StudyIntent, StudyProgress, StudyTask


def read_study_progress(
    session: Session,
    project_id: str,
    task: StudyTask,
    intent: StudyIntent,
    dataset_id: str | None,
    model_id: str | None,
) -> StudyProgress:
    if task == "pose":
        from reefvision.services.study_pose_progress import read_pose_progress

        return read_pose_progress(session, project_id, intent, dataset_id, model_id)

    images = select(func.count(ImageAsset.id)).where(ImageAsset.project_id == project_id)
    reviewed = images.where(ImageAsset.annotation_status == "reviewed")
    geometry = Annotation if task == "detect" else MaskAnnotation
    accepted = select(geometry.id).where(
        geometry.image_id == ImageAsset.id, geometry.deleted_at.is_(None)
    )
    if task == "segment":
        accepted = accepted.where(
            MaskAnnotation.status == "verified", MaskAnnotation.label_class_id.is_not(None)
        )
    result = StudyProgress(
        media_count=session.scalar(images) or 0,
        label_count=session.scalar(
            select(func.count(LabelClass.id)).where(
                LabelClass.project_id == project_id, LabelClass.is_active.is_(True)
            )
        )
        or 0,
        reviewed_count=session.scalar(reviewed) or 0,
        reviewed_groups=session.scalar(
            select(
                func.count(func.distinct(func.coalesce(ImageAsset.group_key, ImageAsset.id)))
            ).where(ImageAsset.project_id == project_id, ImageAsset.annotation_status == "reviewed")
        )
        or 0,
        positive_count=session.scalar(reviewed.where(accepted.exists())) or 0,
    )
    versions = select(DatasetVersion).where(
        DatasetVersion.project_id == project_id, DatasetVersion.status == "complete"
    )
    positives = (
        DatasetVersion.annotation_count
        if task == "detect"
        else DatasetVersion.mask_annotation_count
    )
    versions = versions.where(positives > 0)
    if dataset_id:
        versions = versions.where(DatasetVersion.id == dataset_id)

    models = select(ModelRegistration).where(
        ModelRegistration.project_id == project_id,
        ModelRegistration.purpose == ("detector" if task == "detect" else "segmenter"),
        ModelRegistration.task == task,
    )
    selected = None
    if model_id or intent != "train":
        if model_id:
            models = models.where(ModelRegistration.id == model_id)
        options = list(
            session.scalars(models.order_by(ModelRegistration.created_at.desc()).limit(2))
        )
        selected = options[0] if len(options) == 1 else None
        if model_id and selected is None:
            raise NotFoundError("The selected model is unavailable for this project and task.")
    if selected and intent == "improve":
        result.incumbent_id = selected.id
        guided = ActiveLearningRound.strategy_config_json["guided"]
        parent_id = guided["training_parent_version_id"].as_string()
        round_record = session.scalar(
            select(ActiveLearningRound)
            .where(
                ActiveLearningRound.project_id == project_id,
                guided["incumbent_model_id"].as_string() == selected.id,
                guided["task"].as_string() == task,
                parent_id.in_(versions.with_only_columns(DatasetVersion.id)),
            )
            .order_by(ActiveLearningRound.created_at.desc(), ActiveLearningRound.id.desc())
            .limit(1)
        )
        if round_record:
            round_parent = round_record.strategy_config_json["guided"]["training_parent_version_id"]
            versions = versions.where(DatasetVersion.id == round_parent)
            result.round_id, result.round_status = round_record.id, round_record.status
            prep = round_record.feedback_summary_json.get("guided_training") or {}
            result.round_training_draft_id = prep.get("training_draft_id")
            result.round_dataset_id = prep.get("training_dataset_version_id")
    version = session.scalar(versions.order_by(DatasetVersion.version_number.desc()).limit(1))
    if dataset_id and not version:
        raise NotFoundError("The selected dataset has no frozen labels for this study.")
    if version:
        result.dataset_id, result.dataset_name = version.id, version.name
        result.split_counts = {
            split: count
            for split, count in session.execute(
                select(DatasetVersionItem.split, func.count())
                .where(DatasetVersionItem.dataset_version_id == version.id)
                .group_by(DatasetVersionItem.split)
            )
        }
    qc = select(QualityControlRun).where(
        QualityControlRun.project_id == project_id,
        or_(
            QualityControlRun.dataset_version_id.is_(None),
            QualityControlRun.dataset_version_id == result.dataset_id,
        ),
    )
    check = session.scalar(qc.order_by(QualityControlRun.created_at.desc()).limit(1))
    if check:
        result.qc_status, result.findings = check.status, check.issue_count

    if version and (
        intent == "train" or (result.round_training_draft_id and result.round_dataset_id)
    ):
        runs = select(TrainingRun).where(
            TrainingRun.project_id == project_id, TrainingRun.task == task
        )
        if intent == "improve":
            runs = runs.where(
                TrainingRun.initial_checkpoint_model_id == result.incumbent_id,
                TrainingRun.draft_id == result.round_training_draft_id,
            )
        else:
            runs = runs.where(TrainingRun.initial_checkpoint_source == "scratch")
        run = session.scalar(
            runs.where(TrainingRun.dataset_version_id == (result.round_dataset_id or version.id))
            .order_by(TrainingRun.created_at.desc())
            .limit(1)
        )
        if run:
            result.train_run_id, result.train_name, result.train_status = (
                run.id,
                run.run_name,
                run.status,
            )
            if run.registered_model_id:
                result.candidate_id = run.registered_model_id
                result.inference_training_dataset_id = run.dataset_version_id
                selected = session.scalar(
                    select(ModelRegistration).where(
                        ModelRegistration.id == run.registered_model_id,
                        ModelRegistration.project_id == project_id,
                    )
                )
    if selected:
        result.model_id, result.model_name = selected.id, selected.display_name
        if intent == "improve" and not result.candidate_id:
            return result
        jobs = select(Job).where(Job.project_id == project_id)
        evaluation = session.scalar(
            jobs.where(
                Job.job_type
                == (
                    "learning_evaluation"
                    if task == "detect"
                    else "segmentation_learning_evaluation"
                ),
                Job.request_json["candidate_model_id"].as_string() == selected.id,
                Job.request_json["dataset_version_id"].as_string()
                == (result.round_dataset_id or result.dataset_id),
            )
            .order_by(Job.created_at.desc())
            .limit(1)
        )
        if evaluation:
            result.evaluation_id, result.evaluation_status = evaluation.id, evaluation.status
        if not result.inference_training_dataset_id:
            result.inference_training_dataset_id = session.scalar(
                select(TrainingRun.dataset_version_id)
                .where(
                    TrainingRun.project_id == project_id,
                    TrainingRun.registered_model_id == selected.id,
                    TrainingRun.dataset_version_id.is_not(None),
                )
                .order_by(TrainingRun.created_at.desc(), TrainingRun.id.desc())
                .limit(1)
            )
        ordinary = jobs.where(
            Job.job_type == "inference",
            Job.request_json["model_id"].as_string() == selected.id,
            func.coalesce(Job.request_json["evaluation_only"].as_boolean(), False).is_(False),
            Job.request_json["comparison_id"].as_string().is_(None),
        )
        if result.inference_training_dataset_id:
            requested = func.json_each(Job.request_json, "$.image_ids").table_valued("value")
            frozen = select(DatasetVersionItem.image_id).where(
                DatasetVersionItem.dataset_version_id == result.inference_training_dataset_id
            )
            ordinary = ordinary.where(
                select(1)
                .select_from(requested)
                .join(ImageAsset, ImageAsset.id == requested.c.value)
                .where(ImageAsset.project_id == project_id, ImageAsset.id.not_in(frozen))
                .exists()
            )
        inference = session.scalar(ordinary.order_by(Job.created_at.desc(), Job.id.desc()).limit(1))
        if inference:
            result.inference_id, result.inference_status = inference.id, inference.status
    return result
