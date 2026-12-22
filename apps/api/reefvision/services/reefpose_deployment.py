"""Export a digest-verified registered native pose model for Edge."""

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as DataError
from sqlalchemy.orm import Session

from reefvision import __version__
from reefvision.config import Settings
from reefvision.db.models import ModelRegistration
from reefvision.domain.errors import NotFoundError, ValidationError
from reefvision.ml.reefpose.schema import AnatomySchema
from reefvision.storage.checkpoint_approvals import verified_registered_checkpoint
from reefvision.storage.ecosystem import (
    HEX,
    JsonObject,
    file_hash,
    json_bytes,
    require,
    write_archive,
)

if TYPE_CHECKING:
    from reefvision.services.ecosystem_import import Admitted


def export_reefpose(
    session: Session,
    settings: Settings,
    project_id: str,
    model_id: str,
    target: Path,
    confidence: float,
) -> None:
    model = session.get(ModelRegistration, model_id)
    if not model or model.project_id != project_id:
        raise NotFoundError("Registered ReefPose model not found in this project")
    require(
        model.provider_name == "reefpose" and model.task == "pose" and model.purpose == "detector",
        "Choose a registered native ReefPose-S frame model",
    )
    checkpoint = verified_registered_checkpoint(settings, model)
    graph = target.parent / "model.onnx"
    anatomy = model.metadata_json.get("reefpose_anatomy_schema")
    require(
        isinstance(anatomy, dict)
        and anatomy.get("integrity_hash")
        == model.metadata_json.get("reefpose_anatomy_integrity_hash"),
        "Registered anatomy mismatch. Re-register a verified original ReefPose checkpoint.",
    )
    try:
        from reefvision.ml.reefpose.deployment import export_heads
    except ImportError as exc:
        raise ValidationError("ReefPose export requires the local PyTorch provider") from exc
    assert isinstance(anatomy, dict)
    edge = export_heads(checkpoint, graph, anatomy, model.class_map_json.get("labels", []))
    edge.update(name=model.display_name[:160], confidence_threshold=confidence)
    digest = file_hash(graph)
    identity = hashlib.sha256(json_bytes([digest, model.sha256, edge])).hexdigest()
    edge["version"] = identity
    meta = {
        "source_application": "ReefVision",
        "source_application_version": __version__,
        "architecture": "reefpose_s_v1",
        "runtime_format": "onnx",
        "coordinates": "source-pixel-xy",
        "source_model_sha256": model.sha256,
        "model_sha256": digest,
        "source_model_id": model.id,
        "project_id": project_id,
        "tiling": {"profile": "full_frame"},
        "merge": {"method": "none"},
        "evaluation_provenance": {
            key: model.metadata_json[key]
            for key in (
                "source_training_run_id",
                "source_pose_training_dataset_id",
                "source_pose_training_dataset_manifest_sha256",
            )
            if key in model.metadata_json
        },
        "runtime_requirements": {"runtime": "ONNX Runtime", "opset": 17, "dtype": "float32"},
        "providers": ["CPUExecutionProvider"],
        "input": {"name": "images", "layout": "NCHW", "batch": 1},
        "decode": {
            "score": "sigmoid(peak_heatmap_logit) * sigmoid(visibility_logit)",
            "visible": "sigmoid(visibility_logit) >= 0.5 and score >= confidence_threshold",
            "missing_coordinates": None,
            "peak": "first row-major maximum after sigmoid",
            "restore": "(peak * stride - padding) * source_size / resized_size, clamped per axis",
            "max_animals": 1,
        },
        "license": "Private research use",
    }
    write_archive(
        target,
        "model",
        model.id,
        identity,
        meta,
        {"model.onnx": graph, "metadata.json": json_bytes(edge)},
    )


