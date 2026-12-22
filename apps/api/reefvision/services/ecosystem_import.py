"""Admit a checked field capture or reviewed synthetic training package atomically."""

import hashlib
import math
import shutil
import tempfile
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from reefvision.config import Settings
from reefvision.db.models import (
    Annotation,
    AnnotationEvent,
    ImageAsset,
    Job,
    LabelClass,
    MaskAnnotation,
    ModelRegistration,
    PredictionProposal,
    Project,
)
from reefvision.db.models.project import utc_now
from reefvision.domain.errors import ConflictError, NotFoundError, ValidationError
from reefvision.schemas.annotations import MaskAnnotationDraft, PolygonPoint
from reefvision.services.annotations import AnnotationService
from reefvision.services.ecosystem_lineage import (
    SOURCE_IDENTITIES,
    ProjectLineage,
    check_supplement,
)
from reefvision.services.ecosystem_masks import empty_observation, publish_raster
from reefvision.services.reefpose_deployment import validate_pose_observations
from reefvision.storage.ecosystem import (
    HEX,
    JsonObject,
    file_hash,
    json_bytes,
    load_json,
    require,
    verify_archive,
)
from reefvision.storage.images import InspectedImage, inspect_staged_image, original_bytes_match
from reefvision.storage.projects import resolve_managed_project_path

Bounds = dict[str, float]
Polygon = list[list[float]]
Admitted = dict[
    int,
    tuple[
        JsonObject,
        JsonObject,
        Path,
        InspectedImage,
        list[tuple[JsonObject, Bounds, Polygon | None]],
    ],
]


def indexed(rows: object, field: str, title: str) -> dict[int, JsonObject]:
    if not isinstance(rows, list):
        raise ValidationError(f"Expected a list of {title}")
    result = {}
    for row in rows:
        require(
            isinstance(row, dict)
            and type(row.get(field)) is int
            and row[field] >= 0
            and row[field] not in result,
            f"Invalid or duplicate {title} identifier",
        )
        result[row[field]] = row
    return result


def coordinates(raw: JsonObject, width: int, height: int) -> Bounds:
    box = raw.get("bbox")
    require(
        isinstance(box, list)
        and len(box) == 4
        and all(type(v) in (float, int) and math.isfinite(v) for v in box),
        "Expected finite COCO xywh",
    )
    assert isinstance(box, list)
    x, y, w, h = box
    require(
        w > 0 and h > 0 and x >= 0 and y >= 0 and x + w <= width + 1e-4 and y + h <= height + 1e-4,
        "Bounding box exceeds its source frame",
    )
    return {"x_min": x, "y_min": y, "x_max": min(width, x + w), "y_max": min(height, y + h)}


def polygon(raw: JsonObject, width: int, height: int) -> Polygon | None:
    parts = raw.get("segmentation")
    if parts is None or parts == []:
        return None
    require(
        isinstance(parts, list)
        and len(parts) == 1
        and isinstance(parts[0], list)
        and len(parts[0]) >= 6
        and len(parts[0]) % 2 == 0,
        "Native review supports a single COCO polygon per annotation",
    )
    vertices = list(zip(parts[0][::2], parts[0][1::2], strict=True))
    require(
        all(
            type(x) in (float, int)
            and type(y) in (float, int)
            and 0 <= x <= width
            and 0 <= y <= height
            for x, y in vertices
        ),
        "Polygon lies outside the source image",
    )
    return [list(v) for v in vertices]


