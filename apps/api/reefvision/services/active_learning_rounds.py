"""Reproducible active-learning acquisition rounds built on review queues."""

from __future__ import annotations

from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from reefvision.config import Settings
from reefvision.db.models import (
    ActiveLearningRound,
    ClassificationPrediction,
    DatasetVersion,
    ImageAsset,
    ModelRegistration,
    PredictionProposal,
    Project,
    ReviewQueueItem,
)
from reefvision.db.models.project import utc_now
from reefvision.domain.errors import ConflictError, NotFoundError, ValidationError
from reefvision.schemas.active_learning import (
    AcquisitionQueueScope,
    ActiveLearningFeedbackResponse,
    ActiveLearningRoundCreateRequest,
    ActiveLearningRoundResponse,
    GuidedDecisionRequest,
    GuidedProgressResponse,
    GuidedTrainingResponse,
)
from reefvision.schemas.dataset_versions import DatasetVersionCreateRequest, ManualSplitAssignment
from reefvision.schemas.review_queues import ReviewQueueCreateRequest, ReviewScoreWeights
from reefvision.services.guided_learning import (
    guided_progress,
    guided_roster,
    prepare_guided_training,
    record_guided_decision,
)
from reefvision.services.mask_aware_dataset_versions import MaskAwareDatasetVersionService
from reefvision.services.review_queue_transaction_16 import begin_serialized_review_triage
from reefvision.services.review_queues import ReviewQueueService
from reefvision.storage.datasets import canonical_json_sha256

_STRATEGY_WEIGHTS: dict[str, ReviewScoreWeights] = {
    "hybrid": ReviewScoreWeights(),
    "uncertainty": ReviewScoreWeights(
        low_mean_confidence=34,
        low_min_confidence=22,
        pending_proposals=12,
        rejection_rate=8,
        count_disagreement=14,
        unresolved_qc_severity=6,
        rare_class_presence=4,
        edited_acceptance_rate=6,
        unreviewed_state=8,
        missing_group_metadata=0,
        incomplete_provenance=2,
        recent_import=2,
        stale_review_state=2,
    ),
    "rare_class": ReviewScoreWeights(
        low_mean_confidence=16,
        low_min_confidence=8,
        pending_proposals=8,
        rejection_rate=6,
        count_disagreement=8,
        unresolved_qc_severity=10,
        rare_class_presence=38,
        edited_acceptance_rate=4,
        unreviewed_state=8,
        missing_group_metadata=2,
        incomplete_provenance=4,
        recent_import=3,
        stale_review_state=3,
    ),
    "quality": ReviewScoreWeights(
        low_mean_confidence=10,
        low_min_confidence=6,
        pending_proposals=6,
        rejection_rate=10,
        count_disagreement=12,
        unresolved_qc_severity=34,
        rare_class_presence=4,
        edited_acceptance_rate=8,
        unreviewed_state=10,
        missing_group_metadata=5,
        incomplete_provenance=12,
        recent_import=2,
        stale_review_state=8,
    ),
}


