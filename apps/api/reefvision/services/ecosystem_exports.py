"""Source-verified frozen development data, labels and model errors for Synthesis."""

import hashlib
from collections import Counter
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from reefvision import __version__
from reefvision.config import Settings
from reefvision.db.models import DatasetVersion, DatasetVersionItem, ImageAsset, ModelRegistration
from reefvision.domain.errors import NotFoundError
from reefvision.services.ecosystem_lineage import SOURCE_IDENTITIES, ProjectLineage, image_lineage
from reefvision.services.ecosystem_masks import encode_polygon, encode_raster
from reefvision.services.frozen_dataset_integrity_16 import validate_frozen_dataset_manifest
from reefvision.storage.checkpoint_approvals import verified_registered_checkpoint
from reefvision.storage.ecosystem import JsonObject, json_bytes, require, write_archive
from reefvision.storage.images import original_bytes_match
from reefvision.storage.projects import resolve_managed_project_path


def detector(
    db: Session, settings: Settings, project_id: str, model_id: str, *, allow_masks: bool = False
) -> tuple[ModelRegistration, Path]:
    model = db.get(ModelRegistration, model_id)
    if not model or model.project_id != project_id:
        raise NotFoundError("Registered detector not found in this project")
    require(
        model.provider_name.startswith("ultralytics")
        and (
            (model.purpose == "detector" and model.task in ("detect", "detection"))
            or (allow_masks and model.purpose == "segmenter" and model.task == "segment")
        ),
        "Choose a trusted, registered Ultralytics detector or compatible instance segmenter.",
    )
    return model, verified_registered_checkpoint(settings, model)


def development(
    db: Session, settings: Settings, project_id: str, version_id: str
) -> tuple[DatasetVersion, list[tuple[DatasetVersionItem, JsonObject, Path]]]:
    version = db.get(DatasetVersion, version_id)
    if not version or version.project_id != project_id:
        raise NotFoundError("Frozen dataset not found in this project")
    items = list(
        db.scalars(
            select(DatasetVersionItem)
            .where(DatasetVersionItem.dataset_version_id == version_id)
            .order_by(DatasetVersionItem.image_sha256)
        )
    )
    validate_frozen_dataset_manifest(version, items)
    lineage = ProjectLineage(db, project_id)
    members = []
    for item in items:
        if item.split != "train" or item.image_annotation_status != "reviewed":
            continue
        image = db.get(ImageAsset, item.image_id)
        require(
            image and image.project_id == project_id and image.sha256 == item.image_sha256,
            "Frozen image identity is unavailable",
        )
        assert image is not None
        origin = image_lineage(image)
        origin["source_group"] = item.group_key or origin.get("source_group")
        if origin.get("qualification") == "experimental" or not lineage.eligible(origin):
            continue
        path = resolve_managed_project_path(settings, image.managed_path)
        require(
            path.is_file() and original_bytes_match(path, image.file_size_bytes, item.image_sha256),
            "Frozen image bytes changed",
        )
        members.append((item, origin, path))
    require(members, "Choose a frozen dataset containing reviewed, eligible training images")
    return version, members


def xywh(box: JsonObject) -> list[float]:
    return [box["x_min"], box["y_min"], box["x_max"] - box["x_min"], box["y_max"] - box["y_min"]]


