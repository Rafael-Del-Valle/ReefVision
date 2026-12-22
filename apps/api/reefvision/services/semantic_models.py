"""Semantic model registration and inference-job integration."""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import func, select, update

from reefvision.db.models import (
    ExperimentRecord,
    Job,
    ModelRegistration,
    PoseLandmarkSchema,
    PoseLandmarkSchemaRevision,
    PoseModelSchemaBinding,
    PoseTrainingDataset,
    ProjectExchangePackage,
    TrainingRun,
)
from reefvision.domain.errors import (
    CheckpointApprovalRequired,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from reefvision.ml.model_bundles import checkpoint_requires_trust, require_checkpoint_trust
from reefvision.ml.provider_hub import require_image_inference_provider
from reefvision.ml.semantic_segmentation import (
    NNUNET_PROVIDER_ID,
    SEMANTIC_SEGMENTATION_TASK,
)
from reefvision.schemas.jobs import JobResponse
from reefvision.schemas.models import (
    InferenceJobCreateRequest,
    ModelRegistrationResponse,
    PoseLandmarkSchemaUpdateRequest,
    RegisterModelFromRunRequest,
)
from reefvision.services.image_adjustments_v18 import adjusted_inference_binding
from reefvision.services.model_runtime import ModelRuntimeService, pinned_job_settings
from reefvision.services.pose_schemas import (
    ANATOMY_SCHEMA_VERSION,
    checkpoint_definition,
    definition_for_revision,
)
from reefvision.services.pose_training_exports import PoseTrainingExportService
from reefvision.services.project_exchange_pose_training import (
    checkpoint_schema_matches,
    recover_imported_pose_training,
)
from reefvision.services.segmentation_models import SegmentationModelService
from reefvision.services.workflow_pose_sources import verify_pose_dataset_separation
from reefvision.storage.checkpoint_approvals import (
    remember_checkpoint_approval,
    verified_registered_checkpoint,
)
from reefvision.storage.datasets import canonical_json_sha256
from reefvision.storage.models import copy_model_file, hash_model_file
from reefvision.storage.projects import resolve_managed_project_path
from reefvision.storage.training import verify_pose_checkpoint_digest

SEMANTIC_MODEL_PURPOSE = "semantic_segmenter"
SEMANTIC_BUNDLE_METADATA = "reefvision-semantic-model.json"


class SemanticModelService(SegmentationModelService):
    """Register nnU-Net bundles and queue semantic inference jobs."""

    def _semantic_metadata(self, source_path: Path) -> dict[str, Any]:
        if not source_path.is_file() or source_path.suffix.casefold() != ".zip":
            raise ValidationError("Semantic model registration requires a ReefVision .zip bundle")
        try:
            with zipfile.ZipFile(source_path) as archive:
                raw_payload = json.loads(archive.read(SEMANTIC_BUNDLE_METADATA).decode("utf-8"))
        except (OSError, zipfile.BadZipFile, KeyError, json.JSONDecodeError) as exc:
            raise ValidationError("Semantic model bundle metadata is invalid") from exc
        if not isinstance(raw_payload, dict):
            raise ValidationError("Semantic model bundle metadata must be an object")
        payload: dict[str, Any] = raw_payload
        if payload.get("format") != "reefvision_nnunet_v2":
            raise ValidationError("The selected ZIP is not a ReefVision nnU-Net model bundle")
        if payload.get("provider_id") != NNUNET_PROVIDER_ID:
            raise ValidationError("The semantic model bundle provider is unsupported")
        classes = payload.get("classes")
        if not isinstance(classes, list) or not classes:
            raise ValidationError("Semantic model bundle classes are missing")
        if any(
            not isinstance(item, dict) or "class_name" not in item or "pixel_value" not in item
            for item in classes
        ):
            raise ValidationError("Semantic model bundle class metadata is invalid")
        return payload

    def _register_pose_model_from_run(
        self,
        project_id: str,
        payload: RegisterModelFromRunRequest,
        run: TrainingRun,
    ) -> ModelRegistrationResponse:
        """Register a trained pose checkpoint against its exact frozen schema."""

        if run.project_id != project_id:
            raise ValidationError("Training runs must belong to the selected project")

        if run.status != "completed" or not run.result_checkpoint_path:
            raise ValidationError(
                "Only completed pose-training runs with a finalized checkpoint can be registered"
            )

        if run.provider_id not in {"reefpose", "ultralytics"}:
            raise ValidationError(
                "Trained-pose registration supports ReefPose and Ultralytics checkpoints only"
            )

        recover_imported_pose_training(self.session, run)
        artifact_manifest = dict(run.artifact_manifest_json or {})

        split_manifest_raw = artifact_manifest.get("pose_split_manifest")

        if not isinstance(
            split_manifest_raw,
            dict,
        ):
            raise ValidationError("Pose training run is missing its immutable split manifest")

        split_manifest = dict(split_manifest_raw)

        if canonical_json_sha256(split_manifest) != run.split_manifest_sha256:
            raise ValidationError(
                "Pose training split manifest checksum no longer matches the persisted training run"
            )

        training_dataset_id = str(
            artifact_manifest.get("pose_training_dataset_id")
            or split_manifest.get("training_dataset_id")
            or ""
        )

        if not training_dataset_id:
            raise ValidationError(
                "Pose training run is missing its frozen training dataset identity"
            )

        training_dataset = self.session.get(
            PoseTrainingDataset,
            training_dataset_id,
        )

        if training_dataset is None or training_dataset.project_id != project_id:
            raise ValidationError("Frozen pose training dataset no longer belongs to this project")

        if training_dataset.status != "complete":
            raise ValidationError(
                "Only complete immutable pose datasets may produce registered models"
            )

        if training_dataset.manifest_sha256 != run.dataset_manifest_sha256:
            raise ValidationError(
                "Pose training dataset manifest no longer matches the training run"
            )

        advertised_training_manifest = str(
            split_manifest.get("training_dataset_manifest_sha256") or ""
        )

        if (
            advertised_training_manifest
            and advertised_training_manifest != training_dataset.manifest_sha256
        ):
            raise ValidationError(
                "Pose training split manifest references a different training dataset checksum"
            )

        schema_id = str(
            artifact_manifest.get("pose_schema_id") or split_manifest.get("pose_schema_id") or ""
        )

        schema_revision_value = artifact_manifest.get("pose_schema_revision") or split_manifest.get(
            "pose_schema_revision"
        )

        schema_hash = str(
            artifact_manifest.get("pose_schema_content_hash")
            or split_manifest.get("pose_schema_content_hash")
            or ""
        )

        if not schema_id or schema_revision_value is None or not schema_hash:
            raise ValidationError("Pose training run is missing exact landmark-schema provenance")

        schema_revision = int(schema_revision_value)

        if (
            schema_id != training_dataset.pose_schema_id
            or schema_revision != training_dataset.pose_schema_revision
            or schema_hash != training_dataset.pose_schema_content_hash
        ):
            raise ValidationError(
                "Pose training run landmark-schema provenance does not "
                "match the frozen training dataset"
            )

        revision = self.session.scalar(
            select(PoseLandmarkSchemaRevision).where(
                PoseLandmarkSchemaRevision.schema_id == schema_id,
                PoseLandmarkSchemaRevision.revision == schema_revision,
            )
        )

        if revision is None:
            raise ValidationError("Frozen pose landmark-schema revision no longer exists")

        if revision.content_hash != schema_hash:
            raise ValidationError("Frozen pose landmark-schema content hash changed")

        schema = self.session.get(PoseLandmarkSchema, schema_id)
        if schema is None or schema.project_id != project_id:
            raise ValidationError("Frozen pose landmark schema no longer belongs to this project")

        validation_dataset_id = (
            str(
                artifact_manifest.get("pose_validation_dataset_id")
                or split_manifest.get("validation_dataset_id")
                or ""
            )
            or None
        )

        validation_manifest_sha256 = (
            str(
                artifact_manifest.get("pose_validation_dataset_manifest_sha256")
                or split_manifest.get("validation_dataset_manifest_sha256")
                or ""
            )
            or None
        )

        if validation_dataset_id is not None:
            validation_dataset = self.session.get(
                PoseTrainingDataset,
                validation_dataset_id,
            )

            if validation_dataset is None or validation_dataset.project_id != project_id:
                raise ValidationError(
                    "Frozen pose validation dataset no longer belongs to this project"
                )

            if (
                validation_manifest_sha256
                and validation_dataset.manifest_sha256 != validation_manifest_sha256
            ):
                raise ValidationError(
                    "Pose validation dataset checksum no longer matches training provenance"
                )

            if validation_dataset.pose_schema_content_hash != schema_hash:
                raise ValidationError(
                    "Pose validation dataset landmark schema no longer "
                    "matches the trained model schema"
                )
            verify_pose_dataset_separation(self.session, training_dataset, validation_dataset)
            PoseTrainingExportService(
                self.session, self.settings
            ).verify_completed_frame_separation(
                training_dataset.id, validation_dataset.id, artifact_manifest
            )

        source_path = resolve_managed_project_path(
            self.settings,
            run.result_checkpoint_path,
        )

        if not source_path.is_file():
            raise ValidationError("Trained pose checkpoint is missing")

        actual_checkpoint_sha256, actual_checkpoint_size = hash_model_file(source_path)
        verify_pose_checkpoint_digest(
            artifact_manifest, run.result_checkpoint_path, actual_checkpoint_sha256
        )

        # Inspect before registration so a malformed or incompatible
        # checkpoint cannot leave behind a partially registered model.
        provider = self._provider_for_registration(
            "detector",
            run.provider_id,
        )

        inspected = provider.inspect_model(source_path)

        if inspected.task != "pose":
            raise ValidationError(
                "Completed pose training checkpoint does not identify itself as task=pose"
            )

        raw_shape = inspected.metadata.get("pose_keypoint_shape")

        if (
            not isinstance(
                raw_shape,
                list,
            )
            or not raw_shape
            or not isinstance(
                raw_shape[0],
                int,
            )
        ):
            raise ValidationError("Trained pose checkpoint did not expose a keypoint shape")

        checkpoint_keypoint_count = int(raw_shape[0])

        if checkpoint_keypoint_count != revision.keypoint_count:
            raise ValidationError(
                "Trained pose checkpoint expects "
                f"{checkpoint_keypoint_count} landmarks but the frozen "
                f"schema defines {revision.keypoint_count}"
            )

        if run.provider_id == "reefpose":
            checkpoint_labels = inspected.metadata.get("pose_landmark_labels")
            if checkpoint_labels != list(revision.expanded_labels_json):
                raise ValidationError(
                    "ReefPose checkpoint landmark labels do not match the frozen schema"
                )
            anatomy = inspected.metadata.get("reefpose_anatomy_schema")
            if not isinstance(anatomy, dict) or (
                not checkpoint_schema_matches(
                    self.session, run, anatomy.get("schema_id"), revision.schema_id
                )
                or anatomy.get("revision") != revision.revision
            ):
                raise ValidationError(
                    "ReefPose checkpoint anatomy identity does not match the frozen schema"
                )

        experiment = self.session.scalar(
            select(ExperimentRecord).where(ExperimentRecord.training_run_id == run.id)
        )

        schema_snapshot = {
            "schema_version": revision.schema_version,
            "schema_id": revision.schema_id,
            "schema_name": schema.name,
            "schema_revision": revision.revision,
            "groups": list(revision.groups_json),
            "expanded_labels": list(revision.expanded_labels_json),
            "keypoint_count": (revision.keypoint_count),
            "allows_repeated_labels": (revision.allows_repeated_labels),
            "content_hash": (revision.content_hash),
            **(
                {
                    "definition": dict(revision.definition_json),
                    "landmarks": list(revision.definition_json.get("landmarks", [])),
                    "edges": list(revision.definition_json.get("edges", [])),
                }
                if revision.definition_json is not None
                else {}
            ),
        }

        metadata_overrides: dict[
            str,
            object,
        ] = {
            "registered_from": ("training_run"),
            "source_training_run_id": (run.id),
            "source_dataset_version_id": (run.dataset_version_id),
            "source_dataset_manifest_sha256": (run.dataset_manifest_sha256),
            "source_split_manifest_sha256": (run.split_manifest_sha256),
            "source_result_checkpoint_path": (run.result_checkpoint_path),
            "source_metrics": dict(run.metrics_json or {}),
            "source_training_config": dict(run.training_config_json or {}),
            "source_device": run.device,
            "source_precision": run.precision,
            "source_checkpoint_sha256": actual_checkpoint_sha256,
            "source_checkpoint_size_bytes": actual_checkpoint_size,
            "source_experiment_id": (experiment.id if experiment is not None else None),
            "source_pose_training_dataset_id": (training_dataset.id),
            "source_pose_training_dataset_manifest_sha256": (training_dataset.manifest_sha256),
            "source_pose_validation_dataset_id": (validation_dataset_id),
            "source_pose_validation_dataset_manifest_sha256": (validation_manifest_sha256),
            "source_pose_schema_id": (revision.schema_id),
            "source_pose_schema_revision": (revision.revision),
            "source_pose_schema_content_hash": (revision.content_hash),
            "source_pose_validation_mode": (split_manifest.get("validation_mode")),
            "source_initial_pose_model_id": (run.initial_checkpoint_model_id),
            "source_initial_pose_model_sha256": (run.resolved_model_checksum),
            "source_architecture": (run.architecture),
            "pose_landmark_schema": (schema_snapshot),
        }

        default_display_name = (
            f"{run.run_name} pose {run.id[:8]}"
            if run.provider_id == "reefpose"
            else f"{run.run_name} pose"
        )
        display_name = payload.display_name or default_display_name

        registered = self._register_model_path(
            project_id,
            purpose="detector",
            provider_name=(run.provider_id),
            source_path=source_path,
            source_filename=(Path(run.result_checkpoint_path).name),
            display_name=display_name,
            notes=(payload.notes or run.notes),
            metadata_overrides=(metadata_overrides),
        )

        model = self._model(registered.id)

        if model.task != "pose" or model.provider_name != run.provider_id:
            raise ValidationError(
                "Registered trained model provider/task differs from the completed pose run"
            )

        binding = self.session.get(
            PoseModelSchemaBinding,
            model.id,
        )

        if binding is None:
            binding = PoseModelSchemaBinding(
                model_id=model.id,
                schema_id=(revision.schema_id),
                schema_revision=(revision.revision),
            )

            self.session.add(binding)

        elif (
            binding.schema_id != revision.schema_id or binding.schema_revision != revision.revision
        ):
            raise ConflictError(
                "The trained pose checkpoint is already bound to a "
                "different landmark-schema revision"
            )

        model_metadata = dict(model.metadata_json or {})
        # The registry deduplicates identical checkpoint bytes across runs. Its
        # original training record remains the source of the model in Model Hub.
        if model_metadata.get("source_training_run_id") is None:
            model.metadata_json = {**model_metadata, **metadata_overrides}

        self.session.commit()
        self.session.refresh(model)

        return ModelRegistrationResponse.model_validate(model)

    def _check_run_checkpoint_trust(
        self,
        run: TrainingRun,
        checkpoint: Path,
        approved_sha256: str | None,
    ) -> str | None:
        project = self._project(run.project_id)
        project_root = resolve_managed_project_path(self.settings, project.storage_root)
        if not checkpoint.is_relative_to(project_root):
            raise ValidationError("The completed training checkpoint must belong to its project")
        policy = self.settings.allow_unsafe_pickled_models
        if not checkpoint_requires_trust(
            checkpoint,
            purpose="detector" if run.task == "pose" else run.task,
            provider_name=run.provider_id,
        ):
            return None
        if policy is not None:
            require_checkpoint_trust(policy, approved=False)
            return None
        actual, _ = hash_model_file(checkpoint)
        manifest = run.artifact_manifest_json or {}
        expected = manifest.get("result_checkpoint_sha256") or manifest.get("bundle_sha256")
        if expected and actual != expected:
            raise ValidationError("The training checkpoint checksum changed after completion")
        if approved_sha256 == actual:
            return actual
        job = self.session.get(Job, run.job_id) if run.job_id else None
        root = resolve_managed_project_path(
            self.settings, f"{project.storage_root}/training/{run.id}"
        )
        if (
            expected == actual
            and checkpoint.is_relative_to(root)
            and job is not None
            and job.status == "succeeded"
            and job.job_type == "training"
            and job.project_id == run.project_id
            and job.request_json.get("training_run_id") == run.id
        ):
            # Exchange imports recreate both runs and jobs. Only a local completion
            # may convey automatic trust in the checkpoint bytes.
            imports = self.session.scalars(
                select(ProjectExchangePackage).where(
                    ProjectExchangePackage.project_id == project.id,
                    ProjectExchangePackage.direction == "import",
                )
            )
            if not any(run.id in item.options_json.get("id_map", {}).values() for item in imports):
                return actual
        raise CheckpointApprovalRequired(checkpoint.name, actual)

    def register_model_from_run(
        self,
        project_id: str,
        payload: RegisterModelFromRunRequest,
    ) -> ModelRegistrationResponse:
        run = self.session.get(TrainingRun, payload.training_run_id)
        if run is None:
            raise NotFoundError("Training run not found")
        if run.project_id != project_id:
            raise ValidationError("Training runs must belong to the selected project")
        approved_digest = None
        if run.status == "completed" and run.result_checkpoint_path:
            candidate_path = resolve_managed_project_path(self.settings, run.result_checkpoint_path)
            if candidate_path.is_file():
                approved_digest = self._check_run_checkpoint_trust(
                    run, candidate_path, payload.approved_checkpoint_sha256
                )
        if run.registered_model_id and run.result_checkpoint_path:
            original = self._model(run.registered_model_id)
            checkpoint = resolve_managed_project_path(self.settings, run.result_checkpoint_path)
            if not checkpoint.is_file() or hash_model_file(checkpoint)[0] != original.sha256:
                raise ConflictError(
                    "The completed checkpoint no longer matches this run's registered model"
                )
        if run.task == "pose":
            model = self._register_pose_model_from_run(project_id, payload, run)
        elif run.task == SEMANTIC_SEGMENTATION_TASK:
            model = self._register_semantic_model_from_run(project_id, payload, run)
        else:
            model = super().register_model_from_run(project_id, payload)
        if model.task != run.task or model.provider_name != run.provider_id:
            raise ConflictError(
                "The registered checkpoint does not match this training task and provider"
            )
        if approved_digest is not None:
            if model.sha256 != approved_digest:
                raise ConflictError("The registered checkpoint changed after approval")
            remember_checkpoint_approval(self.settings, model)
        if run.registered_model_id != model.id:
            linked = self.session.scalar(
                update(TrainingRun)
                .where(
                    TrainingRun.id == run.id,
                    TrainingRun.registered_model_id.is_(None)
                    | (TrainingRun.registered_model_id == model.id),
                )
                .values(registered_model_id=model.id)
                .returning(TrainingRun.id)
            )
            if linked is None:
                raise ConflictError(
                    "This training run is already associated with a different checkpoint"
                )
            self.session.commit()
        return model

    def _register_semantic_model_from_run(
        self, project_id: str, payload: RegisterModelFromRunRequest, run: TrainingRun
    ) -> ModelRegistrationResponse:
        if run.project_id != project_id:
            raise ValidationError("Training runs must belong to the selected project")
        if run.status != "completed" or not run.result_checkpoint_path:
            raise ValidationError(
                "Only completed semantic runs with a finalized bundle can be registered"
            )

        project = self._project(project_id)
        source_path = resolve_managed_project_path(
            self.settings,
            run.result_checkpoint_path,
        )
        bundle = self._semantic_metadata(source_path)
        checksum, size = hash_model_file(source_path)
        existing = self.models.find_by_checksum(project_id, checksum)
        if existing is not None:
            return ModelRegistrationResponse.model_validate(existing)

        display_name = (payload.display_name or f"{run.run_name} semantic").strip()
        if self.models.find_by_display_name(project_id, display_name) is not None:
            raise ConflictError(
                "A different model is already registered with that display name in this project"
            )

        labels_by_name = {
            label_class.name.strip().casefold(): label_class.id
            for label_class in project.label_classes
            if label_class.is_active
        }
        raw_classes = bundle["classes"]
        if not isinstance(raw_classes, list):
            raise ValidationError("Semantic model bundle classes are invalid")
        classes: list[dict[str, Any]] = [item for item in raw_classes if isinstance(item, dict)]
        labels = [str(item["class_name"]) for item in classes]
        class_map = {
            "labels": labels,
            "mapping": {label: labels_by_name.get(label.strip().casefold()) for label in labels},
            "pixel_values": {str(item["class_name"]): int(item["pixel_value"]) for item in classes},
        }

        model_id = str(uuid4())
        managed_path = f"{project.storage_root}/models/{model_id}.zip"
        destination = resolve_managed_project_path(self.settings, managed_path)
        copied_checksum, copied_size = copy_model_file(source_path, destination)
        if copied_checksum != checksum or copied_size != size:
            destination.unlink(missing_ok=True)
            raise ValidationError("Managed semantic model copy verification failed")

        experiment = self.session.scalar(
            select(ExperimentRecord).where(ExperimentRecord.training_run_id == run.id)
        )
        model = ModelRegistration(
            id=model_id,
            project_id=project_id,
            purpose=SEMANTIC_MODEL_PURPOSE,
            display_name=display_name,
            source_filename=source_path.name,
            managed_path=managed_path,
            sha256=checksum,
            file_size_bytes=size,
            framework="nnunetv2",
            task=SEMANTIC_SEGMENTATION_TASK,
            provider_name=NNUNET_PROVIDER_ID,
            provider_version=str(bundle.get("provider_version", "unknown")),
            class_map_json=class_map,
            input_size_json=None,
            metadata_json={
                **bundle,
                "registered_from": "training_run",
                "source_training_run_id": run.id,
                "source_dataset_version_id": run.dataset_version_id,
                "source_dataset_manifest_sha256": run.dataset_manifest_sha256,
                "source_split_manifest_sha256": run.split_manifest_sha256,
                "source_result_checkpoint_path": run.result_checkpoint_path,
                "source_metrics": dict(run.metrics_json),
                "source_experiment_id": experiment.id if experiment is not None else None,
                "proposal_geometry": "raster_mask",
            },
            notes=(payload.notes or run.notes),
        )
        try:
            self.models.add(model)
            self.session.commit()
            self.session.refresh(model)
            return ModelRegistrationResponse.model_validate(model)
        except Exception:
            self.session.rollback()
            destination.unlink(missing_ok=True)
            raise

    def set_pose_landmark_schema(
        self,
        model_id: str,
        payload: PoseLandmarkSchemaUpdateRequest,
    ) -> ModelRegistrationResponse:
        model = self._model(model_id)
        if model.task != "pose":
            raise ValidationError("Landmark schemas can only be assigned to pose models")

        expanded_labels = payload.expanded_labels
        metadata = dict(model.metadata_json or {})
        raw_shape = metadata.get("pose_keypoint_shape")
        expected_count: int | None = None
        if isinstance(raw_shape, list) and raw_shape and isinstance(raw_shape[0], int):
            expected_count = int(raw_shape[0])

        if expected_count is not None and len(expanded_labels) != expected_count:
            raise ValidationError(
                "Pose landmark schema defines "
                f"{len(expanded_labels)} landmarks but the checkpoint expects "
                f"{expected_count}"
            )

        groups = [{"name": group.name, "count": group.count} for group in payload.groups]
        schema_payload = {
            "schema_version": "pose-landmarks-0001",
            "groups": groups,
            "expanded_labels": expanded_labels,
            "keypoint_count": len(expanded_labels),
            "allows_repeated_labels": any(group.count > 1 for group in payload.groups),
        }
        content_hash = hashlib.sha256(
            json.dumps(
                schema_payload,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        native_definition = None
        schema_version = "pose-landmarks-0001"
        if model.provider_name == "reefpose":
            checkpoint_labels = metadata.get("pose_landmark_labels")
            if isinstance(checkpoint_labels, list):
                ordered = [str(item) for item in checkpoint_labels]
                # Group counts cannot represent interleaved repeated structures.
                # Require the group order and totals, then use the native slot order.
                expected = [{"name": n, "count": c} for n, c in Counter(ordered).items()]
                if expected != groups or (
                    ordered != expanded_labels
                    and not metadata.get("reefpose_anatomy_integrity_hash")
                ):
                    raise ValidationError(
                        "ReefPose landmark order cannot differ from the checkpoint anatomy"
                    )
                expanded_labels = ordered
                schema_payload["expanded_labels"] = ordered
            current_schema = metadata.get("pose_landmark_schema")
            legacy_hash = content_hash
            if metadata.get("reefpose_anatomy_integrity_hash"):
                if isinstance(current_schema, dict) and metadata.get(
                    "source_pose_schema_content_hash"
                ):
                    # A trained model already pins the original immutable project revision.
                    return ModelRegistrationResponse.model_validate(model)
                native_definition = checkpoint_definition(metadata)
                schema_version = ANATOMY_SCHEMA_VERSION
                schema_payload["schema_version"] = schema_version
                content_hash = canonical_json_sha256(native_definition)
            immutable_hash = metadata.get("source_pose_schema_content_hash")
            if immutable_hash is None and isinstance(current_schema, dict):
                immutable_hash = current_schema.get("content_hash")
                if (
                    native_definition is not None
                    and current_schema.get("schema_version") == "pose-landmarks-0001"
                    and immutable_hash == legacy_hash
                ):
                    # Explicit Save appends a verified revision. Prior tracks retain their binding.
                    immutable_hash = None
            if isinstance(immutable_hash, str) and immutable_hash != content_hash:
                raise ValidationError(
                    "ReefPose landmark schema cannot differ from the checkpoint anatomy"
                )

        binding = self.session.get(PoseModelSchemaBinding, model.id)
        if binding is None:
            schema = PoseLandmarkSchema(
                project_id=model.project_id,
                name=f"{model.display_name} pose landmarks",
            )
            self.session.add(schema)
            self.session.flush()
            schema_revision = PoseLandmarkSchemaRevision(
                schema_id=schema.id,
                revision=1,
                schema_version=schema_version,
                definition_json=native_definition,
                groups_json=groups,
                expanded_labels_json=expanded_labels,
                keypoint_count=len(expanded_labels),
                allows_repeated_labels=any(group.count > 1 for group in payload.groups),
                content_hash=content_hash,
            )
            self.session.add(schema_revision)
            self.session.flush()
            bound_revision = schema_revision
            binding = PoseModelSchemaBinding(
                model_id=model.id,
                schema_id=schema.id,
                schema_revision=1,
            )
            self.session.add(binding)
        else:
            existing_revision = self.session.scalar(
                select(PoseLandmarkSchemaRevision).where(
                    PoseLandmarkSchemaRevision.schema_id == binding.schema_id,
                    PoseLandmarkSchemaRevision.content_hash == content_hash,
                )
            )
            if existing_revision is None:
                next_revision = (
                    int(
                        self.session.scalar(
                            select(func.max(PoseLandmarkSchemaRevision.revision)).where(
                                PoseLandmarkSchemaRevision.schema_id == binding.schema_id
                            )
                        )
                        or 0
                    )
                    + 1
                )
                existing_revision = PoseLandmarkSchemaRevision(
                    schema_id=binding.schema_id,
                    revision=next_revision,
                    schema_version=schema_version,
                    definition_json=native_definition,
                    groups_json=groups,
                    expanded_labels_json=expanded_labels,
                    keypoint_count=len(expanded_labels),
                    allows_repeated_labels=any(group.count > 1 for group in payload.groups),
                    content_hash=content_hash,
                )
                self.session.add(existing_revision)
                self.session.flush()
            binding.schema_revision = existing_revision.revision
            bound_revision = existing_revision

        definition = definition_for_revision(bound_revision)
        metadata["pose_landmark_schema"] = {
            **schema_payload,
            "schema_id": binding.schema_id,
            "schema_revision": binding.schema_revision,
            "content_hash": content_hash,
            **({"definition": definition} if native_definition is not None else {}),
            "landmarks": list(definition.get("landmarks", [])),
            "edges": list(definition.get("edges", [])),
        }
        model.metadata_json = metadata
        self.session.commit()
        self.session.refresh(model)
        return ModelRegistrationResponse.model_validate(model)

    def create_inference_job(
        self,
        project_id: str,
        payload: InferenceJobCreateRequest,
    ) -> JobResponse:
        project = self._project(project_id)
        model = self._model(payload.model_id)
        compatible = model.project_id == project.id and (
            (model.purpose == "detector" and model.task in {"detect", "pose"})
            or (model.purpose == "segmenter" and model.task == "segment")
            or (
                model.purpose == SEMANTIC_MODEL_PURPOSE and model.task == SEMANTIC_SEGMENTATION_TASK
            )
        )
        if not compatible:
            raise ValidationError(
                "Inference jobs require a compatible detector, pose model, instance segmenter, "
                "or semantic segmenter from the same project"
            )
        require_image_inference_provider(model.provider_name, model.task)
        pinned: dict[str, Any] = {}
        if payload.tiling is not None:
            if model.provider_name != "ultralytics" or model.task != "detect":
                raise ValidationError("Rectangular tiling requires an Ultralytics detection model")
            if payload.runtime_selection_id is not None:
                raise ConflictError(
                    "The reviewed runtime selection specifies whole-image inference"
                )
        if payload.runtime_selection_id is not None:
            selection = ModelRuntimeService(self.session, self.settings).verify(
                project_id, payload.runtime_selection_id, model_id=model.id
            )
            pinned = pinned_job_settings(selection)
            for key in ("device", "confidence_threshold", "iou_threshold"):
                if key in payload.model_fields_set and getattr(payload, key) != pinned[key]:
                    raise ConflictError(
                        "The requested inference settings differ from the reviewed selection"
                    )
        images = self.images.list_by_ids(payload.image_ids)
        if len(images) != len(payload.image_ids):
            raise ValidationError("One or more requested images do not exist")
        if any(image.project_id != project_id for image in images):
            raise ValidationError("Inference images must belong to the same project as the model")
        if payload.source_pins is not None:
            from reefvision.services.inference_pins import verify_inference_pins

            verify_inference_pins(self.settings, model, images, payload.source_pins)
            pinned["source_pins"] = payload.source_pins.model_dump(mode="json")
        verified_registered_checkpoint(self.settings, model)
        adjusted = (
            adjusted_inference_binding(
                self.session,
                self.settings,
                project_id,
                payload.image_ids,
                payload.image_adjustment,
                model,
            )
            if payload.image_adjustment is not None
            else {}
        )
        job = Job(
            project_id=project_id,
            job_type="inference",
            status="queued",
            progress_total=len(images),
            request_json={
                "model_id": model.id,
                "model_task": model.task,
                "image_ids": [image.id for image in images],
                "device": payload.device,
                "confidence_threshold": (
                    payload.confidence_threshold
                    if payload.confidence_threshold is not None
                    else self.settings.inference_default_confidence
                ),
                "iou_threshold": (
                    payload.iou_threshold
                    if payload.iou_threshold is not None
                    else self.settings.inference_default_iou
                ),
                **pinned,
                **adjusted,
                **({"tiling": payload.tiling.model_dump()} if payload.tiling is not None else {}),
            },
        )
        self.session.add(job)
        self.session.commit()
        self.session.refresh(job)
        return JobResponse.model_validate(job)
