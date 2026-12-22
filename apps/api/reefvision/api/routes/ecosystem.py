"""Private researcher-facing package transfers between ReefVision applications."""

import hashlib
import io
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from reefvision import __version__
from reefvision.api.dependencies import get_db_session
from reefvision.ml.cpu_inference import with_cpu_inference_fallback
from reefvision.ml.ecosystem_onnx import export_detector
from reefvision.ml.edge_segmentation import export_segmenter
from reefvision.schemas.ecosystem import Deployment
from reefvision.services.ecosystem_exports import detector, export_dataset, export_failures
from reefvision.services.ecosystem_import import import_exchange
from reefvision.storage.ecosystem import (
    JsonObject,
    file_hash,
    json_bytes,
    load_json,
    require,
    write_archive,
)

router = APIRouter(prefix="/projects/{project_id}/ecosystem", tags=["ecosystem"])
DbSession = Annotated[Session, Depends(get_db_session)]


@router.post("/import")
def import_package(
    project_id: str,
    request: Request,
    session: DbSession,
    package: Annotated[UploadFile, File()],
    allow_experimental: bool = False,
) -> JsonObject:
    return import_exchange(
        session,
        request.app.state.settings,
        project_id,
        package.file,
        allow_experimental=allow_experimental,
    )


def download(
    name: str, create: Callable[[Path], None], *, cpu_inference: bool = False
) -> FileResponse:
    """Retry read-only CPU inference once on a known oneDNN convolution refusal."""
    if not cpu_inference:
        return _download(name, create)
    return with_cpu_inference_fallback(lambda: _download(name, create), "export")


def _download(name: str, create: Callable[[Path], None]) -> FileResponse:
    directory = tempfile.TemporaryDirectory(prefix="reefvision-exchange-")
    target = Path(directory.name) / name
    try:
        create(target)
        return FileResponse(
            target,
            media_type="application/zip",
            filename=name,
            background=BackgroundTask(directory.cleanup),
        )
    except Exception:
        directory.cleanup()
        raise


@router.get("/dataset/{version_id}")
def dataset_package(
    project_id: str, version_id: str, request: Request, session: DbSession
) -> FileResponse:
    return download(
        "reefvision-dataset.zip",
        lambda target: export_dataset(
            session, request.app.state.settings, project_id, version_id, target
        ),
    )


@router.get("/failures/{version_id}/{model_id}")
def failure_package(
    project_id: str,
    version_id: str,
    model_id: str,
    request: Request,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=1000)] = 16,
    input_size: Annotated[int, Query(ge=32, le=4096, multiple_of=32)] = 640,
    confidence: Annotated[float, Query(ge=0, le=1)] = 0.25,
    iou: Annotated[float, Query(gt=0, le=1)] = 0.45,
) -> FileResponse:
    return download(
        "reefvision-failures.zip",
        lambda target: export_failures(
            session,
            request.app.state.settings,
            project_id,
            version_id,
            model_id,
            target,
            limit,
            input_size,
            confidence,
            iou,
        ),
        cpu_inference=True,
    )


@router.post("/model/{model_id}/evaluations")
def attach_evaluations(
    project_id: str,
    model_id: str,
    request: Request,
    session: DbSession,
    reports: Annotated[list[UploadFile], File()],
) -> JsonObject:
    model, _ = detector(session, request.app.state.settings, project_id, model_id)
    require(1 <= len(reports) <= 16, "Choose up to 16 local evaluation reports")
    records = dict(model.metadata_json.get("external_evaluations", {}))
    for report in reports:
        contents = report.file.read((4 << 20) + 1)
        require(len(contents) <= 4 << 20, "Evaluation report exceeds 4 MiB")
        parsed = load_json(io.BytesIO(contents))
        identity = parsed.get("identity")
        require(
            isinstance(identity, dict) and identity.get("checkpoint_sha256") == model.sha256,
            "Evaluation report must identify the registered checkpoint SHA-256",
        )
        require(
            isinstance(parsed.get("results"), dict), "Evaluation report requires a results object"
        )
        digest = hashlib.sha256(contents).hexdigest()
        records[digest] = {
            "filename": Path(report.filename or "evaluation.json").name,
            "sha256": digest,
            "report": parsed,
        }
    require(len(records) <= 16, "Model already has 16 distinct evaluation reports")
    model.metadata_json = {**model.metadata_json, "external_evaluations": records}
    session.commit()
    return {"model_sha256": model.sha256, "reports": list(records)}


