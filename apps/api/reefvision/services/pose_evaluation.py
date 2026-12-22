"""Reproducible held-out evaluation for registered native ReefPose models."""

from __future__ import annotations

import csv
import io
import json
import platform
from collections.abc import Callable
from dataclasses import asdict, replace
from math import ceil, floor
from pathlib import Path
from time import perf_counter
from typing import Any

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from reefvision import __version__
from reefvision.config import Settings
from reefvision.db.models import (
    ModelRegistration,
    PoseEvaluationRun,
    PoseLandmarkSchema,
    PoseLandmarkSchemaRevision,
    PoseModelSchemaBinding,
    PoseTrainingDataset,
    PoseTrainingDatasetItem,
    Project,
    VideoAsset,
)
from reefvision.domain.errors import NotFoundError, ValidationError
from reefvision.domain.pose_evaluation import (
    PoseEvaluationInstance,
    PoseLandmarkEstimate,
    PoseLandmarkReference,
    evaluate_pose_instances,
)
from reefvision.ml.pose_evaluation import (
    PoseEvaluationLandmark,
    PoseEvaluationProviderExclusion,
    PoseEvaluationRuntime,
    PoseEvaluationSchema,
    create_pose_evaluation_runtime,
    reject_retired_pose_evaluation_provider,
)
from reefvision.schemas.pose_evaluation import (
    PoseEvaluationCreateRequest,
    PoseEvaluationRunResponse,
)
from reefvision.services.pose_schemas import definition_for_revision
from reefvision.services.pose_training_datasets import frozen_pose_video_identity
from reefvision.storage.checkpoint_approvals import require_local_execution_approval
from reefvision.storage.datasets import canonical_json_sha256
from reefvision.storage.models import hash_model_file
from reefvision.storage.projects import resolve_managed_project_path
from reefvision.storage.results_packages import sha256_file
from reefvision.storage.video_media import load_exact_video_frames


def create_reefpose_predictor(path: Path, *, device: str) -> Any:
    """Load the optional native runtime only when an evaluation is requested."""

    try:
        from reefvision.ml.reefpose.inference import ReefPosePredictor

        return ReefPosePredictor.from_checkpoint(path, device=device)
    except Exception as exc:
        raise ValidationError("Native ReefPose evaluation runtime could not be loaded") from exc


def create_provider_evaluation_runtime(
    model: ModelRegistration,
    checkpoint_path: Path,
    schema: PoseEvaluationSchema,
    device: str,
) -> PoseEvaluationRuntime:
    """Indirection kept explicit so tests never need optional provider runtimes."""

    return create_pose_evaluation_runtime(model, checkpoint_path, schema, device)


def _synchronize_cuda(device: str) -> None:
    if not device.casefold().startswith("cuda"):
        return
    try:
        import torch

        torch.cuda.synchronize()
    except Exception as exc:
        raise ValidationError("CUDA synchronization failed during pose evaluation") from exc


def pose_evaluation_result_sha256(run: PoseEvaluationRun) -> str:
    """Recompute a persisted evaluation result hash from authoritative columns."""

    return canonical_json_sha256(
        {
            "schema_version": run.schema_version,
            "configuration": dict(run.configuration_json or {}),
            "metrics": dict(run.metrics_json or {}),
            "predictions": list(run.predictions_json or []),
            "provenance": dict(run.provenance_json or {}),
            "warnings": list(run.warnings_json or []),
            "performance": {
                "inference_latency_ms": run.inference_latency_ms,
                "images_per_second": run.images_per_second,
            },
        }
    )