def read_payload(
    files: dict[str, Path],
    manifest: JsonObject,
    lineage: ProjectLineage,
    allow_experimental: bool = False,
) -> tuple[dict[int, JsonObject], JsonObject, Admitted]:
    require(
        "annotations.json" in files and "provenance.json" in files, "Missing COCO or provenance"
    )
    with files["annotations.json"].open("rb") as stream:
        coco = load_json(stream)
    with files["provenance.json"].open("rb") as stream:
        provenance = load_json(stream)
    categories = indexed(coco.get("categories"), "id", "categories")
    images = indexed(coco.get("images"), "id", "images")
    annotations = indexed(coco.get("annotations"), "id", "annotations")
    records = indexed(provenance.get("images"), "image_id", "image provenance")
    require(
        images and images.keys() == records.keys(), "Every image needs exactly one origin record"
    )
    require(
        categories
        and all(
            isinstance(c.get("name"), str) and 0 < len(c["name"].strip()) <= 200
            for c in categories.values()
        )
        and len({c["name"] for c in categories.values()}) == len(categories),
        "Class labels must be unique and nonempty",
    )
    field = manifest["kind"] == "observations"
    if not field:
        require(
            sorted(categories) == list(range(len(categories))),
            "Dataset categories must be contiguous and start at zero",
        )
    admitted: Admitted = {}
    digests = set()
    for image_id, raw in images.items():
        filename = raw.get("file_name")
        if not isinstance(filename, str):
            raise ValidationError("Missing COCO file name")
        path = filename if filename.startswith("images/") else "images/" + filename
        require(path in files, "COCO image is absent from package")
        origin = records[image_id]
        for field_name in SOURCE_IDENTITIES:
            value = origin.get(field_name)
            require(
                value is None or (isinstance(value, str) and len(value) <= 300),
                "Invalid source group or specimen identifier",
            )
        digest = origin.get("source_sha256")
        if not isinstance(digest, str):
            raise ValidationError("Missing COCO image SHA-256")
        require(
            isinstance(digest, str) and HEX.fullmatch(digest) and file_hash(files[path]) == digest,
            "COCO file does not match source SHA-256",
        )
        if not field:
            require(digest not in digests, "Repeated training image digest")
            qualification = check_supplement(origin, manifest["metadata"], allow_experimental)
            origin["qualification"] = qualification
            require(lineage.eligible(origin), "Unverified or protected biological/source ancestry")
        digests.add(digest)
        try:
            info = inspect_staged_image(files[path], digest, files[path].stat().st_size)
        except ValueError as exc:
            raise ValidationError("COCO source image failed decoding") from exc
        require(
            type(raw.get("width")) is int
            and type(raw.get("height")) is int
            and (raw.get("width"), raw.get("height")) == (info.width_px, info.height_px),
            "Source pixel dimensions disagree with COCO",
        )
        admitted[image_id] = (raw, origin, files[path], info, [])
    for raw in annotations.values():
        require(
            type(raw.get("image_id")) is int
            and raw["image_id"] in admitted
            and type(raw.get("category_id")) is int
            and raw["category_id"] in categories,
            "Annotation references an unknown image or category",
        )
        _, origin, _, info, entries = admitted[raw["image_id"]]
        bounds = coordinates(raw, info.width_px, info.height_px)
        shape = (
            None
            if isinstance(raw.get("segmentation"), dict)
            else polygon(raw, info.width_px, info.height_px)
        )
        if field:
            mapping = origin.get("class_mapping")
            if mapping is not None:
                require(
                    isinstance(mapping, dict)
                    and mapping.get(str(raw.get("model_class_id", raw["category_id"])))
                    == categories[raw["category_id"]]["name"],
                    "Field model class and annotation disagree",
                )
            class_id = raw.get("model_class_id", raw["category_id"])
            require(
                type(class_id) is int and class_id >= 0,
                "Invalid predicted class index",
            )
            require(
                type(raw.get("score")) in (float, int) and 0 <= raw["score"] <= 1,
                "Field detections require bounded confidence",
            )
            require(
                isinstance(origin.get("model_sha256"), str)
                and HEX.fullmatch(origin["model_sha256"]),
                "Field detections require source model SHA-256",
            )
        entries.append((raw, bounds, shape))
    return categories, {k: v for k, v in provenance.items() if k != "images"}, admitted


