"""Image persistence and stable pagination."""

from __future__ import annotations

from typing import cast

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, load_only

from reefvision.db.models import Annotation, ImageAsset, MaskAnnotation


class ImageRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, image: ImageAsset) -> None:
        self.session.add(image)

    def get_basic(self, image_id: str) -> ImageAsset | None:
        statement = select(ImageAsset).where(ImageAsset.id == image_id)
        return self.session.scalar(statement)

    def get(self, image_id: str) -> ImageAsset | None:
        box_count_subquery = (
            select(func.count(Annotation.id))
            .where(Annotation.image_id == ImageAsset.id, Annotation.deleted_at.is_(None))
            .correlate(ImageAsset)
            .scalar_subquery()
        )
        mask_count_subquery = (
            select(func.count(MaskAnnotation.id))
            .where(
                MaskAnnotation.image_id == ImageAsset.id,
                MaskAnnotation.deleted_at.is_(None),
            )
            .correlate(ImageAsset)
            .scalar_subquery()
        )
        count_expression = box_count_subquery + mask_count_subquery
        statement = select(ImageAsset, count_expression.label("annotation_count")).where(
            ImageAsset.id == image_id
        )
        row = self.session.execute(statement).one_or_none()
        if row is None:
            return None
        image = cast(ImageAsset, row[0])
        image.__dict__["annotation_count"] = int(row[1] or 0)
        return image

    def find_duplicate(self, project_id: str, sha256: str) -> ImageAsset | None:
        statement = select(ImageAsset).where(
            ImageAsset.project_id == project_id, ImageAsset.sha256 == sha256
        )
        return self.session.scalar(statement)

    def ordered_ids_for_project(self, project_id: str) -> list[str]:
        statement = (
            select(ImageAsset.id)
            .where(ImageAsset.project_id == project_id)
            .order_by(
                ImageAsset.created_at.desc(),
                func.lower(ImageAsset.original_filename).desc(),
                ImageAsset.id.asc(),
            )
        )
        return list(self.session.scalars(statement))

    def neighbor_ids_for_image(self, image: ImageAsset) -> tuple[str | None, str | None]:
        current_name = image.original_filename.lower()
        image_name = func.lower(ImageAsset.original_filename)
        previous_statement = (
            select(ImageAsset.id)
            .where(
                ImageAsset.project_id == image.project_id,
                or_(
                    ImageAsset.created_at > image.created_at,
                    and_(
                        ImageAsset.created_at == image.created_at,
                        image_name > current_name,
                    ),
                    and_(
                        ImageAsset.created_at == image.created_at,
                        image_name == current_name,
                        ImageAsset.id < image.id,
                    ),
                ),
            )
            .order_by(
                ImageAsset.created_at.asc(),
                image_name.asc(),
                ImageAsset.id.desc(),
            )
            .limit(1)
        )
        next_statement = (
            select(ImageAsset.id)
            .where(
                ImageAsset.project_id == image.project_id,
                or_(
                    ImageAsset.created_at < image.created_at,
                    and_(
                        ImageAsset.created_at == image.created_at,
                        image_name < current_name,
                    ),
                    and_(
                        ImageAsset.created_at == image.created_at,
                        image_name == current_name,
                        ImageAsset.id > image.id,
                    ),
                ),
            )
            .order_by(
                ImageAsset.created_at.desc(),
                image_name.desc(),
                ImageAsset.id.asc(),
            )
            .limit(1)
        )
        previous_image_id = self.session.scalar(previous_statement)
        next_image_id = self.session.scalar(next_statement)
        return previous_image_id, next_image_id

    def list_by_ids(self, image_ids: list[str]) -> list[ImageAsset]:
        if not image_ids:
            return []
        statement = select(ImageAsset).where(ImageAsset.id.in_(image_ids))
        items = list(self.session.scalars(statement))
        by_id = {image.id: image for image in items}
        return [by_id[image_id] for image_id in image_ids if image_id in by_id]

    def list_page(
        self,
        project_id: str,
        *,
        page: int,
        page_size: int,
        filename: str | None = None,
        annotation_status: str | None = None,
        group_key: str | None = None,
        sort_by: str = "newest",
    ) -> tuple[list[ImageAsset], int]:
        filters = [ImageAsset.project_id == project_id]
        if filename:
            filters.append(ImageAsset.original_filename.ilike(f"%{filename}%"))
        if annotation_status:
            filters.append(ImageAsset.annotation_status == annotation_status)
        if group_key:
            filters.append(ImageAsset.group_key.ilike(f"%{group_key}%"))

        # Most filename lookups fit on one page. A lookahead avoids scanning the
        # same substring matches twice while preserving totals for broad searches.
        lookahead = bool(filename) and page == 1
        box_count_subquery = (
            select(func.count(Annotation.id))
            .where(Annotation.image_id == ImageAsset.id, Annotation.deleted_at.is_(None))
            .correlate(ImageAsset)
            .scalar_subquery()
        )
        mask_count_subquery = (
            select(func.count(MaskAnnotation.id))
            .where(
                MaskAnnotation.image_id == ImageAsset.id,
                MaskAnnotation.deleted_at.is_(None),
            )
            .correlate(ImageAsset)
            .scalar_subquery()
        )
        annotation_count_expression = box_count_subquery + mask_count_subquery

        if sort_by == "oldest":
            ordering = (
                ImageAsset.created_at.asc(),
                func.lower(ImageAsset.original_filename).asc(),
                ImageAsset.id.asc(),
            )
        elif sort_by == "filename":
            ordering = (
                func.lower(ImageAsset.original_filename).asc(),
                ImageAsset.created_at.asc(),
                ImageAsset.id.asc(),
            )
        elif sort_by == "annotations":
            ordering = (
                annotation_count_expression.desc(),
                func.lower(ImageAsset.original_filename).asc(),
                ImageAsset.id.asc(),
            )
        else:
            ordering = (
                ImageAsset.created_at.desc(),
                func.lower(ImageAsset.original_filename).desc(),
                ImageAsset.id.asc(),
            )

        statement = (
            select(
                ImageAsset,
                ImageAsset.metadata_json["mpo"]["auxiliary_frame_count"].as_integer(),
                annotation_count_expression.label("annotation_count"),
            )
            .options(
                load_only(
                    ImageAsset.id,
                    ImageAsset.project_id,
                    ImageAsset.original_filename,
                    ImageAsset.thumbnail_path,
                    ImageAsset.width_px,
                    ImageAsset.height_px,
                    ImageAsset.group_key,
                    ImageAsset.annotation_status,
                    ImageAsset.annotation_revision,
                    ImageAsset.created_at,
                    ImageAsset.updated_at,
                )
            )
            .where(*filters)
            .order_by(*ordering)
            .offset((page - 1) * page_size)
            .limit(page_size + int(lookahead))
        )
        page_items: list[ImageAsset] = []
        for row in self.session.execute(statement):
            asset, auxiliary_count = cast(ImageAsset, row[0]), row[1]
            asset.__dict__["mpo_auxiliary_frame_count"] = auxiliary_count
            asset.__dict__["annotation_count"] = int(row[2] or 0)
            page_items.append(asset)
        if lookahead and len(page_items) <= page_size:
            total = len(page_items)
        else:
            total = int(self.session.scalar(select(func.count(ImageAsset.id)).where(*filters)) or 0)
            page_items = page_items[:page_size]
        return page_items, total