def export_dataset(
    db: Session, settings: Settings, project_id: str, version_id: str, target: Path
) -> None:
    version, members = development(db, settings, project_id, version_id)
    classes = sorted(version.class_map_json, key=lambda c: c["class_index"])
    categories = [{"id": i, "name": c["name"]} for i, c in enumerate(classes)]
    require(
        all(i == c["class_index"] for i, c in enumerate(classes)),
        "Please use a contiguous zero-based class map to avoid changing class identity.",
    )
    indices = {c["id"]: i for i, c in enumerate(classes)}
    images: list[JsonObject] = []
    annotations: list[JsonObject] = []
    origins: list[JsonObject] = []
    files: dict[str, bytes | Path] = {}
    for i, (item, origin, path) in enumerate(members, 1):
        filename = f"images/{item.image_sha256}{path.suffix.lower()}"
        files[filename] = path
        images.append(
            {"id": i, "file_name": filename, "width": item.width_px, "height": item.height_px}
        )
        origins.append(
            {
                **{
                    k: origin[k]
                    for k in (
                        "ancestors",
                        "ancestor_records",
                        "synthetic",
                        "source_photo",
                        "recipe",
                        "reviewer",
                        "canonical_annotations",
                    )
                    if k in origin
                },
                "synthetic": origin.get("synthetic", False),
                "ancestors": origin.get("ancestors", []),
                "ancestor_records": origin.get("ancestor_records", []),
                "image_id": i,
                "file_name": filename,
                "source_sha256": item.image_sha256,
                **{key: origin.get(key) for key in SOURCE_IDENTITIES},
                "split": "train",
                "review_status": "approved",
                "snapshot_sha256": item.snapshot_sha256,
                "review_basis": "technical",
                "source_project_image_id": item.image_id,
                "original_filename": item.original_filename,
            }
        )
        by_source: dict[tuple[str, int], JsonObject] = {}
        for obj in [*item.annotation_snapshot_json, *item.mask_annotation_snapshot_json]:
            box = xywh(obj)
            evidence = obj.get("provenance_json") or {}
            original = evidence.get("source_annotation", {})
            original_category = evidence.get("source_category", {})
            category_index = indices[obj["label_class_id"]]
            for key in ("keypoints", "skeleton"):
                if key in original_category:
                    categories[category_index][key] = original_category[key]
            row: JsonObject = {
                **{
                    k: v
                    for k, v in original.items()
                    if k in ("keypoints", "num_keypoints", "track_id", "parent_id")
                },
                "id": len(annotations) + 1,
                "image_id": i,
                "category_id": indices[obj["label_class_id"]],
                "bbox": box,
                "area": box[2] * box[3],
                "iscrowd": 0,
                "source_annotation_id": obj["id"],
            }
            link = (evidence.get("exchange_id", ""), original.get("id", -1))
            if obj.get("geometry_kind"):
                row = by_source.get(link, row)
                if obj["geometry_kind"] == "raster_mask":
                    encoded = encode_raster(
                        resolve_managed_project_path(settings, obj["mask_path"]),
                        obj["mask_content_sha256"],
                        item.width_px,
                        item.height_px,
                    )
                    segmentation = encoded
                else:
                    row["source_polygon"] = obj["polygon_json"]
                    segmentation = encode_polygon(
                        obj["polygon_json"], item.width_px, item.height_px
                    )
                row.update(
                    {
                        "segmentation": segmentation,
                        "area": sum(segmentation["counts"][1::2]),
                        "source_instance_id": obj["id"],
                    }
                )
                if link in by_source:
                    continue
            if link[0] and link[1] != -1:
                by_source[link] = row
            annotations.append(row)
        for (source, _), row in by_source.items():
            parent_id = row.get("parent_id")
            if parent_id is not None:
                parent = by_source.get((source, parent_id))
                require(
                    parent is not None, "Nested annotation parent is absent from the frozen cohort"
                )
                assert parent is not None
                row["parent_id"] = parent["id"]
    files["annotations.json"] = json_bytes(
        {"categories": categories, "images": images, "annotations": annotations}
    )
    files["provenance.json"] = json_bytes(
        {
            "dataset_id": version.id,
            "project_id": project_id,
            "images": origins,
            "manifest_sha256": version.manifest_sha256,
        }
    )
    revision = hashlib.sha256(
        json_bytes([version.manifest_sha256, images, categories, annotations, origins])
    ).hexdigest()
    write_archive(
        target,
        "dataset",
        version.id,
        revision,
        {
            "project_id": project_id,
            "selection": "reviewed eligible training members",
            "application": "ReefVision",
            "application_version": __version__,
            "dataset_id": version.id,
            "coordinate_convention": "source-image pixel xywh",
            "review_basis": "technical",
            "task": "segmentation"
            if any(a.get("segmentation") for a in annotations)
            else "detection",
            "class_ids": [c["id"] for c in classes],
            "source_manifest_sha256": version.manifest_sha256,
            "class_order": [c["name"] for c in categories],
        },
        files,
    )


def overlap(first: list[float], second: list[float]) -> float:
    x, y, w, h = first
    a, b, c, d = second
    intersection = max(0, min(x + w, a + c) - max(x, a)) * max(0, min(y + h, b + d) - max(y, b))
    return intersection / (w * h + c * d - intersection) if intersection else 0.0