def import_exchange(
    db: Session,
    settings: Settings,
    project_id: str,
    stream: BinaryIO,
    *,
    allow_experimental: bool = False,
) -> JsonObject:
    project = db.get(Project, project_id)
    if project is None:
        raise NotFoundError("Project not found")
    base = resolve_managed_project_path(settings, project.storage_root)
    with tempfile.TemporaryDirectory(dir=base) as temporary:
        manifest, files = verify_archive(stream, Path(temporary))
        require(
            manifest["kind"] in ("observations", "dataset"),
            "Choose an observation or reviewed dataset ZIP",
        )
        field = manifest["kind"] == "observations"
        mode = "field" if field else manifest["metadata"].get("qualification", "legacy")
        require(
            mode != "experimental" or allow_experimental,
            "Use the experimental import and confirm pending biological review.",
        )
        canonical_hash = hashlib.sha256(json_bytes(manifest)).hexdigest()
        key = hashlib.sha256(
            json_bytes([project_id, manifest["kind"], manifest["id"], manifest["version"]])
        ).hexdigest()
        previous = db.scalar(select(Job).where(Job.deduplication_key == key))
        if previous:
            if previous.request_json["manifest_sha256"] != canonical_hash:
                raise ConflictError(
                    "This package identity and version already refer to different content"
                )
            assert previous.result_json is not None
            return previous.result_json
        categories, provenance, images = read_payload(
            files, manifest, ProjectLineage(db, project_id), allow_experimental
        )
        if field:
            validate_pose_observations(provenance, images, categories)
        job = Job(
            id=str(uuid4()),
            project_id=project_id,
            job_type="import",
            status="succeeded",
            completed_at=utc_now(),
            deduplication_key=key,
            progress_total=len(images),
            progress_current=len(images),
            request_json={
                "kind": manifest["kind"],
                "package_id": manifest["id"],
                "version": manifest["version"],
                "manifest_sha256": canonical_hash,
            },
        )
        owned = []
        try:
            db.add(job)
            db.flush()
            archive_rel = f"{project.storage_root}/ecosystem/{job.id}.zip"
            archive_path = resolve_managed_project_path(settings, archive_rel)
            archive_path.parent.mkdir(parents=True, exist_ok=True)
            stream.seek(0)
            with archive_path.open("xb") as archive:
                owned.append(archive_path)
                shutil.copyfileobj(stream, archive, 1 << 20)
            labels = {
                c.name: c
                for c in db.scalars(select(LabelClass).where(LabelClass.project_id == project_id))
            }
            if not field:
                named = {c.class_index: c.name for c in labels.values()}
                for cat in categories.values():
                    require(
                        (cat["name"] not in labels or labels[cat["name"]].class_index == cat["id"])
                        and named.get(cat["id"], cat["name"]) == cat["name"],
                        "Import into the original project with the same class order.",
                    )
            next_index = max((c.class_index for c in labels.values()), default=-1) + 1
            for cat in sorted(categories.values(), key=lambda c: c["id"]):
                if cat["name"] not in labels:
                    label = LabelClass(
                        id=str(uuid4()),
                        project_id=project_id,
                        name=cat["name"],
                        class_index=next_index,
                        display_order=next_index,
                        display_color="#34818A",
                    )
                    labels[label.name] = label
                    db.add(label)
                    next_index += 1
            ids, counts = [], {"proposals": 0, "annotations": 0, "masks": 0, "empty_masks": 0}
            models = {}
            for raw, origin, payload, info, entries in images.values():
                image = db.scalar(
                    select(ImageAsset).where(
                        ImageAsset.project_id == project_id, ImageAsset.sha256 == info.sha256
                    )
                )
                if image is not None:
                    require(
                        field, "A training image with this digest already exists in the project"
                    )
                    require(
                        original_bytes_match(
                            resolve_managed_project_path(settings, image.managed_path),
                            image.file_size_bytes,
                            image.sha256,
                        ),
                        "An existing managed original changed",
                    )
                else:
                    image_id = str(uuid4())
                    rel = f"{project.storage_root}/images/originals/{image_id}{info.extension}"
                    dest = resolve_managed_project_path(settings, rel)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with payload.open("rb") as src, dest.open("xb") as output:
                        owned.append(dest)
                        shutil.copyfileobj(src, output, 1 << 20)
                    image = ImageAsset(
                        id=image_id,
                        project_id=project_id,
                        original_filename=Path(raw["file_name"]).name,
                        managed_path=rel,
                        sha256=info.sha256,
                        width_px=info.width_px,
                        height_px=info.height_px,
                        file_size_bytes=info.file_size_bytes,
                        media_type=info.media_type,
                        group_key=origin.get("source_group"),
                        annotation_status="unannotated"
                        if field
                        else ("annotated" if mode == "experimental" else "reviewed"),
                        annotation_revision=0 if field else 1,
                        capture_timestamp=info.capture_timestamp,
                        import_source=f"ecosystem:{job.id}",
                        metadata_json={
                            **info.metadata,
                            "ecosystem": origin,
                            "exchange_id": job.id,
                            "capture_provenance": provenance,
                        },
                    )
                    db.add(image)
                    db.add(
                        Job(
                            project_id=project_id,
                            job_type="thumbnail",
                            status="queued",
                            progress_total=1,
                            request_json={
                                "image_id": image_id,
                                "source_path": rel,
                                "thumbnail_path": "/".join(
                                    (
                                        project.storage_root,
                                        "images",
                                        "thumbnails",
                                        image_id + ".jpg",
                                    )
                                ),
                            },
                        )
                    )
                    db.flush()
                ids.append(image.id)
                for annotation, bounds, shape in entries:
                    cat = categories[annotation["category_id"]]
                    label = labels[cat["name"]]
                    evidence = {
                        **provenance,
                        "exchange_id": job.id,
                        "image": origin,
                        "source_annotation": annotation,
                        "source_category": cat,
                    }
                    shape_bounds = None
                    mask_id = str(uuid4())
                    mask_path = None
                    mask_hash = None
                    segmentation = annotation.get("segmentation")
                    if (
                        field
                        and isinstance(segmentation, dict)
                        and empty_observation(segmentation, image.width_px, image.height_px)
                    ):
                        evidence["mask_status"] = "empty"
                        counts["empty_masks"] += 1
                    elif isinstance(segmentation, dict):
                        mask_path, stored, area, x, y, xx, yy = publish_raster(
                            settings, project.storage_root, image, mask_id, segmentation
                        )
                        owned.append(stored)
                        mask_hash = file_hash(stored)
                        shape_bounds = {
                            "x_min": x,
                            "y_min": y,
                            "x_max": xx,
                            "y_max": yy,
                            "area_pixels": area,
                        }
                    if shape:
                        draft = MaskAnnotationDraft(
                            id=str(uuid4()),
                            label_class_id=label.id,
                            points=[PolygonPoint(x=x, y=y) for x, y in shape],
                        )
                        shape, x, y, xx, yy, area = AnnotationService._validated_polygon(
                            draft, image
                        )
                        shape_bounds = {
                            "x_min": x,
                            "y_min": y,
                            "x_max": xx,
                            "y_max": yy,
                            "area_pixels": area,
                        }
                    if field:
                        sha = origin["model_sha256"]
                        if sha not in models:
                            model = db.scalar(
                                select(ModelRegistration).where(
                                    ModelRegistration.project_id == project_id,
                                    ModelRegistration.sha256 == sha,
                                )
                            )
                            if not model:
                                model = ModelRegistration(
                                    id=str(uuid4()),
                                    project_id=project_id,
                                    purpose="external",
                                    display_name=f"Field evidence {sha}",
                                    source_filename="external-model-reference.json",
                                    managed_path=f"{project.storage_root}/ecosystem/external/{sha}",
                                    sha256=sha,
                                    file_size_bytes=0,
                                    framework="external",
                                    task="evidence",
                                    provider_name="field_evidence",
                                    provider_version="1",
                                    metadata_json={
                                        "external_evidence": True,
                                        "package": job.id,
                                        "external_model_id": origin.get("model_id"),
                                    },
                                )
                                db.add(model)
                                db.flush()
                            models[sha] = model
                        db.add(
                            PredictionProposal(
                                project_id=project_id,
                                image_id=image.id,
                                model_id=models[sha].id,
                                inference_job_id=job.id,
                                model_checksum=sha,
                                label_class_id=label.id,
                                predicted_label=label.name,
                                predicted_index=annotation.get("model_class_id", cat["id"]),
                                confidence=annotation["score"],
                                review_status="pending",
                                geometry_kind=(
                                    "raster_mask"
                                    if mask_path
                                    else "polygon_mask"
                                    if shape
                                    else "bounding_box"
                                ),
                                mask_path=mask_path,
                                mask_content_sha256=mask_hash,
                                polygon_json=shape,
                                provenance_json=evidence,
                                **bounds,
                            )
                        )
                        counts["proposals"] += 1
                    else:
                        item = Annotation(
                            id=str(uuid4()),
                            image_id=image.id,
                            label_class_id=label.id,
                            source_type="imported",
                            provenance_json=evidence,
                            **bounds,
                        )
                        db.add(item)
                        db.flush()
                        db.add(
                            AnnotationEvent(
                                annotation_id=item.id,
                                image_id=image.id,
                                event_type="created",
                                after_json={**bounds, "label_class_id": label.id},
                                actor="ecosystem_import",
                            )
                        )
                        counts["annotations"] += 1
                        if shape or mask_path:
                            assert shape_bounds is not None
                            db.add(
                                MaskAnnotation(
                                    id=mask_id,
                                    image_id=image.id,
                                    label_class_id=label.id,
                                    geometry_kind="raster_mask" if mask_path else "polygon",
                                    mask_path=mask_path,
                                    polygon_json=shape,
                                    status="verified",
                                    source_type="imported",
                                    provenance_json=evidence,
                                    **shape_bounds,
                                )
                            )
                            counts["masks"] += 1
            result = {
                "job_id": job.id,
                "kind": manifest["kind"],
                "package_id": manifest["id"],
                "version": manifest["version"],
                "manifest_sha256": canonical_hash,
                "image_ids": ids,
                "archive_path": archive_rel,
                "qualification": mode,
                **counts,
            }
            job.result_json = result
            db.commit()
            return result
        except Exception as exc:
            db.rollback()
            for path in owned:
                path.unlink(missing_ok=True)
            if isinstance(exc, IntegrityError):
                previous = db.scalar(select(Job).where(Job.deduplication_key == key))
                if previous and previous.request_json["manifest_sha256"] == canonical_hash:
                    assert previous.result_json is not None
                    return previous.result_json
                raise ConflictError(
                    "Project contents changed during import. Retry the package."
                ) from exc
            raise