class PoseEvaluationService:
    def __init__(self, session: Session, settings: Settings) -> None:
        self.session = session
        self.settings = settings

    def _run(self, run_id: str) -> PoseEvaluationRun:
        run = self.session.get(PoseEvaluationRun, run_id)
        if run is None:
            raise NotFoundError("Pose evaluation run not found")
        return run

    def _schema_identity(self, model: ModelRegistration) -> tuple[str, int, str]:
        metadata = dict(model.metadata_json or {})
        binding = self.session.get(PoseModelSchemaBinding, model.id)
        if binding is not None:
            revision = self.session.scalar(
                select(PoseLandmarkSchemaRevision).where(
                    PoseLandmarkSchemaRevision.schema_id == binding.schema_id,
                    PoseLandmarkSchemaRevision.revision == binding.schema_revision,
                )
            )
            if revision is None:
                raise ValidationError("Registered pose model schema binding is invalid")
            return binding.schema_id, binding.schema_revision, revision.content_hash
        try:
            return (
                str(metadata["source_pose_schema_id"]),
                int(metadata["source_pose_schema_revision"]),
                str(metadata["source_pose_schema_content_hash"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError(
                "Registered ReefPose model lacks immutable anatomy schema provenance"
            ) from exc

    @staticmethod
    def _native_schema_identity(model: ModelRegistration) -> tuple[str, int, str]:
        metadata = dict(model.metadata_json or {})
        try:
            return (
                str(metadata["source_pose_schema_id"]),
                int(metadata["source_pose_schema_revision"]),
                str(metadata["reefpose_anatomy_integrity_hash"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationError(
                "Registered ReefPose model lacks native anatomy checkpoint provenance"
            ) from exc

    def _evaluation_schema(
        self,
        model: ModelRegistration,
        dataset: PoseTrainingDataset,
    ) -> PoseEvaluationSchema:
        metadata = dict(model.metadata_json or {})
        raw_schema = metadata.get("pose_landmark_schema")
        if not isinstance(raw_schema, dict):
            raise ValidationError("Registered pose model lacks landmark schema metadata")
        advertised = (
            str(raw_schema.get("schema_id") or ""),
            int(raw_schema.get("schema_revision") or 0),
            str(raw_schema.get("content_hash") or ""),
        )
        if advertised != self._schema_identity(model):
            raise ValidationError(
                "Registered pose model landmark metadata differs from its authoritative binding"
            )
        raw_landmarks: Any = None
        binding = self.session.get(PoseModelSchemaBinding, model.id)
        if binding is not None:
            bound_revision = self.session.scalar(
                select(PoseLandmarkSchemaRevision).where(
                    PoseLandmarkSchemaRevision.schema_id == binding.schema_id,
                    PoseLandmarkSchemaRevision.revision == binding.schema_revision,
                )
            )
            if bound_revision is None:
                raise ValidationError("Registered pose model schema binding is invalid")
            raw_landmarks = definition_for_revision(bound_revision).get("landmarks")
        if raw_landmarks is None:
            raw_landmarks = raw_schema.get("landmarks")
        if not isinstance(raw_landmarks, list) or not raw_landmarks:
            raise ValidationError("Registered pose model lacks stable landmark identity metadata")
        landmarks: list[PoseEvaluationLandmark] = []
        for index, raw in enumerate(raw_landmarks):
            if not isinstance(raw, dict):
                raise ValidationError("Registered pose model landmark metadata is invalid")
            landmark_id = str(raw.get("id") or raw.get("landmark_id") or "").strip()
            name = str(raw.get("name") or raw.get("semantic_label") or "").strip()
            try:
                raw_occurrence = raw.get("occurrence_index", raw.get("repeat_index", 0))
                occurrence_index = int(raw_occurrence if raw_occurrence is not None else 0)
            except (TypeError, ValueError) as exc:
                raise ValidationError(
                    f"Registered pose model landmark {index} has an invalid occurrence index"
                ) from exc
            if not landmark_id or not name or occurrence_index < 0:
                raise ValidationError("Registered pose model landmark metadata is incomplete")
            landmarks.append(PoseEvaluationLandmark(landmark_id, name, occurrence_index))
        if len({item.landmark_id for item in landmarks}) != len(landmarks):
            raise ValidationError("Registered pose model landmark IDs are not unique")
        return PoseEvaluationSchema(
            schema_id=dataset.pose_schema_id,
            revision=dataset.pose_schema_revision,
            content_hash=dataset.pose_schema_content_hash,
            landmarks=tuple(landmarks),
        )

    def _validate_frozen_dataset(
        self,
        dataset: PoseTrainingDataset,
        items: list[PoseTrainingDatasetItem],
    ) -> None:
        manifest = dict(dataset.manifest_json or {})
        if canonical_json_sha256(manifest) != dataset.manifest_sha256:
            raise ValidationError("Frozen evaluation dataset manifest integrity check failed")
        manifest_items = manifest.get("items")
        if not isinstance(manifest_items, list) or len(manifest_items) != dataset.item_count:
            raise ValidationError("Frozen evaluation dataset manifest item count has changed")
        summaries: dict[str, dict[str, Any]] = {}
        for raw_summary in manifest_items:
            if not isinstance(raw_summary, dict) or not isinstance(raw_summary.get("item_id"), str):
                raise ValidationError("Frozen evaluation dataset manifest is invalid")
            item_id = raw_summary["item_id"]
            if item_id in summaries:
                raise ValidationError("Frozen evaluation dataset manifest has duplicate items")
            summaries[item_id] = raw_summary
        if set(summaries) != {item.id for item in items}:
            raise ValidationError("Frozen evaluation dataset items differ from its manifest")

        summary_fields = (
            "item_sha256",
            "candidate_id",
            "video_id",
            "video_sha256",
            "video_track_id",
            "frame_index",
            "verified_track_revision",
            "verified_pose_sha256",
            "pose_schema_id",
            "pose_schema_revision",
            "pose_schema_content_hash",
        )
        schema = self.session.get(PoseLandmarkSchema, dataset.pose_schema_id)
        schema_revision = self.session.scalar(
            select(PoseLandmarkSchemaRevision).where(
                PoseLandmarkSchemaRevision.schema_id == dataset.pose_schema_id,
                PoseLandmarkSchemaRevision.revision == dataset.pose_schema_revision,
            )
        )
        if schema is None or schema_revision is None:
            raise ValidationError("Frozen evaluation anatomy schema revision is unavailable")
        schema_snapshot = {
            "schema_version": schema_revision.schema_version,
            "schema_id": schema_revision.schema_id,
            "schema_revision": schema_revision.revision,
            "name": schema.name,
            "groups": list(schema_revision.groups_json),
            "expanded_labels": list(schema_revision.expanded_labels_json),
            "keypoint_count": schema_revision.keypoint_count,
            "allows_repeated_labels": schema_revision.allows_repeated_labels,
            "content_hash": schema_revision.content_hash,
            **(
                {"definition": dict(schema_revision.definition_json)}
                if schema_revision.definition_json is not None
                else {}
            ),
        }
        for item in items:
            if (
                item.pose_schema_id,
                item.pose_schema_revision,
                item.pose_schema_content_hash,
            ) != (
                dataset.pose_schema_id,
                dataset.pose_schema_revision,
                dataset.pose_schema_content_hash,
            ):
                raise ValidationError("Frozen evaluation item schema identity has changed")
            expected = {
                "item_sha256": item.item_sha256,
                "candidate_id": item.candidate_id,
                "video_id": item.video_id,
                "video_sha256": item.video_sha256,
                "video_track_id": item.video_track_id,
                "frame_index": item.frame_index,
                "verified_track_revision": item.verified_track_revision,
                "verified_pose_sha256": item.verified_pose_sha256,
                "pose_schema_id": item.pose_schema_id,
                "pose_schema_revision": item.pose_schema_revision,
                "pose_schema_content_hash": item.pose_schema_content_hash,
            }
            summary = summaries[item.id]
            if any(summary.get(field) != expected[field] for field in summary_fields):
                raise ValidationError("Frozen evaluation item differs from its manifest")

            canonical_pose = dict(item.canonical_pose_json or {})
            verified_payload = {
                "schema_version": "pose-active-learning-verified-pose-0001",
                "video_track_id": item.video_track_id,
                "track_revision": item.verified_track_revision,
                "focus_frame": item.frame_index,
                "pose_schema_id": item.pose_schema_id,
                "pose_schema_revision": item.pose_schema_revision,
                "pose_observations": list(canonical_pose.get("pose_observations") or []),
                "keypoints": list(canonical_pose.get("keypoints") or []),
            }
            if canonical_json_sha256(verified_payload) != item.verified_pose_sha256:
                raise ValidationError("Frozen evaluation verified pose integrity check failed")
            video = self.session.get(VideoAsset, item.video_id)
            review = dict(item.review_provenance_json or {})
            review_before = review.get("before")
            candidate_provenance_sha256 = (
                review_before.get("candidate_provenance_sha256")
                if isinstance(review_before, dict)
                else None
            )
            if video is None or not isinstance(candidate_provenance_sha256, str):
                raise ValidationError("Frozen evaluation item provenance is incomplete")
            item_payload = {
                "schema_version": "pose-training-dataset-item-0001",
                "dataset_id": dataset.id,
                "candidate_id": item.candidate_id,
                "project_id": dataset.project_id,
                "source_round_id": dataset.source_round_id,
                "video": frozen_pose_video_identity(
                    video,
                    item.video_sha256,
                    item.video_revision,
                    dict(item.acquisition_provenance_json or {}),
                ),
                "video_track_id": item.video_track_id,
                "label_class_id": item.label_class_id,
                "verified_track_revision": item.verified_track_revision,
                "pose_schema": schema_snapshot,
                "verified_pose_sha256": item.verified_pose_sha256,
                "canonical_pose": canonical_pose,
                "source_models": list(item.source_models_json or []),
                "source_job_ids": list(item.source_job_ids_json or []),
                "acquisition_provenance": dict(item.acquisition_provenance_json or {}),
                "candidate_provenance_sha256": candidate_provenance_sha256,
                "review_provenance": review,
            }
            if canonical_json_sha256(item_payload) != item.item_sha256:
                raise ValidationError("Frozen evaluation item integrity check failed")

    @staticmethod
    def _check_leakage(model: ModelRegistration, dataset: PoseTrainingDataset) -> None:
        metadata = dict(model.metadata_json or {})
        forbidden_ids = {
            str(value)
            for value in (
                metadata.get("source_pose_training_dataset_id"),
                metadata.get("source_pose_validation_dataset_id"),
            )
            if value
        }
        forbidden_hashes = {
            str(value)
            for value in (
                metadata.get("source_pose_training_dataset_manifest_sha256"),
                metadata.get("source_pose_validation_dataset_manifest_sha256"),
            )
            if value
        }
        if dataset.id in forbidden_ids or dataset.manifest_sha256 in forbidden_hashes:
            raise ValidationError(
                "Evaluation leakage detected: choose a dataset that was not used for "
                "training or validation/model selection"
            )

    @staticmethod
    def _reference_instance(
        item: PoseTrainingDatasetItem,
        estimates: tuple[PoseLandmarkEstimate, ...],
        oks_sigmas: dict[str, float] | None,
    ) -> PoseEvaluationInstance:
        payload = dict(item.canonical_pose_json or {})
        raw_observations = payload.get("pose_observations")
        raw_bbox = payload.get("bbox")
        if not isinstance(raw_observations, list) or not isinstance(raw_bbox, list):
            raise ValidationError("Frozen evaluation pose is missing observations or bbox")
        if len(raw_bbox) != 4:
            raise ValidationError("Frozen evaluation pose bbox is invalid")
        width = float(raw_bbox[2])
        height = float(raw_bbox[3])
        normalization_length = (width**2 + height**2) ** 0.5
        if normalization_length <= 0:
            raise ValidationError("Evaluation pose bbox diagonal must be positive")
        references: list[PoseLandmarkReference] = []
        for raw in raw_observations:
            if not isinstance(raw, dict) or not raw.get("landmark_id"):
                raise ValidationError("Evaluation truth requires stable landmark IDs")
            try:
                references.append(
                    PoseLandmarkReference(
                        landmark_id=str(raw["landmark_id"]),
                        name=str(raw.get("semantic_label") or raw["landmark_id"]),
                        x=float(raw.get("x", 0.0)),
                        y=float(raw.get("y", 0.0)),
                        visibility=str(raw.get("status", "uncertain")),
                    )
                )
            except (TypeError, ValueError) as exc:
                raise ValidationError("Evaluation truth landmark is invalid") from exc
        return PoseEvaluationInstance(
            instance_id=item.id,
            references=tuple(references),
            estimates=estimates,
            normalization_length=normalization_length,
            reference_area=width * height if width > 0 and height > 0 else None,
            oks_sigmas=oks_sigmas,
        )

    def create(
        self,
        project_id: str,
        payload: PoseEvaluationCreateRequest,
        *,
        provider_neutral: bool = False,
        cancellation_check: Callable[[], None] | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> PoseEvaluationRunResponse:
        project = self.session.get(Project, project_id)
        model = self.session.get(ModelRegistration, payload.model_id)
        dataset = self.session.get(PoseTrainingDataset, payload.evaluation_dataset_id)
        if project is None:
            raise NotFoundError("Project not found")
        if model is None or dataset is None:
            raise NotFoundError("Pose model or evaluation dataset not found")
        if model.project_id != project_id or dataset.project_id != project_id:
            raise ValidationError("Pose evaluation inputs must belong to the selected project")
        if model.task != "pose":
            raise ValidationError("Pose evaluation requires a registered pose model")
        reject_retired_pose_evaluation_provider(model.provider_name)
        if not provider_neutral and model.provider_name != "reefpose":
            raise ValidationError("This evaluator currently requires a native ReefPose model")
        if dataset.status != "complete" or dataset.item_count < 1:
            raise ValidationError("Pose evaluation requires a completed immutable dataset")
        from reefvision.services.pose_holdouts import protect_existing_guided_holdouts

        protect_existing_guided_holdouts(
            self.session, self.settings, project_id, {"evaluation": dataset}
        )
        self._check_leakage(model, dataset)
        if self._schema_identity(model) != (
            dataset.pose_schema_id,
            dataset.pose_schema_revision,
            dataset.pose_schema_content_hash,
        ):
            raise ValidationError("Model and evaluation dataset anatomy schema identities differ")

        checkpoint_path = resolve_managed_project_path(self.settings, model.managed_path)
        checkpoint_sha, checkpoint_size = hash_model_file(checkpoint_path)
        if checkpoint_sha != model.sha256 or checkpoint_size != model.file_size_bytes:
            raise ValidationError("Registered ReefPose checkpoint integrity check failed")
        require_local_execution_approval(self.settings, model, checkpoint_path)
        items = list(
            self.session.scalars(
                select(PoseTrainingDatasetItem)
                .where(PoseTrainingDatasetItem.dataset_id == dataset.id)
                .order_by(PoseTrainingDatasetItem.video_id, PoseTrainingDatasetItem.frame_index)
            )
        )
        if len(items) != dataset.item_count:
            raise ValidationError("Frozen evaluation dataset item count has changed")
        self._validate_frozen_dataset(dataset, items)
        if payload.instance_mode == "full_frame" and len(
            {(item.video_id, item.frame_index) for item in items}
        ) < len(items):
            raise ValidationError(
                "Full-frame pose evaluation returns one pose per image. Select reviewed-box "
                "evaluation for frames containing multiple annotated animals."
            )

        schema = self._evaluation_schema(model, dataset)
        frame_requests: dict[str, list[int]] = {}
        videos: dict[str, VideoAsset] = {}
        for item in items:
            video = videos.get(item.video_id)
            if video is None:
                video = self.session.get(VideoAsset, item.video_id)
            if video is None or video.project_id != project_id:
                raise ValidationError("Frozen evaluation source video is unavailable")
            videos[item.video_id] = video
            if video.sha256 != item.video_sha256 or video.revision != item.video_revision:
                raise ValidationError("Frozen evaluation source video provenance has changed")
            frame_requests.setdefault(item.video_id, []).append(item.frame_index)
        frames: dict[tuple[str, int], Image.Image] = {}
        for video_id, indices in frame_requests.items():
            video = videos[video_id]
            video_path = resolve_managed_project_path(self.settings, video.managed_path)
            if cancellation_check is not None:
                cancellation_check()
            if not video_path.is_file() or sha256_file(video_path) != video.sha256:
                raise ValidationError("Frozen evaluation source video checksum has changed")
            decoded = (
                load_exact_video_frames(
                    video_path, video, indices, cancellation_check=cancellation_check
                )
                if cancellation_check is not None
                else load_exact_video_frames(video_path, video, indices)
            )
            for frame_index, image in decoded.items():
                frames[(video_id, frame_index)] = image

        runtime = create_provider_evaluation_runtime(
            model,
            checkpoint_path,
            schema,
            payload.device,
        )
        instances: list[PoseEvaluationInstance] = []
        predictions: list[dict[str, Any]] = []
        inference_seconds = 0.0
        try:
            for item_index, item in enumerate(items, start=1):
                if cancellation_check is not None:
                    cancellation_check()
                image = frames[(item.video_id, item.frame_index)]
                x_offset = y_offset = 0
                if payload.instance_mode == "reviewed_box":
                    raw_bbox = item.canonical_pose_json.get("bbox")
                    if not isinstance(raw_bbox, list) or len(raw_bbox) != 4:
                        raise ValidationError(
                            "Reviewed-box evaluation requires a frozen source-pixel box"
                        )
                    x, y, width, height = map(float, raw_bbox)
                    x_offset, y_offset = max(0, floor(x)), max(0, floor(y))
                    right, bottom = (
                        min(image.width, ceil(x + width)),
                        min(image.height, ceil(y + height)),
                    )
                    if right <= x_offset or bottom <= y_offset:
                        raise ValidationError("The reviewed animal box is outside the source image")
                    image = image.crop((x_offset, y_offset, right, bottom))
                _synchronize_cuda(runtime.resolved_device)
                started = perf_counter()
                prediction = runtime.predict(image)
                if payload.instance_mode == "reviewed_box":
                    prediction = replace(
                        prediction,
                        landmarks=tuple(
                            replace(point, x=point.x + x_offset, y=point.y + y_offset)
                            if point.visibility_state == "visible"
                            else point
                            for point in prediction.landmarks
                        ),
                    )
                _synchronize_cuda(runtime.resolved_device)
                inference_seconds += max(perf_counter() - started, 1e-12)
                if (prediction.schema_id, prediction.schema_revision) != (
                    schema.schema_id,
                    schema.revision,
                ):
                    raise ValidationError(
                        "Pose prediction anatomy differs from the evaluation schema"
                    )
                estimates = tuple(
                    PoseLandmarkEstimate(
                        landmark_id=item_prediction.landmark_id,
                        x=item_prediction.x,
                        y=item_prediction.y,
                        confidence=item_prediction.confidence,
                        visible=item_prediction.visibility_state == "visible",
                    )
                    for item_prediction in prediction.landmarks
                )
                instances.append(
                    self._reference_instance(
                        item,
                        estimates,
                        (
                            {key: float(value) for key, value in payload.oks_sigmas.items()}
                            if payload.oks_sigmas is not None
                            else None
                        ),
                    )
                )
                predictions.append(
                    {
                        "item_id": item.id,
                        "video_id": item.video_id,
                        "frame_index": item.frame_index,
                        "landmarks": [asdict(landmark) for landmark in prediction.landmarks],
                        "confidence": (
                            sum(landmark.confidence for landmark in prediction.landmarks)
                            / len(prediction.landmarks)
                            if prediction.landmarks
                            else 0.0
                        ),
                        "bbox": list(prediction.bbox) if prediction.bbox is not None else None,
                    }
                )
                if progress_callback is not None:
                    progress_callback(item_index, len(items))
        except PoseEvaluationProviderExclusion:
            raise
        except ValidationError:
            raise
        except Exception as exc:
            raise ValidationError("Pose evaluation inference failed") from exc
        finally:
            runtime.close()

        metrics = evaluate_pose_instances(
            instances,
            pck_thresholds=tuple(float(value) for value in payload.pck_thresholds),
            calibration_threshold=float(payload.calibration_threshold),
            calibration_bins=payload.calibration_bins,
            confidence_thresholds=tuple(float(value) for value in payload.confidence_thresholds),
            visibility_metrics_available=runtime.visibility_metrics_available,
            confidence_metrics_available=getattr(runtime, "confidence_metrics_available", True),
        )
        metrics_json = asdict(metrics)
        configuration = payload.model_dump(mode="json")
        resolved_device = runtime.resolved_device
        software: dict[str, Any] = {
            "reefvision": __version__,
            "python": platform.python_version(),
        }
        try:
            import torch

            software.update(
                {
                    "torch": torch.__version__,
                    "cuda_runtime": torch.version.cuda,
                }
            )
            if resolved_device.casefold().startswith("cuda") and torch.cuda.is_available():
                software["cuda_device"] = torch.cuda.get_device_name(resolved_device)
        except Exception:
            software["torch"] = "unavailable"
        performance = {
            "inference_latency_ms": (inference_seconds / len(items)) * 1000.0,
            "images_per_second": len(items) / inference_seconds,
        }
        provenance = {
            "project_id": project_id,
            "model_id": model.id,
            "provider_name": model.provider_name,
            "provider_version": model.provider_version,
            "checkpoint_sha256": checkpoint_sha,
            "checkpoint_size_bytes": checkpoint_size,
            "dataset_id": dataset.id,
            "dataset_manifest_sha256": dataset.manifest_sha256,
            "pose_schema_id": dataset.pose_schema_id,
            "pose_schema_revision": dataset.pose_schema_revision,
            "pose_schema_content_hash": dataset.pose_schema_content_hash,
            "truth_policy": "scientist_verified_only",
            "normalization_policy": "verified_bbox_diagonal",
            "software": software,
            "device_request": payload.device,
            "resolved_device": resolved_device,
        }
        result_payload = {
            "schema_version": "reefpose-evaluation-run-0001",
            "configuration": configuration,
            "metrics": metrics_json,
            "predictions": predictions,
            "provenance": provenance,
            "warnings": list(metrics.warnings),
            "performance": performance,
        }
        run = PoseEvaluationRun(
            project_id=project_id,
            model_id=model.id,
            evaluation_dataset_id=dataset.id,
            schema_version="reefpose-evaluation-run-0001",
            status="completed",
            configuration_json=configuration,
            metrics_json=metrics_json,
            predictions_json=predictions,
            provenance_json=provenance,
            warnings_json=list(metrics.warnings),
            result_sha256=canonical_json_sha256(result_payload),
            inference_latency_ms=performance["inference_latency_ms"],
            images_per_second=performance["images_per_second"],
        )
        try:
            self.session.add(run)
            self.session.commit()
            self.session.refresh(run)
        except Exception:
            self.session.rollback()
            raise
        return PoseEvaluationRunResponse.model_validate(run)

    def list_for_project(
        self, project_id: str, *, limit: int, offset: int
    ) -> list[PoseEvaluationRunResponse]:
        rows = self.session.scalars(
            select(PoseEvaluationRun)
            .where(PoseEvaluationRun.project_id == project_id)
            .order_by(PoseEvaluationRun.created_at.desc(), PoseEvaluationRun.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return [PoseEvaluationRunResponse.model_validate(row) for row in rows]

    def get(self, run_id: str) -> PoseEvaluationRunResponse:
        return PoseEvaluationRunResponse.model_validate(self._run(run_id))

    def export_json(self, run_id: str) -> dict[str, Any]:
        return self.get(run_id).model_dump(mode="json")

    def export_csv(self, run_id: str) -> str:
        run = self._run(run_id)
        per_landmark = dict(run.metrics_json.get("per_landmark") or {})
        stream = io.StringIO(newline="")
        fieldnames = [
            "landmark_id",
            "name",
            "visible_reference_count",
            "matched_visible_count",
            "localization_coverage",
            "mean_euclidean_error",
            "median_euclidean_error",
            "nme",
            "pck_json",
        ]
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        for landmark_id, metrics in sorted(per_landmark.items()):
            writer.writerow(
                {
                    **{key: metrics.get(key) for key in fieldnames if key != "pck_json"},
                    "landmark_id": landmark_id,
                    "pck_json": json.dumps(
                        metrics.get("pck", {}),
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                }
            )
        return stream.getvalue()