class ActiveLearningRoundService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.review_queues = ReviewQueueService(session, settings)

    def _project(self, project_id: str) -> Project:
        project = self.session.get(Project, project_id)
        if project is None:
            raise NotFoundError("Project not found")
        return project

    def _round(self, round_id: str) -> ActiveLearningRound:
        round_record = self.session.get(ActiveLearningRound, round_id)
        if round_record is None:
            raise NotFoundError("Active-learning round not found")
        return round_record

    def _dataset_version(self, project_id: str, version_id: str | None) -> DatasetVersion | None:
        if version_id is None:
            return None
        version = self.session.get(DatasetVersion, version_id)
        if version is None or version.project_id != project_id:
            raise ValidationError("Dataset version must belong to the selected project")
        if version.status != "complete":
            raise ValidationError("Active learning requires a complete dataset version")
        return version

    def _model_ids(self, project_id: str, requested: list[str]) -> list[str]:
        model_ids = sorted(set(requested))
        if not model_ids:
            return []
        models = list(
            self.session.scalars(
                select(ModelRegistration).where(ModelRegistration.id.in_(model_ids))
            )
        )
        if len(models) != len(model_ids) or any(model.project_id != project_id for model in models):
            raise ValidationError("All acquisition models must belong to the selected project")
        return model_ids

    def _selected_items(self, round_record: ActiveLearningRound) -> list[ReviewQueueItem]:
        item_ids = [
            str(item["queue_item_id"])
            for item in round_record.selection_manifest_json.get("items", [])
            if isinstance(item, dict) and item.get("queue_item_id")
        ]
        if not item_ids:
            return []
        items = list(
            self.session.scalars(select(ReviewQueueItem).where(ReviewQueueItem.id.in_(item_ids)))
        )
        by_id = {item.id: item for item in items}
        return [by_id[item_id] for item_id in item_ids if item_id in by_id]

    def create_round(
        self,
        project_id: str,
        request: ActiveLearningRoundCreateRequest,
    ) -> ActiveLearningRoundResponse:
        begin_serialized_review_triage(self.session)
        self._project(project_id)
        version = self._dataset_version(project_id, request.dataset_version_id)
        model_ids = self._model_ids(project_id, request.model_ids)
        training_ids = (
            guided_roster(self.session, project_id, request.guided, model_ids)
            if request.guided
            else None
        )
        diversity = request.strategy == "group_diversity"
        weights = _STRATEGY_WEIGHTS["uncertainty" if diversity else request.strategy]
        queue_request = ReviewQueueCreateRequest(
            signal_weights=weights,
            created_by=request.created_by,
        )
        queue = self.review_queues.prepare_acquisition_queue(
            project_id,
            version,
            queue_request,
            AcquisitionQueueScope(model_ids=model_ids, requested_size=request.requested_size),
            training_image_ids=training_ids,
            scoring_model_id=request.guided.incumbent_model_id if request.guided else None,
            diversify_groups=diversity,
        )
        selected = list(
            self.session.scalars(
                select(ReviewQueueItem)
                .where(ReviewQueueItem.review_queue_id == queue.id)
                .order_by(ReviewQueueItem.rank_position, ReviewQueueItem.image_id)
            )
        )
        stable_items = [
            {
                "image_id": item.image_id,
                "rank_position": item.rank_position,
                "score": item.score,
                "input_checksum": item.input_checksum,
            }
            for item in selected
        ]
        identity_payload = {
            "schema_version": "active-learning-identity-0002",
            "project_id": project_id,
            "dataset_version_id": version.id if version else None,
            "strategy": request.strategy,
            "model_ids": model_ids,
            "requested_size": request.requested_size,
            "queue_formula_id": queue.formula_id,
            "queue_formula_version": queue.formula_version,
            "weights": weights.model_dump(mode="json"),
            "items": stable_items,
        }
        guide = {"guided": request.guided.model_dump(mode="json")} if request.guided else {}
        identity_payload.update(guide)
        selection_sha256 = canonical_json_sha256(identity_payload)
        existing = self.session.scalar(
            select(ActiveLearningRound).where(
                ActiveLearningRound.project_id == project_id,
                ActiveLearningRound.selection_sha256 == selection_sha256,
            )
        )
        if existing is not None:
            self.session.rollback()
            return ActiveLearningRoundResponse.model_validate(existing)

        manifest = {
            **identity_payload,
            "schema_version": "active-learning-0002",
            "prediction_source": "live_at_acquisition",
            "review_queue_id": queue.id,
            "items": [
                {
                    **stable,
                    "queue_item_id": item.id,
                    "reason_summary": item.reason_summary,
                    "score_breakdown": item.score_breakdown_json,
                    "signal_values": item.signal_values_json,
                }
                for stable, item in zip(stable_items, selected, strict=True)
            ],
        }
        round_record = ActiveLearningRound(
            project_id=project_id,
            dataset_version_id=version.id if version else None,
            review_queue_id=queue.id,
            name=request.name.strip(),
            strategy=request.strategy,
            status="open",
            requested_size=request.requested_size,
            selected_count=len(selected),
            model_ids_json=model_ids,
            strategy_config_json={"weights": weights.model_dump(mode="json"), **guide},
            selection_manifest_json=manifest,
            selection_sha256=selection_sha256,
            feedback_summary_json={},
            created_by=request.created_by or "local_user",
        )
        self.session.add(round_record)
        self.session.commit()
        self.session.refresh(round_record)
        return ActiveLearningRoundResponse.model_validate(round_record)

    def list_rounds(self, project_id: str) -> list[ActiveLearningRoundResponse]:
        self._project(project_id)
        statement = (
            select(ActiveLearningRound)
            .where(ActiveLearningRound.project_id == project_id)
            .order_by(ActiveLearningRound.created_at.desc(), ActiveLearningRound.id)
        )
        return [
            ActiveLearningRoundResponse.model_validate(item)
            for item in self.session.scalars(statement)
        ]

    def get_round(self, round_id: str) -> ActiveLearningRoundResponse:
        return ActiveLearningRoundResponse.model_validate(self._round(round_id))

    def prepare_training(self, round_id: str) -> GuidedTrainingResponse:
        begin_serialized_review_triage(self.session)
        return prepare_guided_training(self.session, self.settings, self._round(round_id))

    def progress(self, round_id: str) -> GuidedProgressResponse:
        return guided_progress(self.session, self._round(round_id))

    def decide(self, round_id: str, decision: GuidedDecisionRequest) -> ActiveLearningRoundResponse:
        begin_serialized_review_triage(self.session)
        record = self._round(round_id)
        record_guided_decision(self.session, record, decision)
        return ActiveLearningRoundResponse.model_validate(record)

    def feedback(self, round_id: str) -> ActiveLearningFeedbackResponse:
        round_record = self._round(round_id)
        summary = dict(round_record.feedback_summary_json or {})
        if round_record.status == "complete" and "completion_fraction" in summary:
            return ActiveLearningFeedbackResponse.model_validate(
                {
                    **summary,
                    "round_id": round_record.id,
                    "status": round_record.status,
                    "selected_count": round_record.selected_count,
                }
            )
        items = self._selected_items(round_record)
        state_counts = Counter(item.review_state for item in items)
        image_ids = [item.image_id for item in items]
        prediction_counts: Counter[str] = Counter()
        if image_ids:
            proposal_query = select(
                PredictionProposal.geometry_kind, PredictionProposal.review_status
            ).where(PredictionProposal.image_id.in_(image_ids))
            classification_query = select(ClassificationPrediction.status).where(
                ClassificationPrediction.image_id.in_(image_ids)
            )
            guide = (round_record.strategy_config_json or {}).get("guided")
            evidence_models = (
                [guide["incumbent_model_id"]] if guide else round_record.model_ids_json
            )
            if evidence_models:
                proposal_query = proposal_query.where(
                    PredictionProposal.model_id.in_(evidence_models)
                )
                classification_query = classification_query.where(
                    ClassificationPrediction.model_id.in_(evidence_models)
                )
            for geometry, status in self.session.execute(proposal_query):
                task = (
                    "segmentation" if geometry in {"polygon_mask", "raster_mask"} else "detection"
                )
                prediction_counts[f"{task}_{status}"] += 1
            for status in self.session.scalars(classification_query):
                prediction_counts[f"classification_{status}"] += 1
        completed_ids = {item.image_id for item in items if item.review_state == "completed"}
        reviewed_completed = 0
        if completed_ids:
            reviewed_completed = (
                self.session.scalar(
                    select(func.count(ImageAsset.id)).where(
                        ImageAsset.project_id == round_record.project_id,
                        ImageAsset.id.in_(completed_ids),
                        ImageAsset.annotation_status == "reviewed",
                    )
                )
                or 0
            )
        terminal = state_counts["completed"] + state_counts["skipped"]
        return ActiveLearningFeedbackResponse(
            round_id=round_record.id,
            status=round_record.status,
            selected_count=round_record.selected_count,
            pending_count=state_counts["pending"],
            in_progress_count=state_counts["in_progress"],
            completed_count=state_counts["completed"],
            reviewed_completed_image_count=reviewed_completed,
            skipped_count=state_counts["skipped"],
            completion_fraction=terminal / max(round_record.selected_count, 1),
            prediction_review_counts=dict(sorted(prediction_counts.items())),
            feedback_dataset_version_id=summary.get("feedback_dataset_version_id"),
            feedback_manifest_sha256=summary.get("feedback_manifest_sha256"),
        )

    def _feedback_dataset(
        self,
        round_record: ActiveLearningRound,
        completed_items: list[ReviewQueueItem],
    ) -> DatasetVersion | None:
        if not completed_items:
            return None
        existing_id = dict(round_record.feedback_summary_json or {}).get(
            "feedback_dataset_version_id"
        )
        if isinstance(existing_id, str):
            existing = self.session.get(DatasetVersion, existing_id)
            if existing is not None and existing.project_id == round_record.project_id:
                return existing

        completed_image_ids = list(dict.fromkeys(item.image_id for item in completed_items))
        images = list(
            self.session.scalars(
                select(ImageAsset).where(
                    ImageAsset.project_id == round_record.project_id,
                    ImageAsset.id.in_(completed_image_ids),
                )
            )
        )
        images_by_id = {image.id: image for image in images}
        missing_ids = [image_id for image_id in completed_image_ids if image_id not in images_by_id]
        if missing_ids:
            raise ConflictError(
                "One or more selected review images no longer belong to the project"
            )
        not_reviewed = [
            images_by_id[image_id].original_filename
            for image_id in completed_image_ids
            if images_by_id[image_id].annotation_status != "reviewed"
        ]
        if not_reviewed:
            examples = ", ".join(not_reviewed[:5])
            suffix = "" if len(not_reviewed) <= 5 else f" (+{len(not_reviewed) - 5} more)"
            raise ConflictError(
                "Completed active-learning items must be marked reviewed in the annotation "
                f"workspace before closing the round: {examples}{suffix}"
            )

        versions = MaskAwareDatasetVersionService(self.session, self.settings)
        completed_ids = set(completed_image_ids)
        if completed_ids & versions.versions.project_holdout_image_ids(round_record.project_id):
            raise ConflictError(
                "A completed selection is now reserved for validation or testing. "
                "Create a new acquisition round with the remaining eligible images."
            )
        if (round_record.strategy_config_json or {}).get("guided") and (
            completed_ids & versions.versions.project_training_image_ids(round_record.project_id)
        ):
            raise ConflictError(
                "A completed selection has already been assigned to training. "
                "Create a new acquisition round with the remaining unassigned images."
            )
        parent = self._dataset_version(round_record.project_id, round_record.dataset_version_id)
        dataset_request = DatasetVersionCreateRequest(
            name=f"{round_record.name[:160]} — feedback",
            notes=(
                "Immutable post-review dataset produced by active-learning round "
                f"{round_record.id}. This training feedback contains exactly the completed "
                "selections with reviewed annotations. Historical validation and test images, "
                "matching source files and their groups are protected."
            ),
            creator=round_record.created_by,
            parent_version_id=parent.id if parent is not None else None,
            eligible_annotation_statuses=["reviewed"],
            split_method="manual",
            manual_assignments=[
                ManualSplitAssignment(image_id=image_id, split="train")
                for image_id in completed_image_ids
            ],
        )
        created = versions.create_version(
            round_record.project_id,
            dataset_request,
            commit=False,
            image_ids=completed_ids,
        )
        return self.session.get(DatasetVersion, created.id)

    def complete_round(self, round_id: str) -> ActiveLearningRoundResponse:
        begin_serialized_review_triage(self.session)
        round_record = self._round(round_id)
        if round_record.status == "complete":
            return ActiveLearningRoundResponse.model_validate(round_record)
        feedback = self.feedback(round_id)
        if feedback.pending_count or feedback.in_progress_count:
            raise ConflictError(
                "Complete or skip every selected review item before closing the round"
            )

        items = self._selected_items(round_record)
        completed_items = [item for item in items if item.review_state == "completed"]
        feedback_dataset = self._feedback_dataset(round_record, completed_items)
        summary = {
            **(round_record.feedback_summary_json or {}),
            **feedback.model_dump(
                exclude={"round_id", "status", "selected_count"}, exclude_none=True
            ),
        }
        if feedback_dataset is not None:
            summary.update(
                {
                    "feedback_dataset_version_id": feedback_dataset.id,
                    "feedback_manifest_sha256": feedback_dataset.manifest_sha256,
                    "feedback_dataset_image_count": feedback_dataset.image_count,
                    "feedback_dataset_annotation_count": feedback_dataset.annotation_count,
                    "feedback_dataset_mask_annotation_count": (
                        feedback_dataset.mask_annotation_count
                    ),
                    "completed_image_ids": list(
                        dict.fromkeys(item.image_id for item in completed_items)
                    ),
                }
            )
        round_record.feedback_summary_json = summary
        round_record.status = "complete"
        round_record.completed_at = utc_now()
        self.session.commit()
        self.session.refresh(round_record)
        return ActiveLearningRoundResponse.model_validate(round_record)