def summarized_errors(
    cohort: list[JsonObject], predicted: dict[str, list[JsonObject]]
) -> JsonObject:
    """One-to-one class-aware train-only diagnostics. Uncertainty is score proximity to 0.5."""
    classes: dict[str, JsonObject] = {}
    ranks = []

    def counters(name: str) -> JsonObject:
        return classes.setdefault(
            name, dict(references=0, true_positives=0, false_negatives=0, false_positives=0)
        )

    for frame in cohort:
        require(frame["source_split"] == "train", "Only training images may inform generation.")
        truth = frame["annotations"]
        for ref in truth:
            counters(ref["class_name"])["references"] += 1
        available = set(range(len(truth)))
        extra = []
        uncertainty = 0.0
        for proposal in sorted(predicted[frame["source_sha256"]], key=lambda p: -p["score"]):
            group = counters(proposal["class_name"])
            uncertainty = max(uncertainty, 1 - abs(2 * proposal["score"] - 1))
            quality, index = max(
                (
                    (overlap(proposal["bbox"], truth[j]["bbox"]), j)
                    for j in available
                    if truth[j]["class_name"] == proposal["class_name"]
                ),
                default=(0, -1),
            )
            if quality >= 0.5:
                available.remove(index)
                group["true_positives"] += 1
            else:
                group["false_positives"] += 1
                extra.append(proposal)
        missed = [truth[j] for j in sorted(available)]
        for ref in missed:
            counters(ref["class_name"])["false_negatives"] += 1
        ranks.append(
            dict(
                source_sha256=frame["source_sha256"],
                misses=missed,
                extras=extra,
                uncertainty=uncertainty if predicted[frame["source_sha256"]] else None,
                errors=len(missed) + len(extra),
            )
        )
    return {
        "per_class": classes,
        "difficulty": sorted(
            ranks, key=lambda x: (-x["errors"], -(x["uncertainty"] or 0), x["source_sha256"])
        ),
    }


def export_failures(
    db: Session,
    settings: Settings,
    project_id: str,
    version_id: str,
    model_id: str,
    target: Path,
    limit: int,
    input_size: int,
    confidence: float,
    iou: float,
) -> None:
    from ultralytics.models.yolo.model import YOLO

    model, checkpoint = detector(db, settings, project_id, model_id)
    version, members = development(db, settings, project_id, version_id)
    predictor = YOLO(str(checkpoint), task="detect")
    counts: Counter[str] = Counter()
    cohort: list[JsonObject] = []
    predictions: dict[str, list[JsonObject]] = {}
    for item, origin, path in members[:limit]:
        truth = [
            {"class_name": o["class_name"], "bbox": xywh(o)} for o in item.annotation_snapshot_json
        ]
        require(
            not item.mask_annotation_snapshot_json,
            "Detection failure analysis requires bounding-box snapshots",
        )
        result = predictor.predict(
            str(path),
            device="cpu",
            imgsz=input_size,
            conf=confidence,
            iou=iou,
            verbose=False,
            save=False,
            rect=False,
            max_det=3000,
        )[0]
        assert result.boxes is not None
        emitted: list[JsonObject] = []
        for box, score, label in zip(
            result.boxes.xyxy.tolist(),
            result.boxes.conf.tolist(),
            result.boxes.cls.tolist(),
            strict=True,
        ):
            x, y, xx, yy = box
            emitted.append(
                {
                    "class_name": predictor.names[int(label)],
                    "bbox": [x, y, xx - x, yy - y],
                    "score": score,
                }
            )
        predictions[item.image_sha256] = emitted
        cohort.append(
            {
                **{key: origin.get(key) for key in SOURCE_IDENTITIES},
                "source_sha256": item.image_sha256,
                "split": "development",
                "source_split": "train",
                "width": item.width_px,
                "height": item.height_px,
                "annotations": truth,
            }
        )
        remaining = set(range(len(truth)))
        for p in sorted(emitted, key=lambda r: -r["score"]):
            choices = [
                (overlap(p["bbox"], truth[j]["bbox"]), j)
                for j in remaining
                if p["class_name"] == truth[j]["class_name"]
            ]
            best = max(choices, default=(0, -1))
            if best[0] >= 0.5:
                remaining.remove(best[1])
                counts["true_positives"] += 1
            else:
                counts["false_positives"] += 1
        counts["false_negatives"] += len(remaining)
    measurements = {k: counts[k] for k in ("true_positives", "false_positives", "false_negatives")}
    failures = {
        "model_sha256": model.sha256,
        "dataset_id": version.id,
        "manifest_sha256": version.manifest_sha256,
        "predictions": predictions,
        **summarized_errors(cohort, predictions),
        "cohort": cohort,
        "measurements": measurements,
        "strategies": (["hard_negative_review"] if counts["false_positives"] else [])
        + (["missed_object_review"] if counts["false_negatives"] else []),
        "parameters": {
            "input_size": input_size,
            "confidence": confidence,
            "nms_iou": iou,
            "matching_iou": 0.5,
            "device": "cpu",
            "selection": "first eligible SHA-256 in ascending order",
            "limit": limit,
        },
    }
    payload = json_bytes(failures)
    write_archive(
        target,
        "failures",
        f"{version.id}-{model.id}",
        hashlib.sha256(payload).hexdigest(),
        {
            "application": "ReefVision",
            "application_version": __version__,
            "task": "detection",
            "model_id": model.id,
            "project_id": project_id,
            "dataset_id": version.id,
        },
        {"failures.json": payload},
    )
