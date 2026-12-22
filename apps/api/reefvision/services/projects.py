"""Project and class domain services."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import func, literal, select, union_all, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from reefvision.config import Settings
from reefvision.db.models import (
    ActiveLearningRound,
    Annotation,
    AnnotationEvent,
    ClassificationPrediction,
    DatasetVersion,
    ImageAsset,
    ImageLabel,
    LabelClass,
    MaskAnnotation,
    MaskAnnotationEvent,
    ModelRegistration,
    ModelRuntimeSelection,
    PoseActiveLearningRound,
    PredictionProposal,
    Project,
    ProjectExchangePackage,
    QualityControlIssue,
    ReviewerLabRoundRecord,
    ReviewQueue,
    ReviewQueueItem,
    ScientificRecord,
    VideoAsset,
    VideoTrack,
)
from reefvision.domain.errors import ConflictError, NotFoundError
from reefvision.repositories.projects import LabelClassRepository, ProjectRepository
from reefvision.schemas.projects import (
    LabelClassCreate,
    LabelClassMergeCountResponse,
    LabelClassMergeRequest,
    LabelClassMergeResponse,
    LabelClassResponse,
    LabelClassUpdate,
    LabelClassUsageCountResponse,
    LabelClassUsageResponse,
    OverviewObservation,
    ProjectCreate,
    ProjectOverviewResponse,
    ProjectSummaryResponse,
    ProjectUpdate,
)
from reefvision.services.annotations import annotation_snapshot
from reefvision.services.georeferencing_invalidation import (
    STALE_REASON_PROJECT_SURFACE_REFERENCE_CHANGED,
    GeoreferencingInvalidationService,
)
from reefvision.storage.projects import (
    create_managed_project_directory,
    remove_empty_project_directory,
)


def slugify(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", normalized).strip("-").lower()
    return slug or "project"


USAGE_CATEGORY_ORDER = [
    "annotations_active",
    "annotations_deleted",
    "annotation_history",
    "mask_annotations_active",
    "mask_annotations_deleted",
    "mask_annotation_history",
    "image_labels_active",
    "image_labels_deleted",
    "video_tracks_active",
    "video_tracks_deleted",
    "classification_predictions",
    "prediction_proposals",
    "quality_control_issues",
    "review_queue_items",
    "dataset_versions",
    "model_registrations",
    "model_runtime_selections",
    "reviewer_lab_rounds",
]

USAGE_CATEGORY_META: dict[str, tuple[str, bool, bool]] = {
    "annotations_active": ("Active annotations", True, False),
    "annotations_deleted": ("Deleted annotations", False, True),
    "annotation_history": ("Annotation history events", False, True),
    "mask_annotations_active": ("Active mask annotations", True, False),
    "mask_annotations_deleted": ("Deleted mask annotations", False, True),
    "mask_annotation_history": ("Mask annotation history events", False, True),
    "image_labels_active": ("Active image-level classifications", True, False),
    "image_labels_deleted": ("Deleted image-level classifications", False, True),
    "video_tracks_active": ("Active video tracks", False, True),
    "video_tracks_deleted": ("Deleted video tracks", False, True),
    "classification_predictions": ("Classification predictions", False, True),
    "prediction_proposals": ("Prediction proposals", True, False),
    "quality_control_issues": ("Quality-control issues", True, False),
    "review_queue_items": ("Review-queue items", True, False),
    "dataset_versions": ("Immutable dataset versions", False, True),
    "model_registrations": ("Registered model class maps", False, True),
    "model_runtime_selections": ("Frozen model runtime selections", False, True),
    "reviewer_lab_rounds": ("Pinned Reviewer Lab sources", False, True),
}

# Class merge and reassign-delete currently handle only boxes, predictions and
# selected QC records. These modalities must not be orphaned or cascade-deleted.
UNHANDLED_CLASS_REFERENCE_CATEGORIES = (
    "mask_annotations_active",
    "mask_annotations_deleted",
    "mask_annotation_history",
    "image_labels_active",
    "image_labels_deleted",
    "video_tracks_active",
    "video_tracks_deleted",
    "classification_predictions",
    "reviewer_lab_rounds",
)


@dataclass(slots=True)
class LabelClassUsageSnapshot:
    counts: dict[str, int]
    reference_ids: dict[str, list[str]]
    reference_fingerprint: str
    delete_blockers: list[str]
    compatibility_warnings: list[str]

    @property
    def total_references(self) -> int:
        return sum(self.counts.values())

    @property
    def mutable_reference_count(self) -> int:
        return sum(
            count for key, count in self.counts.items() if count > 0 and USAGE_CATEGORY_META[key][1]
        )

    @property
    def immutable_reference_count(self) -> int:
        return sum(
            count for key, count in self.counts.items() if count > 0 and USAGE_CATEGORY_META[key][2]
        )

    @property
    def can_delete(self) -> bool:
        return self.total_references == 0


def _contains_label_class_reference(payload: object, class_id: str) -> bool:
    if not isinstance(payload, dict):
        return False
    return payload.get("label_class_id") == class_id


def _model_map_contains_class(class_map: dict[str, Any], class_id: str) -> bool:
    mapping = class_map.get("mapping")
    provider_classes = class_map.get("provider_classes")
    return (isinstance(mapping, dict) and class_id in mapping.values()) or (
        isinstance(provider_classes, dict)
        and any(
            _contains_label_class_reference(entry, class_id) for entry in provider_classes.values()
        )
    )


def _replace_class_id_list(
    values: list[str], source_class_id: str, target_class_id: str
) -> list[str]:
    replaced: list[str] = []
    seen: set[str] = set()
    for value in values:
        next_value = target_class_id if value == source_class_id else value
        if next_value in seen:
            continue
        replaced.append(next_value)
        seen.add(next_value)
    return replaced


class ProjectService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.projects = ProjectRepository(session)
        self.classes = LabelClassRepository(session)

    def list_projects(self, *, include_archived: bool = False) -> list[Project]:
        return self.projects.list(include_archived=include_archived)

    def list_project_summaries(
        self, *, include_archived: bool = False
    ) -> list[ProjectSummaryResponse]:
        return [
            ProjectSummaryResponse(
                id=row.project.id,
                name=row.project.name,
                slug=row.project.slug,
                description=row.project.description,
                storage_root=row.project.storage_root,
                default_annotation_type=row.project.default_annotation_type,
                georeference_height_offset_m=row.project.georeference_height_offset_m,
                georeference_height_evidence=row.project.georeference_height_evidence,
                created_at=row.project.created_at,
                updated_at=row.project.updated_at,
                archived_at=row.project.archived_at,
                label_class_count=row.label_class_count,
                active_label_class_count=row.active_label_class_count,
            )
            for row in self.projects.list_summaries(include_archived=include_archived)
        ]

    def overview(self, project_id: str) -> ProjectOverviewResponse:
        self.get_project(project_id)
        image_counts = self.session.execute(
            select(ImageAsset.annotation_status, func.count())
            .where(ImageAsset.project_id == project_id)
            .group_by(ImageAsset.annotation_status)
        )
        rounds = union_all(
            select(
                ActiveLearningRound.name,
                ActiveLearningRound.status,
                ActiveLearningRound.selected_count,
                ActiveLearningRound.created_at,
                ActiveLearningRound.id,
                literal("image").label("kind"),
            ).where(ActiveLearningRound.project_id == project_id),
            select(
                PoseActiveLearningRound.name,
                PoseActiveLearningRound.status,
                PoseActiveLearningRound.selected_count,
                PoseActiveLearningRound.created_at,
                PoseActiveLearningRound.id,
                literal("pose"),
            ).where(PoseActiveLearningRound.project_id == project_id),
        ).subquery()
        latest = self.session.execute(
            select(rounds).order_by(rounds.c.created_at.desc(), rounds.c.id.desc()).limit(1)
        ).first()
        observation = self.session.scalar(
            select(ScientificRecord)
            .where(ScientificRecord.project_id == project_id)
            .order_by(ScientificRecord.created_at.desc(), ScientificRecord.id.desc())
            .limit(1)
        )
        return ProjectOverviewResponse(
            latest_round_kind=latest.kind if latest else None,
            recent_observation=OverviewObservation(
                variable=observation.variable,
                value=observation.payload_json["value"],
                unit=observation.payload_json["unit"],
                source_kind=observation.source_kind,
                qc=observation.payload_json.get("qc", "unassessed"),
            )
            if observation
            else None,
            image_status_counts={status: count for status, count in image_counts},
            dataset_versions=self.session.scalar(
                select(func.count()).where(DatasetVersion.project_id == project_id)
            )
            or 0,
            active_image_models=list(
                self.session.scalars(
                    select(ModelRegistration.display_name)
                    .where(
                        ModelRegistration.project_id == project_id,
                        ModelRegistration.purpose.in_(["detector", "segmenter"]),
                        ModelRegistration.metadata_json["active_for_predictions"]
                        .as_boolean()
                        .is_(True),
                    )
                    .order_by(ModelRegistration.display_name)
                )
            ),
            registered_models=self.session.scalar(
                select(func.count()).where(ModelRegistration.project_id == project_id)
            )
            or 0,
            videos=self.session.scalar(
                select(func.count()).where(VideoAsset.project_id == project_id)
            )
            or 0,
            scientific_records=self.session.scalar(
                select(func.count()).where(ScientificRecord.project_id == project_id)
            )
            or 0,
            open_issues=self.session.scalar(
                select(func.count()).where(
                    QualityControlIssue.project_id == project_id,
                    QualityControlIssue.status == "open",
                )
            )
            or 0,
            latest_round=latest.name if latest else None,
            latest_round_status=latest.status if latest else None,
            latest_round_samples=latest.selected_count if latest else None,
        )

    def get_project(self, project_id: str) -> Project:
        project = self.projects.get(project_id)
        if project is None:
            raise NotFoundError("Project not found")
        return project

    def _unique_generated_slug(self, name: str) -> str:
        base = slugify(name)
        candidate = base
        suffix = 2
        while self.projects.slug_exists(candidate):
            candidate = f"{base}-{suffix}"
            suffix += 1
        return candidate

    def create_project(self, payload: ProjectCreate, *, commit: bool = True) -> Project:
        project_id = str(uuid4())
        if payload.slug is not None:
            slug = slugify(payload.slug)
            if self.projects.slug_exists(slug):
                raise ConflictError("Project slug already exists")
        else:
            slug = self._unique_generated_slug(payload.name)

        storage_root = create_managed_project_directory(self.settings, project_id)
        project = Project(
            id=project_id,
            name=payload.name,
            slug=slug,
            description=payload.description,
            study_preferences=payload.study_preferences.model_dump(mode="json")
            if payload.study_preferences
            else None,
            storage_root=storage_root,
            georeference_height_offset_m=payload.georeference_height_offset_m,
            georeference_height_evidence=payload.georeference_height_evidence,
        )
        self.projects.add(project)

        try:
            if commit:
                self.session.commit()
            else:
                self.session.flush()
        except IntegrityError as exc:
            self.session.rollback()
            remove_empty_project_directory(self.settings, storage_root)
            raise ConflictError("Project or class values conflict with existing data") from exc
        self.session.refresh(project)
        return self.get_project(project.id)

    def update_project(self, project_id: str, payload: ProjectUpdate) -> Project:
        project = self.get_project(project_id)
        prefs = payload.study_preferences
        if prefs and (prefs.model_id or prefs.dataset_id):
            from reefvision.services.study_progress import read_study_progress

            read_study_progress(
                self.session,
                project_id,
                prefs.task,
                prefs.intent,
                str(prefs.dataset_id) if prefs.dataset_id else None,
                str(prefs.model_id) if prefs.model_id else None,
            )
        changes = payload.model_dump(mode="json", exclude_unset=True)
        georeferencing_changed = any(
            field in changes and changes[field] != getattr(project, field)
            for field in (
                "georeference_height_offset_m",
                "georeference_height_evidence",
            )
        )
        if "slug" in changes:
            requested_slug = slugify(changes["slug"])
            if self.projects.slug_exists(requested_slug, exclude_project_id=project_id):
                raise ConflictError("Project slug already exists")
            changes["slug"] = requested_slug
        for key, value in changes.items():
            setattr(project, key, value)
        if georeferencing_changed:
            GeoreferencingInvalidationService(self.session).mark_project_stale(
                project_id,
                reason=(STALE_REASON_PROJECT_SURFACE_REFERENCE_CHANGED),
            )

        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ConflictError("Project update conflicts with existing data") from exc
        return self.get_project(project_id)

    def archive_project(self, project_id: str) -> Project:
        project = self.get_project(project_id)
        if project.archived_at is None:
            project.archived_at = datetime.now(UTC)
            self.session.commit()
        return self.get_project(project_id)

    def _class(self, class_id: str) -> LabelClass:
        label_class = self.classes.get(class_id)
        if label_class is None:
            raise NotFoundError("Label class not found")
        return label_class

    def _pinned_reviewer_rounds(
        self, project_id: str, image_ids: set[str], queue_item_ids: set[str]
    ) -> list[ReviewerLabRoundRecord]:
        if not image_ids and not queue_item_ids:
            return []
        package = self.session.scalar(
            select(ProjectExchangePackage)
            .where(
                ProjectExchangePackage.project_id == project_id,
                ProjectExchangePackage.direction == "import",
                ProjectExchangePackage.status == "complete",
            )
            .order_by(ProjectExchangePackage.created_at.desc(), ProjectExchangePackage.id)
            .limit(1)
        )
        raw_map = (package.options_json or {}).get("origin_id_map") if package else None
        origin_map = raw_map if isinstance(raw_map, dict) else {}
        rounds = self.session.scalars(
            select(ReviewerLabRoundRecord).where(ReviewerLabRoundRecord.project_id == project_id)
        )
        return [
            row
            for row in rounds
            if any(
                origin_map.get(subject.get("image_id"), subject.get("image_id")) in image_ids
                or origin_map.get(subject.get("queue_item_id"), subject.get("queue_item_id"))
                in queue_item_ids
                for subject in row.plan_json.get("subjects", [])
            )
        ]

    def _usage_snapshot(self, label_class: LabelClass) -> LabelClassUsageSnapshot:
        # Class-merge approval must bind to exact references, not just counts.
        # A one-for-one swap within a category invalidates the review.
        reference_ids: dict[str, list[str]] = {key: [] for key in USAGE_CATEGORY_ORDER}

        annotations = list(
            self.session.scalars(
                select(Annotation).where(Annotation.label_class_id == label_class.id)
            )
        )
        reference_ids["annotations_active"] = [
            str(item.id) for item in annotations if item.deleted_at is None
        ]
        reference_ids["annotations_deleted"] = [
            str(item.id) for item in annotations if item.deleted_at is not None
        ]

        annotation_events = list(
            self.session.scalars(
                select(AnnotationEvent)
                .join(ImageAsset, ImageAsset.id == AnnotationEvent.image_id)
                .where(ImageAsset.project_id == label_class.project_id)
            )
        )
        reference_ids["annotation_history"] = [
            str(item.id)
            for item in annotation_events
            if _contains_label_class_reference(item.before_json, label_class.id)
            or _contains_label_class_reference(item.after_json, label_class.id)
        ]

        # These scientific modalities also carry class foreign keys. Omitting
        # them would allow DELETE to cascade through verified masks or image labels.
        masks = list(
            self.session.scalars(
                select(MaskAnnotation).where(MaskAnnotation.label_class_id == label_class.id)
            )
        )
        reference_ids["mask_annotations_active"] = [
            str(item.id) for item in masks if item.deleted_at is None
        ]
        reference_ids["mask_annotations_deleted"] = [
            str(item.id) for item in masks if item.deleted_at is not None
        ]

        mask_events = list(
            self.session.scalars(
                select(MaskAnnotationEvent)
                .join(ImageAsset, ImageAsset.id == MaskAnnotationEvent.image_id)
                .where(ImageAsset.project_id == label_class.project_id)
            )
        )
        reference_ids["mask_annotation_history"] = [
            str(item.id)
            for item in mask_events
            if _contains_label_class_reference(item.before_json, label_class.id)
            or _contains_label_class_reference(item.after_json, label_class.id)
        ]

        image_labels = list(
            self.session.scalars(
                select(ImageLabel).where(ImageLabel.label_class_id == label_class.id)
            )
        )
        reference_ids["image_labels_active"] = [
            str(item.id) for item in image_labels if item.deleted_at is None
        ]
        reference_ids["image_labels_deleted"] = [
            str(item.id) for item in image_labels if item.deleted_at is not None
        ]

        tracks = list(
            self.session.scalars(
                select(VideoTrack).where(VideoTrack.label_class_id == label_class.id)
            )
        )
        reference_ids["video_tracks_active"] = [
            item.id for item in tracks if item.deleted_at is None
        ]
        reference_ids["video_tracks_deleted"] = [
            item.id for item in tracks if item.deleted_at is not None
        ]
        reference_ids["classification_predictions"] = list(
            self.session.scalars(
                select(ClassificationPrediction.id).where(
                    ClassificationPrediction.label_class_id == label_class.id
                )
            )
        )

        prediction_records = list(
            self.session.scalars(
                select(PredictionProposal).where(
                    PredictionProposal.project_id == label_class.project_id,
                    PredictionProposal.label_class_id == label_class.id,
                )
            )
        )
        reference_ids["prediction_proposals"] = [str(item.id) for item in prediction_records]

        qc_reference_records = [
            item
            for item in self.session.scalars(
                select(QualityControlIssue).where(
                    QualityControlIssue.project_id == label_class.project_id
                )
            )
            if label_class.id in item.class_ids_json
        ]
        reference_ids["quality_control_issues"] = [str(item.id) for item in qc_reference_records]

        review_reference_records = [
            item
            for item in self.session.scalars(
                select(ReviewQueueItem).where(ReviewQueueItem.project_id == label_class.project_id)
            )
            if label_class.id in item.label_class_ids_json
        ]
        reference_ids["review_queue_items"] = [str(item.id) for item in review_reference_records]
        pinned_rounds = self._pinned_reviewer_rounds(
            label_class.project_id,
            {item.image_id for item in annotations if item.deleted_at is None}
            | {item.image_id for item in masks if item.deleted_at is None}
            | {item.image_id for item in image_labels if item.deleted_at is None},
            set(reference_ids["review_queue_items"]),
        )
        reference_ids["reviewer_lab_rounds"] = [row.id for row in pinned_rounds]

        reference_ids["dataset_versions"] = [
            str(item.id)
            for item in self.session.scalars(
                select(DatasetVersion).where(DatasetVersion.project_id == label_class.project_id)
            )
            if any(entry.get("id") == label_class.id for entry in item.class_map_json)
        ]

        reference_ids["model_registrations"] = [
            str(item.id)
            for item in self.session.scalars(
                select(ModelRegistration).where(
                    ModelRegistration.project_id == label_class.project_id
                )
            )
            if _model_map_contains_class(item.class_map_json, label_class.id)
        ]
        runtime_selections = [
            row
            for row in self.session.scalars(
                select(ModelRuntimeSelection).where(
                    ModelRuntimeSelection.project_id == label_class.project_id
                )
            )
            if any(
                (row.source_id_map_json or {}).get(identifier, identifier) == label_class.id
                for identifier in (row.snapshot_json.get("class_mapping") or {}).values()
                if isinstance(identifier, str)
            )
        ]
        reference_ids["model_runtime_selections"] = [row.id for row in runtime_selections]

        counts = {key: len(reference_ids[key]) for key in USAGE_CATEGORY_ORDER}
        # A stable record ID is insufficient merge-approval evidence: a pending
        # proposal or QC review can become accepted/closed (or revert) between
        # the researcher's usage review and execution. Bind those mutable states
        # and class memberships without changing the public count categories.
        # Queue ownership matters because saved Workflow Builder QC evidence
        # must never be relabeled, even while a researcher review is pending.
        queue_creator_by_id = {
            queue.id: queue.created_by
            for queue in self.session.scalars(
                select(ReviewQueue).where(ReviewQueue.project_id == label_class.project_id)
            )
        }
        canonical_inventory = [
            label_class.id,
            [[key, sorted(reference_ids[key])] for key in USAGE_CATEGORY_ORDER],
            {
                "active_annotations": [
                    annotation_snapshot(item)
                    for item in sorted(annotations, key=lambda item: item.id)
                    if item.deleted_at is None
                ],
                "runtime_selections": sorted(
                    (row.id, row.content_sha256) for row in runtime_selections
                ),
                "reviewer_lab_rounds": sorted((row.id, row.plan_sha256) for row in pinned_rounds),
                "prediction_review_states": [
                    [item.id, item.review_status]
                    for item in sorted(prediction_records, key=lambda item: item.id)
                ],
                "qc_review_states": [
                    [item.id, item.status, sorted(item.class_ids_json)]
                    for item in sorted(qc_reference_records, key=lambda item: item.id)
                ],
                "queue_review_states": [
                    [
                        item.id,
                        item.review_state,
                        item.review_queue_id,
                        queue_creator_by_id.get(item.review_queue_id),
                        sorted(item.label_class_ids_json),
                    ]
                    for item in sorted(review_reference_records, key=lambda item: item.id)
                ],
            },
        ]
        reference_fingerprint = hashlib.sha256(
            json.dumps(canonical_inventory, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest()

        delete_blockers: list[str] = []
        if counts["annotations_active"] > 0:
            delete_blockers.append(
                "Active annotations still use this class. Reassign or merge them first."
            )
        if counts["annotations_deleted"] > 0 or counts["annotation_history"] > 0:
            delete_blockers.append("Historical annotation records still reference this class.")
        if counts["mask_annotations_active"] > 0:
            delete_blockers.append("Verified mask annotations still reference this class.")
        if counts["mask_annotations_deleted"] > 0 or counts["mask_annotation_history"] > 0:
            delete_blockers.append("Historical mask records still reference this class.")
        if counts["image_labels_active"] > 0 or counts["image_labels_deleted"] > 0:
            delete_blockers.append("Image-level classification labels still reference this class.")
        for key in (
            "video_tracks_active",
            "video_tracks_deleted",
            "classification_predictions",
            "reviewer_lab_rounds",
            "model_runtime_selections",
        ):
            if counts[key]:
                delete_blockers.append(f"{USAGE_CATEGORY_META[key][0]} still reference this class.")
        if counts["prediction_proposals"] > 0:
            delete_blockers.append("Prediction proposals still reference this class.")
        if counts["quality_control_issues"] > 0:
            delete_blockers.append("Quality-control issues still reference this class.")
        if counts["review_queue_items"] > 0:
            delete_blockers.append("Review-queue items still reference this class.")
        if counts["dataset_versions"] > 0:
            delete_blockers.append("Immutable dataset versions still include this class.")
        if counts["model_registrations"] > 0:
            delete_blockers.append("Registered model class maps still reference this class.")

        compatibility_warnings: list[str] = []
        if counts["mask_annotations_deleted"] > 0 or counts["mask_annotation_history"] > 0:
            compatibility_warnings.append(
                "Historical mask annotations and events remain unchanged for auditability."
            )
        if counts["image_labels_deleted"] > 0:
            compatibility_warnings.append(
                "Deleted image-level classification labels remain in the scientific record."
            )
        if counts["dataset_versions"] > 0:
            compatibility_warnings.append(
                "Historical dataset versions keep their original class map for reproducibility."
            )
        if counts["model_registrations"] > 0:
            compatibility_warnings.append(
                "Registered model class maps keep their original source-to-class mapping."
            )
        if counts["annotations_deleted"] > 0 or counts["annotation_history"] > 0:
            compatibility_warnings.append(
                "Historical annotation events remain unchanged for auditability."
            )

        return LabelClassUsageSnapshot(
            counts=counts,
            reference_ids=reference_ids,
            reference_fingerprint=reference_fingerprint,
            delete_blockers=delete_blockers,
            compatibility_warnings=compatibility_warnings,
        )

    def _usage_response(
        self,
        label_class: LabelClass,
        snapshot: LabelClassUsageSnapshot,
    ) -> LabelClassUsageResponse:
        return LabelClassUsageResponse(
            class_id=label_class.id,
            project_id=label_class.project_id,
            class_name=label_class.name,
            reference_fingerprint=snapshot.reference_fingerprint,
            is_active=label_class.is_active,
            archived_at=label_class.archived_at,
            total_references=snapshot.total_references,
            mutable_reference_count=snapshot.mutable_reference_count,
            immutable_reference_count=snapshot.immutable_reference_count,
            can_delete=snapshot.can_delete,
            delete_blockers=snapshot.delete_blockers,
            compatibility_warnings=snapshot.compatibility_warnings,
            counts=[
                LabelClassUsageCountResponse(
                    key=key,
                    label=USAGE_CATEGORY_META[key][0],
                    count=snapshot.counts[key],
                    mutable=USAGE_CATEGORY_META[key][1],
                    immutable=USAGE_CATEGORY_META[key][2],
                )
                for key in USAGE_CATEGORY_ORDER
            ],
        )

    def list_classes(self, project_id: str) -> list[LabelClass]:
        self.get_project(project_id)
        return self.classes.list_for_project(project_id)

    def create_class(self, project_id: str, payload: LabelClassCreate) -> LabelClass:
        self.get_project(project_id)
        if self.classes.name_exists(project_id, payload.name):
            raise ConflictError("Class name already exists in this project")
        if self.classes.index_exists(project_id, payload.class_index):
            raise ConflictError("Class index already exists in this project")
        display_order = (
            payload.display_order
            if payload.display_order is not None
            else self.classes.next_display_order(project_id)
        )
        label_class = LabelClass(
            project_id=project_id,
            class_index=payload.class_index,
            display_order=display_order,
            name=payload.name,
            scientific_name=payload.scientific_name,
            state_name=payload.state_name,
            description=payload.description,
            display_color=payload.display_color.upper(),
        )
        self.classes.add(label_class)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ConflictError("Class values conflict with existing data") from exc
        self.session.refresh(label_class)
        return label_class

    def update_class(self, class_id: str, payload: LabelClassUpdate) -> LabelClass:
        label_class = self._class(class_id)
        changes = payload.model_dump(exclude_unset=True)
        new_name = changes.get("name")
        if new_name is not None and self.classes.name_exists(
            label_class.project_id, new_name, exclude_class_id=class_id
        ):
            raise ConflictError("Class name already exists in this project")
        for key, value in changes.items():
            if key == "display_color" and value is not None:
                value = value.upper()
            setattr(label_class, key, value)
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ConflictError("Class update conflicts with existing data") from exc
        self.session.refresh(label_class)
        return label_class

    def usage_for_class(self, class_id: str) -> LabelClassUsageResponse:
        label_class = self._class(class_id)
        return self._usage_response(label_class, self._usage_snapshot(label_class))

    def archive_class(self, class_id: str) -> LabelClass:
        label_class = self._class(class_id)
        label_class.is_active = False
        if label_class.archived_at is None:
            label_class.archived_at = datetime.now(UTC)
        self.session.commit()
        self.session.refresh(label_class)
        return label_class

    def restore_class(self, class_id: str) -> LabelClass:
        label_class = self._class(class_id)
        label_class.is_active = True
        label_class.archived_at = None
        self.session.commit()
        self.session.refresh(label_class)
        return label_class

    def deactivate_class(self, class_id: str) -> LabelClass:
        return self.archive_class(class_id)

    def delete_class(self, class_id: str) -> None:
        # Recheck scientific references under SQLite's writer lock. Without
        # the claim a second editor can add observations between usage
        # inspection and deletion of a supposedly unused biological class.
        # Preserve its revision for other local Class Manager readers.
        self.session.execute(
            update(LabelClass)
            .where(LabelClass.id == class_id)
            .values(updated_at=LabelClass.updated_at)
        )
        label_class = self._class(class_id)
        usage = self._usage_snapshot(label_class)
        if not usage.can_delete:
            raise ConflictError(
                "This class still has references. Review its usage report before deleting it."
            )
        self.session.delete(label_class)
        self.session.commit()

    def merge_class(
        self, class_id: str, payload: LabelClassMergeRequest
    ) -> LabelClassMergeResponse:
        # In local SQLite the first write obtains a database writer lock.
        # Take it BEFORE reading the reviewed biological identities and usage:
        # a concurrent editor must not change QC/review evidence between the
        # approval check and the class merge commit. The no-op update leaves
        # the class revision untouched, and the lock is held until commit.
        self.session.execute(
            update(LabelClass)
            .where(LabelClass.id == class_id)
            .values(updated_at=LabelClass.updated_at)
        )
        source_class = self._class(class_id)
        target_class = self._class(payload.target_class_id)
        if source_class.id == target_class.id:
            raise ConflictError("Choose a different target class for merging")
        if source_class.project_id != target_class.project_id:
            raise ConflictError("Classes can only be merged within the same project")
        if not target_class.is_active:
            raise ConflictError("Restore the target class before merging into it")
        if payload.expected_source_identity is not None:
            expected_source = payload.expected_source_identity
            if (
                source_class.name,
                source_class.class_index,
                source_class.scientific_name,
                source_class.state_name,
            ) != (
                expected_source.name,
                expected_source.class_index,
                expected_source.scientific_name,
                expected_source.state_name,
            ):
                raise ConflictError(
                    "Source class identity changed since merge approval. "
                    "Refresh project classes and confirm the merge again."
                )
        if payload.expected_target_identity is not None:
            expected = payload.expected_target_identity
            if (
                target_class.name,
                target_class.class_index,
                target_class.scientific_name,
                target_class.state_name,
            ) != (
                expected.name,
                expected.class_index,
                expected.scientific_name,
                expected.state_name,
            ):
                raise ConflictError(
                    "Target class identity changed since merge approval. "
                    "Refresh project classes and confirm the merge again."
                )

        source_usage = self._usage_snapshot(source_class)
        if (
            payload.expected_usage_counts is not None
            and payload.expected_usage_counts != source_usage.counts
        ):
            raise ConflictError(
                "Class references changed since the usage review. "
                "Refresh usage and confirm the merge again."
            )
        if (
            payload.expected_usage_fingerprint is not None
            and payload.expected_usage_fingerprint != source_usage.reference_fingerprint
        ):
            raise ConflictError(
                "Class reference identities changed since the usage review. "
                "Refresh usage and confirm the merge again."
            )
        # The legacy merge implementation reassigns boxes, predictions, QC and
        # review queues, but not masks or image-level classification labels.
        # Refuse to archive the source and strand unhandled biological records.
        if any(source_usage.counts[key] > 0 for key in UNHANDLED_CLASS_REFERENCE_CATEGORIES):
            groups = ", ".join(
                USAGE_CATEGORY_META[key][0]
                for key in UNHANDLED_CLASS_REFERENCE_CATEGORIES
                if source_usage.counts[key]
            )
            raise ConflictError(
                f"{groups} prevent a safe class merge. Review these records before merging."
            )
        affected_counts: dict[str, int] = defaultdict(int)
        # A merge archives the source class; researcher-reviewed observations
        # must remain tied to their original biological interpretation.
        retained_review_kinds: set[str] = set()

        annotations = list(
            self.session.scalars(
                select(Annotation)
                .where(
                    Annotation.label_class_id == source_class.id,
                    Annotation.deleted_at.is_(None),
                )
                .order_by(Annotation.created_at, Annotation.id)
            )
        )
        for annotation in annotations:
            before = annotation_snapshot(annotation)
            annotation.label_class_id = target_class.id
            annotation.revision += 1
            self.session.add(
                AnnotationEvent(
                    annotation_id=annotation.id,
                    image_id=annotation.image_id,
                    event_type="class_merged",
                    before_json=before,
                    after_json=annotation_snapshot(annotation),
                    actor="local_user",
                )
            )
            affected_counts["annotations_active"] += 1
        if annotations:
            self.session.execute(
                update(ImageAsset)
                .where(ImageAsset.id.in_({item.image_id for item in annotations}))
                .values(annotation_revision=ImageAsset.annotation_revision + 1)
            )

        predictions = list(
            self.session.scalars(
                select(PredictionProposal).where(
                    PredictionProposal.project_id == source_class.project_id,
                    PredictionProposal.label_class_id == source_class.id,
                )
            )
        )
        for prediction in predictions:
            if prediction.review_status != "pending":
                retained_review_kinds.add("reviewed prediction proposals")
                continue
            prediction.label_class_id = target_class.id
            prediction.was_edited = True
            affected_counts["prediction_proposals"] += 1

        quality_control_issues = list(
            self.session.scalars(
                select(QualityControlIssue).where(
                    QualityControlIssue.project_id == source_class.project_id
                )
            )
        )
        for issue in quality_control_issues:
            if source_class.id not in issue.class_ids_json:
                continue
            if issue.status not in {"open", "acknowledged"}:
                retained_review_kinds.add("resolved quality-control issues")
                continue
            issue.class_ids_json = _replace_class_id_list(
                issue.class_ids_json, source_class.id, target_class.id
            )
            affected_counts["quality_control_issues"] += 1

        # A saved Workflow Builder QC queue is an immutable scientific evidence
        # snapshot, even while its human-review decision is still pending.
        # Relabeling such an item makes the persisted evidence checksum fail on
        # replay; preserve the original class while allowing standalone queues
        # to retain the legacy mutable-review behavior.
        workflow_owned_queue_ids = set(
            self.session.scalars(
                select(ReviewQueue.id).where(
                    ReviewQueue.project_id == source_class.project_id,
                    ReviewQueue.created_by.like("workflow:%"),
                )
            )
        )
        review_queue_items = list(
            self.session.scalars(
                select(ReviewQueueItem).where(ReviewQueueItem.project_id == source_class.project_id)
            )
        )
        for item in review_queue_items:
            if source_class.id not in item.label_class_ids_json:
                continue
            if item.review_queue_id in workflow_owned_queue_ids:
                retained_review_kinds.add("saved workflow review-queue evidence")
                continue
            if item.review_state not in {"pending", "in_progress"}:
                retained_review_kinds.add("completed review-queue items")
                continue
            item.label_class_ids_json = _replace_class_id_list(
                item.label_class_ids_json, source_class.id, target_class.id
            )
            affected_counts["review_queue_items"] += 1

        source_class.is_active = False
        source_class.archived_at = datetime.now(UTC)
        self.session.commit()
        self.session.refresh(source_class)
        self.session.refresh(target_class)

        immutable_reference_counts = [
            LabelClassMergeCountResponse(
                key=key,
                label=USAGE_CATEGORY_META[key][0],
                count=source_usage.counts[key],
            )
            for key in USAGE_CATEGORY_ORDER
            if source_usage.counts[key] > 0 and USAGE_CATEGORY_META[key][2]
        ]

        return LabelClassMergeResponse(
            source_class=LabelClassResponse.model_validate(source_class),
            target_class=LabelClassResponse.model_validate(target_class),
            affected_counts=[
                LabelClassMergeCountResponse(
                    key=key,
                    label=USAGE_CATEGORY_META[key][0],
                    count=count,
                )
                for key, count in affected_counts.items()
                if count > 0
            ],
            immutable_reference_counts=immutable_reference_counts,
            warnings=[
                *source_usage.compatibility_warnings,
                *(
                    [
                        "The archived source class retains historical scientific references: "
                        + ", ".join(sorted(retained_review_kinds))
                        + ". These records were not reclassified."
                    ]
                    if retained_review_kinds
                    else []
                ),
            ],
        )