@router.post("/model/{model_id}")
def model_package(
    project_id: str, model_id: str, deployment: Deployment, request: Request, session: DbSession
) -> FileResponse:
    model, checkpoint = detector(
        session, request.app.state.settings, project_id, model_id, allow_masks=True
    )
    masks = model.task == "segment"
    require(
        not masks or deployment.profile == "full_frame",
        "Edge instance segmentation requires full-frame inference.",
    )

    def build(target: Path) -> None:
        graph = target.parent / "model.onnx"
        exporter = export_segmenter if masks else export_detector
        names, architecture = exporter(
            checkpoint, graph, deployment.input_size, model.class_map_json["labels"]
        )
        identity = hashlib.sha256(
            json_bytes(
                [
                    file_hash(graph),
                    deployment.model_dump(),
                    model.metadata_json.get("external_evaluations", {}),
                ]
            )
        ).hexdigest()
        edge: JsonObject = {
            "name": model.display_name[:160],
            "version": identity,
            "task": "detection",
            "format": "ultralytics_yolo_detect_v1",
            "input_dtype": "float32",
            "input_width": deployment.input_size,
            "input_height": deployment.input_size,
            "classes": names,
            "preprocessing": {"color_order": "rgb", "scale": "0_1", "letterbox": "centered"},
            "output": {
                "layout": "1x(4+classes)xN",
                "box_format": "xywh",
                "score_format": "class_probabilities",
            },
            "confidence_threshold": deployment.confidence,
            "iou_threshold": deployment.iou,
            "supported_profiles": ["full_frame", "thesis_tiling", "custom_tiling"],
        }
        if masks:
            edge.update(
                task="instance_segmentation",
                format="reefvision_onnx_v1",
                output={"layout": "xyxy_scores_classes"},
                supported_profiles=["full_frame"],
            )
            edge["preprocessing"]["layout"] = "nchw"
        meta = {
            "application": "ReefVision",
            "application_version": __version__,
            "task": edge["task"],
            "output_tensors": ["boxes", "scores", "classes", "masks"] if masks else ["detections"],
            "input_tensor": {
                "name": "images",
                "layout": "NCHW",
                "dtype": "float32",
                "range": [0, 1],
            },
            "provider_policy": "Verify CPU, CUDA or TensorRT availability on the receiving station",
            "architecture": model.metadata_json.get("source_architecture") or architecture,
            "runtime_format": "onnx",
            "coordinates": "source-pixel-xyxy",
            "source_model_sha256": model.sha256,
            "tiling": deployment.model_dump(
                include={"profile", "tile_width", "tile_height", "overlap"}
            ),
            "merge": {"method": "class_aware_nms", "iou_threshold": deployment.iou},
            "evaluation_provenance": {
                k: v
                for k, v in model.metadata_json.items()
                if k
                in (
                    "source_metrics",
                    "source_experiment_id",
                    "source_dataset_manifest_sha256",
                    "source_training_run_id",
                    "external_evaluations",
                )
            },
            "runtime_requirements": {"runtime": "ONNX Runtime", "opset": 17, "dtype": "float32"},
            "license": deployment.license,
            "source_model_id": model.id,
            "project_id": project_id,
        }
        write_archive(
            target,
            "model",
            model.id,
            identity,
            meta,
            {"model.onnx": graph, "metadata.json": json_bytes(edge)},
        )

    return download("reefvision-edge-model.zip", build, cpu_inference=True)
