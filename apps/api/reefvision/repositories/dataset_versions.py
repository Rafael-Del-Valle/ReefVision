"""Dataset-version and export persistence helpers."""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session, load_only, selectinload

from reefvision.db.models import (
    ActiveLearningRound,
    DatasetVersion,
    DatasetVersionItem,
    ExportRecord,
    ImageAsset,
)


class DatasetVersionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add_version(self, version: DatasetVersion) -> None:
        self.session.add(version)

    def add_item(self, item: DatasetVersionItem) -> None:
        self.session.add(item)

    def get_version(self, version_id: str) -> DatasetVersion | None:
        statement = (
            select(DatasetVersion)
            .options(selectinload(DatasetVersion.items), selectinload(DatasetVersion.exports))
            .where(DatasetVersion.id == version_id)
        )
        return self.session.scalar(statement)

    def get_version_header(self, version_id: str) -> DatasetVersion | None:
        statement = (
            select(DatasetVersion)
            .options(
                load_only(
                    DatasetVersion.id,
                    DatasetVersion.project_id,
                    DatasetVersion.name,
                    DatasetVersion.status,
                    DatasetVersion.version_number,
                    DatasetVersion.manifest_sha256,
                    DatasetVersion.image_count,
                    DatasetVersion.annotation_count,
                    DatasetVersion.warnings_json,
                )
            )
            .where(DatasetVersion.id == version_id)
        )
        return self.session.scalar(statement)

    def list_versions(self, project_id: str) -> list[DatasetVersion]:
        statement = (
            select(DatasetVersion)
            .where(DatasetVersion.project_id == project_id)
            .order_by(DatasetVersion.version_number.desc(), DatasetVersion.created_at.desc())
        )
        return list(self.session.scalars(statement))

    def next_version_number(self, project_id: str) -> int:
        statement = select(func.max(DatasetVersion.version_number)).where(
            DatasetVersion.project_id == project_id
        )
        current = self.session.scalar(statement)
        return int(current or 0) + 1

    def items_for_version(self, version_id: str) -> list[DatasetVersionItem]:
        statement = (
            select(DatasetVersionItem)
            .where(DatasetVersionItem.dataset_version_id == version_id)
            .order_by(
                DatasetVersionItem.split,
                DatasetVersionItem.group_key,
                DatasetVersionItem.original_filename,
                DatasetVersionItem.image_id,
            )
        )
        return list(self.session.scalars(statement))

    def project_training_image_ids(self, project_id: str) -> set[str]:
        """Find previously assigned training images and reimported copies of their bytes."""
        training = (
            select(DatasetVersionItem.image_id, DatasetVersionItem.image_sha256)
            .join(DatasetVersion, DatasetVersion.id == DatasetVersionItem.dataset_version_id)
            .where(
                DatasetVersion.project_id == project_id,
                DatasetVersion.status.in_(("complete", "archived")),
                DatasetVersionItem.split == "train",
            )
            .cte()
        )
        ids = select(training.c.image_id).union(
            select(ImageAsset.id).where(
                ImageAsset.project_id == project_id,
                ImageAsset.sha256.in_(select(training.c.image_sha256)),
            )
        )
        return set(self.session.scalars(ids))

    def project_holdout_image_ids(self, project_id: str) -> set[str]:
        """Resolve frozen validation and test identities through project checksums and groups."""
        versions = select(DatasetVersion.id).where(
            DatasetVersion.project_id == project_id,
            DatasetVersion.status.in_(("complete", "archived")),
        )
        holdouts = set(
            self.session.scalars(
                select(DatasetVersionItem.image_id).where(
                    DatasetVersionItem.dataset_version_id.in_(versions),
                    DatasetVersionItem.split.in_(("validation", "test")),
                )
            )
        )
        if not holdouts:
            return holdouts
        identities = (
            select(ImageAsset.id, ImageAsset.sha256, ImageAsset.group_key)
            .where(ImageAsset.project_id == project_id)
            .union(
                select(
                    DatasetVersionItem.image_id,
                    DatasetVersionItem.image_sha256,
                    DatasetVersionItem.group_key,
                ).where(DatasetVersionItem.dataset_version_id.in_(versions))
            )
        )
        keys_by_image: dict[str, set[tuple[str, str]]] = defaultdict(set)
        members: dict[tuple[str, str], set[str]] = defaultdict(set)
        for image_id, checksum, group in self.session.execute(identities):
            keys = {("sha256", checksum)}
            if group is not None:
                keys.add(("group", group))
            keys_by_image[image_id].update(keys)
            for key in keys:
                members[key].add(image_id)
        # A renamed group or restored copy can link two historical identities.
        # Each distinct checksum/group is expanded at most once.
        pending = list(holdouts)
        while pending:
            for key in keys_by_image[pending.pop()]:
                related = members.pop(key, set()) - holdouts
                holdouts.update(related)
                pending.extend(related)
        return holdouts

    def feedback_training_blocker(
        self, version: DatasetVersion, items: list[DatasetVersionItem] | None = None
    ) -> str | None:
        """Audit a recorded feedback roster or its successor without modifying frozen records."""
        parents = select(DatasetVersion.id, DatasetVersion.parent_version_id).where(
            DatasetVersion.project_id == version.project_id
        )
        lineage = parents.where(DatasetVersion.id == version.id).cte(recursive=True)
        lineage = lineage.union(
            parents.join(lineage, DatasetVersion.id == lineage.c.parent_version_id)
        )
        feedback_id = ActiveLearningRound.feedback_summary_json[
            "feedback_dataset_version_id"
        ].as_string()
        rounds = self.session.execute(
            select(
                feedback_id, ActiveLearningRound.feedback_summary_json["completed_image_ids"]
            ).where(
                ActiveLearningRound.project_id == version.project_id,
                ActiveLearningRound.status == "complete",
                feedback_id.in_(select(lineage.c.id)),
            )
        ).all()
        if not rounds:
            return None
        roster = items if items is not None else self.items_for_version(version.id)
        training_ids = {item.image_id for item in roster if item.split == "train"}
        for generated_id, completed_ids in rounds:
            if generated_id == version.id and (
                not isinstance(completed_ids, list)
                or not all(isinstance(image_id, str) for image_id in completed_ids)
                or training_ids != set(completed_ids)
                or len(training_ids) != len(roster)
            ):
                return (
                    "The frozen feedback snapshot does not contain exactly the round's completed "
                    "images assigned to training. Rebuild from the original study split."
                )
        if training_ids & self.project_holdout_image_ids(version.project_id):
            return (
                "This feedback dataset or its successor assigns a historical validation or test "
                "image, matching source file or related group to training. Restore the original "
                "held-out splits in a new version before fitting."
            )
        return None


class ExportRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add_export(self, export: ExportRecord) -> None:
        self.session.add(export)

    def get_export(self, export_id: str) -> ExportRecord | None:
        statement = (
            select(ExportRecord)
            .options(selectinload(ExportRecord.dataset_version))
            .where(ExportRecord.id == export_id)
        )
        return self.session.scalar(statement)

    def list_exports(
        self, project_id: str, *, dataset_version_id: str | None = None
    ) -> list[ExportRecord]:
        filters = [ExportRecord.project_id == project_id]
        if dataset_version_id is not None:
            filters.append(ExportRecord.dataset_version_id == dataset_version_id)
        statement = (
            select(ExportRecord)
            .where(*filters)
            .order_by(ExportRecord.created_at.desc(), ExportRecord.id.desc())
        )
        return list(self.session.scalars(statement))