class _Observation(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    id: str
    name: str
    x: float | None
    y: float | None
    visible: bool
    confidence: float = Field(ge=0, le=1)
    visibility: float = Field(ge=0, le=1)


def _anatomy(metadata: JsonObject) -> AnatomySchema:
    raw = metadata.get("anatomy")
    if not isinstance(raw, dict):
        raise ValidationError("Missing ReefPose anatomy. Re-export the original deployment.")
    try:
        schema = AnatomySchema.from_dict(raw)
    except (AttributeError, TypeError, ValueError, OverflowError) as exc:
        raise ValidationError("Invalid ReefPose anatomy or skeleton integrity hash") from exc
    require(
        json_bytes(raw) == json_bytes(schema.to_dict()),
        "ReefPose requires complete landmark IDs, names, order, skeleton and anatomy digest",
    )
    return schema


def validate_pose_observations(
    provenance: JsonObject, images: "Admitted", categories: dict[int, JsonObject]
) -> None:
    """Validate Edge identities before the import transaction writes any project data."""
    pins = provenance.get("model_pins")
    for _, origin, _, info, annotations in images.values():
        details = origin.get("output_details")
        pose = details.get("pose") if isinstance(details, dict) else None
        camera = origin.get("camera_id")
        pin = pins.get(str(camera)) if isinstance(pins, dict) else None
        metadata = pin.get("metadata") if isinstance(pin, dict) else None
        if not (
            pose is not None
            or origin.get("task") == "pose"
            or (isinstance(metadata, dict) and metadata.get("format") == "reefpose_s_v1")
        ):
            continue
        if not (
            isinstance(pose, dict)
            and isinstance(metadata, dict)
            and metadata.get("format") == "reefpose_s_v1"
            and metadata.get("task") == "pose"
            and origin.get("ground_truth") is False
            and isinstance(camera, str)
            and camera
            and origin.get("utc")
            and origin.get("task") == "pose"
            and origin.get("event_id")
            and origin.get("review_status") == "unreviewed"
            and isinstance(pin, dict)
            and isinstance(origin.get("model_id"), str)
            and origin.get("model_id")
            and origin.get("model_id") == pin.get("model_id")
            and origin.get("model_sha256") == pin.get("model_sha256")
            and origin.get("class_mapping") == metadata.get("classes")
            and isinstance(origin.get("model_sha256"), str)
            and HEX.fullmatch(origin["model_sha256"])
        ):
            raise ValidationError("Missing or incompatible Edge pose observation provenance")
        schema = _anatomy(metadata)
        slots = {slot.landmark_id: i for i, slot in enumerate(schema.landmarks)}
        skeleton = [[slots[e.source_id], slots[e.target_id]] for e in schema.skeleton]
        assert isinstance(details, dict)
        require(
            pose.get("schema_id") == schema.schema_id and details.get("skeleton") == skeleton,
            "Observation schema or skeleton conflicts with the ReefPose deployment",
        )
        records = pose.get("landmarks")
        if not isinstance(records, list) or len(records) != schema.keypoint_count:
            raise ValidationError("Every landmark must appear in the ReefPose anatomy order")
        try:
            points = [_Observation.model_validate(item) for item in records]
        except DataError as exc:
            raise ValidationError("Invalid ReefPose coordinates, visibility or confidence") from exc
        for point, slot in zip(points, schema.landmarks, strict=True):
            require(
                (point.id, point.name) == (slot.landmark_id, slot.name),
                "ReefPose landmark IDs or names do not match the pinned anatomy order",
            )
            if point.visible:
                require(
                    point.x is not None
                    and 0 <= point.x < info.width_px
                    and point.y is not None
                    and 0 <= point.y < info.height_px
                    and point.visibility >= 0.5,
                    "Visible ReefPose landmarks must be inside the captured source image",
                )
            else:
                require(
                    point.x is None and point.y is None,
                    "Missing ReefPose landmarks must use null coordinates",
                )
        require(
            len(annotations) == int(any(item.visible for item in points)),
            "A single-animal ReefPose frame requires one box when any landmark is visible",
        )
        for annotation, _, _ in annotations:
            require(
                metadata.get("classes") == {"0": categories[annotation["category_id"]]["name"]}
                and annotation.get("model_class_id", 0) == 0
                and annotation.get("track_id") == pose.get("track_id"),
                "Edge pose class or track identity conflicts with the observation",
            )
