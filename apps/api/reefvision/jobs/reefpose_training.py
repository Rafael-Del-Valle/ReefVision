"""Native ReefPose-S training from immutable ReefVision pose truth."""

from __future__ import annotations

import shutil
import tempfile
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import torch
from sqlalchemy.orm import Session, sessionmaker
from torch.utils.data import DataLoader

from reefvision.config import Settings
from reefvision.db.models import (
    Job,
    ModelRegistration,
    PoseModelSchemaBinding,
    PoseTrainingDataset,
    Project,
    TrainingRun,
)
from reefvision.domain.errors import ValidationError
from reefvision.jobs.training import _complete_training_run, _relative_to_data_dir
from reefvision.ml.reefpose.checkpoints import load_checkpoint
from reefvision.ml.reefpose.data import ReefPoseDataset, load_reefvision_pose_export
from reefvision.ml.reefpose.errors import ReefPoseCancelledError
from reefvision.ml.reefpose.model import ReefPoseConfig, ReefPoseS
from reefvision.ml.reefpose.schema import AnatomySchema
from reefvision.ml.reefpose.training import (
    ReefPoseTrainer,
    ReefPoseTrainingConfig,
    ReefPoseTrainingResult,
)
from reefvision.repositories.jobs import JobRepository
from reefvision.services.pose_training_exports import (
    PoseTrainingExportService,
    verify_pose_export_frame_separation,
)
from reefvision.services.project_exchange_pose_training import checkpoint_schema_matches
from reefvision.services.workflow_pose_sources import verify_pose_dataset_separation
from reefvision.storage.datasets import canonical_json_sha256
from reefvision.storage.models import hash_model_file
from reefvision.storage.projects import filesystem_io_path, resolve_managed_project_path
from reefvision.storage.training_resume import capture_checkpoints, retire_previous_pair


def _dataset_for_run(
    session: Session,
    *,
    run: TrainingRun,
    dataset_id: str,
    role: str,
) -> PoseTrainingDataset:
    dataset = session.get(PoseTrainingDataset, dataset_id)
    if dataset is None or dataset.project_id != run.project_id:
        raise ValidationError(f"Pose {role} dataset is unavailable")
    if dataset.status != "complete":
        raise ValidationError(f"Pose {role} dataset must remain complete")
    manifest = dict(run.artifact_manifest_json or {})
    split_manifest = dict(manifest.get("pose_split_manifest") or {})
    expected_split_sha = manifest.get("pose_split_manifest_sha256")
    if expected_split_sha and canonical_json_sha256(split_manifest) != expected_split_sha:
        raise ValidationError("Pose split snapshot integrity changed before execution")
    expected_id = split_manifest.get(f"{role}_dataset_id")
    expected_sha = split_manifest.get(f"{role}_dataset_manifest_sha256")
    if expected_id is None:
        expected_id = manifest.get(f"pose_{role}_dataset_id")
    if expected_sha is None:
        expected_sha = manifest.get(f"pose_{role}_dataset_manifest_sha256")
    if expected_id is not None and expected_id != dataset.id:
        raise ValidationError(f"Pose {role} dataset identity changed before execution")
    if role == "training" and dataset.manifest_sha256 != run.dataset_manifest_sha256:
        raise ValidationError("Pose training dataset manifest changed before execution")
    if expected_sha is not None and expected_sha != dataset.manifest_sha256:
        raise ValidationError(f"Pose {role} dataset manifest changed before execution")
    if (
        dataset.pose_schema_id != manifest.get("pose_schema_id")
        or dataset.pose_schema_revision != manifest.get("pose_schema_revision")
        or dataset.pose_schema_content_hash != manifest.get("pose_schema_content_hash")
    ):
        raise ValidationError(f"Pose {role} landmark schema changed before execution")
    return dataset


def _validate_bundle(bundle: Any, dataset: PoseTrainingDataset, *, role: str) -> None:
    if bundle.dataset_manifest_sha256 != dataset.manifest_sha256:
        raise ValidationError(f"Pose {role} export dataset checksum does not match frozen truth")
    if bundle.source_schema_content_hash != dataset.pose_schema_content_hash:
        raise ValidationError(f"Pose {role} export landmark schema does not match frozen truth")


def _is_transferred_seed_anatomy(
    session: Session,
    model: ModelRegistration,
    original: AnatomySchema,
    destination: AnatomySchema,
) -> bool:
    """Validate the only identity change permitted for fresh training from an imported seed."""
    if replace(original, schema_id=destination.schema_id) != destination:
        return False
    binding = session.get(PoseModelSchemaBinding, model.id)
    if binding is None or (binding.schema_id, binding.schema_revision) != (
        destination.schema_id,
        destination.revision,
    ):
        return False

    metadata = model.metadata_json or {}
    source_id = metadata.get("source_training_run_id")
    if metadata.get("registered_from") != "training_run" or not isinstance(source_id, str):
        return False
    source = session.get(TrainingRun, source_id)
    if (
        source is None
        or source.project_id != model.project_id
        or source.task != "pose"
        or source.provider_id != "reefpose"
        or source.status != "completed"
        or source.registered_model_id != model.id
        or not source.result_checkpoint_path
    ):
        return False
    worker = source.artifact_manifest_json or {}
    legacy_digest = (
        "last_checkpoint_sha256"
        if Path(source.result_checkpoint_path).name == "last.pt"
        else "best_checkpoint_sha256"
    )
    if (
        worker.get("result_checkpoint_sha256", worker.get(legacy_digest)) != model.sha256
        or worker.get("pose_schema_id") != destination.schema_id
        or worker.get("pose_schema_revision") != destination.revision
    ):
        return False

    return checkpoint_schema_matches(session, source, original.schema_id, destination.schema_id)


def _metrics_history(rows: list[dict[str, float]]) -> dict[str, list[float | int]]:
    history: dict[str, list[float | int]] = {"epoch": []}
    for index, row in enumerate(rows, start=1):
        history["epoch"].append(index)
        for key, value in row.items():
            history.setdefault(key, []).append(float(value))
    return history


def _history_rows(history: dict[str, list[float | int]]) -> list[dict[str, float | int]]:
    epochs = list(history.get("epoch") or [])
    rows: list[dict[str, float | int]] = []
    for index, epoch in enumerate(epochs):
        row: dict[str, float | int] = {"epoch": epoch}
        for key, values in history.items():
            if key != "epoch" and index < len(values):
                row[key] = values[index]
        rows.append(row)
    return rows


def _record_interrupted_checkpoint(
    settings: Settings,
    run: TrainingRun,
    work_output_dir: Path,
    managed_output_dir: Path,
) -> None:
    snapshot = capture_checkpoints(settings, work_output_dir, managed_output_dir)
    if snapshot:
        run.artifact_manifest_json = {
            **dict(run.artifact_manifest_json or {}),
            **snapshot,
        }


def process_reefpose_training_job(
    settings: Settings,
    factory: sessionmaker[Session],
    job_id: str,
) -> bool:
    """Run one native ReefPose training child job."""

    run_id: str | None = None
    output_dir: Path | None = None
    managed_output_dir: Path | None = None
    extraction_root: Path | None = None
    work_root: Path | None = None
    try:
        with factory() as session:
            job = JobRepository(session).get_for_update(job_id)
            if job is None or job.job_type != "training" or job.status != "queued":
                return False
            run_id = str(job.request_json.get("training_run_id") or "")
            run = session.get(TrainingRun, run_id)
            if run is None:
                job.status = "failed"
                job.error_message = "Pose training run is missing"
                job.completed_at = datetime.now(UTC)
                session.commit()
                return False
            if run.task != "pose" or run.provider_id != "reefpose":
                raise ValidationError(
                    "Native ReefPose trainer requires provider=reefpose and task=pose"
                )
            run.status = run.stage = "preflight"
            run.started_at = run.started_at or datetime.now(UTC)
            run.completed_at = None
            run.error_message = None
            job.status = "running"
            job.started_at = job.started_at or datetime.now(UTC)
            job.completed_at = None
            job.error_message = None
            job.result_json = {"stage": "preflight", "task": "pose", "provider_id": "reefpose"}
            session.commit()

        with factory() as session:
            job = session.get(Job, job_id)
            run = session.get(TrainingRun, run_id)
            if job is None or run is None:
                raise RuntimeError("ReefPose training run or job disappeared")
            project = session.get(Project, run.project_id)
            if project is None:
                raise ValidationError("Pose training project is unavailable")
            training_id = str(job.request_json.get("pose_training_dataset_id") or "")
            validation_id = str(job.request_json.get("pose_validation_dataset_id") or "") or None
            training_dataset = _dataset_for_run(
                session, run=run, dataset_id=training_id, role="training"
            )
            validation_dataset = (
                _dataset_for_run(session, run=run, dataset_id=validation_id, role="validation")
                if validation_id
                else None
            )
            if validation_dataset is not None:
                verify_pose_dataset_separation(session, training_dataset, validation_dataset)
            from reefvision.services.pose_holdouts import protect_existing_guided_holdouts

            partitions = {"training": training_dataset}
            if validation_dataset is not None:
                partitions["validation"] = validation_dataset
            protect_existing_guided_holdouts(session, settings, project.id, partitions)

            run.status = run.stage = "preparing_dataset"
            job.result_json = {
                "stage": "preparing_dataset",
                "task": "pose",
                "provider_id": "reefpose",
            }
            session.commit()

            exporter = PoseTrainingExportService(session, settings)
            training_export = exporter.export(training_dataset.id, "ultralytics_pose")
            validation_export = None
            frame_separation = None
            if validation_dataset is not None:
                validation_export = exporter.export(validation_dataset.id, "ultralytics_pose")
                frame_separation = verify_pose_export_frame_separation(
                    training_export.content, validation_export.content
                )

            base_relative = f"{project.storage_root}/training/{run.id}/reefpose"
            native_root = resolve_managed_project_path(settings, base_relative)
            manifest = dict(run.artifact_manifest_json or {})
            resume_relative = str(manifest.get("resume_checkpoint_path") or "") or None
            if resume_relative is None:
                shutil.rmtree(filesystem_io_path(native_root), ignore_errors=True)
            filesystem_io_path(native_root).mkdir(parents=True, exist_ok=True)
            managed_output_dir = native_root / "checkpoints"
            filesystem_io_path(managed_output_dir).mkdir(parents=True, exist_ok=True)
            work_root = Path(tempfile.mkdtemp(prefix="reefpose-run-"))
            output_dir = work_root / "checkpoints"
            output_dir.mkdir(parents=True, exist_ok=True)
            export_root = filesystem_io_path(native_root / "exports")
            shutil.rmtree(export_root, ignore_errors=True)
            export_root.mkdir(parents=True, exist_ok=True)
            extraction_root = Path(tempfile.mkdtemp(prefix="reefpose-dataset-"))

            training_archive = export_root / "training.zip"
            training_archive.write_bytes(training_export.content)
            training_bundle = load_reefvision_pose_export(
                training_archive, extraction_root / "training"
            )
            _validate_bundle(training_bundle, training_dataset, role="training")

            validation_bundle = None
            if validation_export is not None and validation_dataset is not None:
                validation_archive = export_root / "validation.zip"
                validation_archive.write_bytes(validation_export.content)
                validation_bundle = load_reefvision_pose_export(
                    validation_archive, extraction_root / "validation"
                )
                _validate_bundle(validation_bundle, validation_dataset, role="validation")
                if validation_bundle.schema.integrity_hash != training_bundle.schema.integrity_hash:
                    raise ValidationError("Pose validation anatomy differs from training anatomy")

            configuration = dict(run.training_config_json or {})
            training_data = ReefPoseDataset(
                training_bundle.records,
                training_bundle.schema,
                input_height=int(configuration["input_height"]),
                input_width=int(configuration["input_width"]),
                heatmap_sigma=float(configuration["heatmap_sigma"]),
            )
            validation_data = (
                ReefPoseDataset(
                    validation_bundle.records,
                    validation_bundle.schema,
                    input_height=int(configuration["input_height"]),
                    input_width=int(configuration["input_width"]),
                    heatmap_sigma=float(configuration["heatmap_sigma"]),
                )
                if validation_bundle is not None
                else None
            )
            effective_seed = 1337 if run.random_seed is None else run.random_seed
            generator = torch.Generator().manual_seed(effective_seed)
            training_loader = DataLoader(
                training_data,
                batch_size=int(configuration["batch"]),
                shuffle=True,
                num_workers=int(configuration["workers"]),
                generator=generator,
            )
            validation_loader = (
                DataLoader(
                    validation_data,
                    batch_size=int(configuration["batch"]),
                    shuffle=False,
                    num_workers=int(configuration["workers"]),
                )
                if validation_data is not None
                else None
            )

            resume_from = (
                resolve_managed_project_path(settings, resume_relative)
                if resume_relative is not None
                else None
            )
            registered_seed: Path | None = None
            seed_model: ModelRegistration | None = None
            if resume_from is None and run.initial_checkpoint_model_id:
                from reefvision.services.workflow_pose_training import _seed_pose_model

                seed_model = _seed_pose_model(
                    session,
                    settings,
                    project_id=run.project_id,
                    payload={"model_id": run.initial_checkpoint_model_id},
                    dataset=training_dataset,
                    provider_id="reefpose",
                )
                registered_seed = resolve_managed_project_path(settings, seed_model.managed_path)

            checkpoint_source = resume_from or registered_seed
            resume_state = None
            if checkpoint_source is not None:
                checkpoint_source = filesystem_io_path(checkpoint_source)
                short_resume = output_dir / (
                    "resume-input.pt" if resume_from is not None else "seed-input.pt"
                )
                shutil.copy2(checkpoint_source, short_resume)
                if (
                    resume_from is not None
                    and manifest.get("resume_checkpoint_sha256")
                    and hash_model_file(short_resume)[0] != manifest["resume_checkpoint_sha256"]
                ):
                    raise ValidationError("The resume checkpoint checksum changed before execution")
                source_best = checkpoint_source.with_name("best.pt")
                if (
                    resume_from is not None
                    and source_best.is_file()
                    and source_best != checkpoint_source
                ):
                    shutil.copy2(source_best, output_dir / "best.pt")
                    if (
                        manifest.get("resume_best_checkpoint_sha256")
                        and hash_model_file(output_dir / "best.pt")[0]
                        != manifest["resume_best_checkpoint_sha256"]
                    ):
                        raise ValidationError(
                            "The best checkpoint checksum changed before execution"
                        )
                elif resume_from is not None and manifest.get("resume_best_checkpoint_sha256"):
                    raise ValidationError("The previously saved best checkpoint is missing")
                if seed_model is None:
                    state = load_checkpoint(
                        short_resume,
                        device="cpu",
                        expected_schema_hash=training_bundle.schema.integrity_hash,
                    )
                else:
                    seed_digest, _ = hash_model_file(short_resume)
                    if seed_digest != seed_model.sha256 or run.resolved_model_checksum not in (
                        None,
                        seed_digest,
                    ):
                        raise ValidationError("Pose retraining seed checkpoint checksum changed")
                    state = load_checkpoint(short_resume, device="cpu")
                    if state.schema != training_bundle.schema and not _is_transferred_seed_anatomy(
                        session, seed_model, state.schema, training_bundle.schema
                    ):
                        raise ValidationError("Checkpoint anatomy differs from the expected schema")
                model = state.model
                if resume_from is not None:
                    resume_from = short_resume
                    resume_state = state
                    # The checkpoint can survive a stop between the native epoch write and
                    # the database progress commit. Recover that measured epoch exactly once.
                    completed_epoch = state.epoch + 1
                    history = {
                        key: list(values)
                        for key, values in (run.metrics_history_json or {}).items()
                    }
                    if completed_epoch > 0 and completed_epoch not in history.get("epoch", []):
                        history.setdefault("epoch", []).append(completed_epoch)
                        for key, value in state.metrics.items():
                            if key != "epoch":
                                history.setdefault(key, []).append(float(value))
                        run.metrics_history_json = history
                        run.progress_epoch = completed_epoch
                expected = ReefPoseConfig(
                    num_keypoints=training_bundle.schema.keypoint_count,
                    input_height=int(configuration["input_height"]),
                    input_width=int(configuration["input_width"]),
                    base_channels=int(configuration["base_channels"]),
                    fpn_channels=configuration["fpn_channels"],
                )
                if model.config != expected:
                    raise ValidationError("ReefPose resume checkpoint model configuration changed")
            else:
                torch.manual_seed(effective_seed)
                model = ReefPoseS(
                    ReefPoseConfig(
                        num_keypoints=training_bundle.schema.keypoint_count,
                        input_height=int(configuration["input_height"]),
                        input_width=int(configuration["input_width"]),
                        base_channels=int(configuration["base_channels"]),
                        fpn_channels=configuration["fpn_channels"],
                    )
                )

            trainer = ReefPoseTrainer(
                model,
                training_bundle.schema,
                ReefPoseTrainingConfig(
                    epochs=int(configuration["epochs"]),
                    learning_rate=float(configuration["learning_rate"]),
                    weight_decay=float(configuration["weight_decay"]),
                    device=run.device,
                    amp=run.precision == "amp",
                    seed=effective_seed,
                    output_dir=output_dir,
                    gradient_clip_norm=configuration["gradient_clip_norm"],
                    deterministic=bool(configuration["deterministic"]),
                ),
            )
            managed_log = filesystem_io_path(managed_output_dir / "training.jsonl")
            if resume_from is not None and managed_log.is_file():
                shutil.copy2(managed_log, trainer.log_path)
            run.status = run.stage = "training"
            run.logs_path = _relative_to_data_dir(settings, managed_output_dir / "training.jsonl")
            run.artifact_manifest_json = {
                **dict(run.artifact_manifest_json or {}),
                "initialization_mode": (
                    "registered_model" if run.initial_checkpoint_model_id else "random"
                ),
                "effective_precision": "amp" if trainer.amp_enabled else "fp32",
                "pretrained": False,
                "task": "pose",
                "provider_id": "reefpose",
                "dataset_format": "ultralytics_pose",
                "pose_training_dataset_manifest_sha256": training_dataset.manifest_sha256,
                "pose_validation_dataset_manifest_sha256": (
                    validation_dataset.manifest_sha256 if validation_dataset is not None else None
                ),
                "training_export_bundle_sha256": training_export.bundle_sha256,
                "frame_content_separation": frame_separation,
                "validation_export_bundle_sha256": (
                    validation_export.bundle_sha256 if validation_export is not None else None
                ),
                "validation_mode": (
                    "separate_frozen_pose_dataset" if validation_dataset is not None else "none"
                ),
                "dataset_materialization": "temporary_verified_extraction",
                "reproducibility": dict(trainer.reproducibility),
            }
            job.result_json = {
                "stage": "training",
                "task": "pose",
                "provider_id": "reefpose",
            }
            session.commit()

        def cancellation_check() -> bool:
            with factory() as callback_session:
                callback_job = callback_session.get(Job, job_id)
                return callback_job is None or callback_job.status == "cancel_requested"

        def report_epoch(epoch: int, total: int, metrics: dict[str, float]) -> None:
            with factory() as callback_session:
                callback_run = callback_session.get(TrainingRun, run_id)
                callback_job = callback_session.get(Job, job_id)
                if callback_run is None or callback_job is None:
                    raise RuntimeError("ReefPose progress target disappeared")
                if output_dir is None or managed_output_dir is None:
                    raise RuntimeError("ReefPose recovery output is unavailable")
                previous = (callback_run.artifact_manifest_json or {}).get("resume_checkpoint_path")
                _record_interrupted_checkpoint(
                    settings, callback_run, output_dir, managed_output_dir
                )
                history = {
                    key: list(values)
                    for key, values in dict(callback_run.metrics_history_json or {}).items()
                }
                history.setdefault("epoch", []).append(epoch)
                for key, value in metrics.items():
                    history.setdefault(key, []).append(float(value))
                callback_run.metrics_json = dict(metrics)
                callback_run.metrics_history_json = history
                callback_run.progress_epoch = epoch
                callback_run.progress_total_epochs = total
                callback_job.progress_current = epoch
                callback_job.progress_total = total
                callback_job.result_json = {
                    "stage": "training",
                    "task": "pose",
                    "provider_id": "reefpose",
                    "metrics": dict(metrics),
                }
                callback_session.commit()
                current = callback_run.artifact_manifest_json.get("resume_checkpoint_path")
                retire_previous_pair(settings, managed_output_dir, previous, current)

        configured_epochs = int(configuration["epochs"])
        if resume_state is not None and resume_state.epoch + 1 >= configured_epochs:
            completed_last = output_dir / "last.pt"
            if resume_from is None:
                raise RuntimeError("Completed ReefPose resume checkpoint is unavailable")
            if resume_from.resolve() != completed_last.resolve():
                shutil.copy2(resume_from, completed_last)
            completed_best = output_dir / "best.pt"
            if not completed_best.is_file():
                shutil.copy2(resume_from, completed_best)
            result = ReefPoseTrainingResult(
                completed_epochs=configured_epochs,
                global_step=resume_state.global_step,
                last_checkpoint=completed_last,
                best_checkpoint=completed_best,
                metrics_history=[dict(resume_state.metrics)],
            )
        else:
            result = trainer.fit(
                training_loader,
                validation_batches=validation_loader,
                cancellation_check=cancellation_check,
                resume_from=resume_from,
                epoch_callback=report_epoch,
            )

        with factory() as session:
            run = session.get(TrainingRun, run_id)
            job = session.get(Job, job_id)
            if run is None or job is None:
                raise RuntimeError("ReefPose training run disappeared after execution")
            if job.status == "cancel_requested":
                raise ReefPoseCancelledError("ReefPose training was cancelled")
            if managed_output_dir is None:
                raise RuntimeError("ReefPose managed checkpoint directory is unavailable")
            managed_best = managed_output_dir / "best.pt"
            managed_last = managed_output_dir / "last.pt"
            shutil.copy2(result.best_checkpoint, filesystem_io_path(managed_best))
            shutil.copy2(result.last_checkpoint, filesystem_io_path(managed_last))
            if trainer.log_path.is_file():
                shutil.copy2(
                    trainer.log_path, filesystem_io_path(managed_output_dir / "training.jsonl")
                )
            best_relative = _relative_to_data_dir(settings, managed_best)
            last_relative = _relative_to_data_dir(settings, managed_last)
            best_sha256, best_size = hash_model_file(managed_best)
            run.result_checkpoint_path = best_relative
            run.metrics_json = dict(result.metrics_history[-1])
            persisted_history = dict(run.metrics_history_json or {})
            if not persisted_history.get("epoch"):
                persisted_history = _metrics_history(result.metrics_history)
            run.metrics_history_json = persisted_history
            run.progress_epoch = result.completed_epochs
            run.progress_total_epochs = int(run.training_config_json["epochs"])
            run.artifact_manifest_json = {
                **dict(run.artifact_manifest_json or {}),
                "best_checkpoint_path": best_relative,
                "best_checkpoint_sha256": best_sha256,
                "result_checkpoint_sha256": best_sha256,
                "best_checkpoint_size_bytes": best_size,
                "last_checkpoint_path": last_relative,
                "native_results_rows": _history_rows(persisted_history),
                "artifacts": [
                    {
                        "name": "best.pt",
                        "category": "checkpoint",
                        "relative_path": best_relative,
                        "sha256": best_sha256,
                    },
                    {
                        "name": "last.pt",
                        "category": "checkpoint",
                        "relative_path": last_relative,
                    },
                ],
            }
            _complete_training_run(session, run, job)
            session.commit()
        if extraction_root is not None:
            shutil.rmtree(extraction_root, ignore_errors=True)
        if work_root is not None:
            shutil.rmtree(work_root, ignore_errors=True)
        return True
    except ReefPoseCancelledError as exc:
        message = str(exc)
        with factory() as session:
            job = session.get(Job, job_id)
            run = session.get(TrainingRun, run_id) if run_id else None
            now = datetime.now(UTC)
            if run is not None:
                if output_dir is not None and managed_output_dir is not None:
                    try:
                        _record_interrupted_checkpoint(
                            settings, run, output_dir, managed_output_dir
                        )
                        log_path = output_dir / "training.jsonl"
                        if log_path.is_file():
                            shutil.copy2(
                                log_path, filesystem_io_path(managed_output_dir / "training.jsonl")
                            )
                    except OSError as storage_error:
                        message += f". Saving recovery files failed: {storage_error}"
                run.result_checkpoint_path = None
                run.status = run.stage = "cancelled"
                run.error_message = message
                run.completed_at = now
            if job is not None:
                job.status = "cancelled"
                job.error_message = message
                job.completed_at = now
                job.result_json = {**dict(job.result_json or {}), "stage": "cancelled"}
            session.commit()
        if extraction_root is not None:
            shutil.rmtree(extraction_root, ignore_errors=True)
        if work_root is not None:
            shutil.rmtree(work_root, ignore_errors=True)
        return True
    except Exception as exc:
        with factory() as session:
            job = session.get(Job, job_id)
            run = session.get(TrainingRun, run_id) if run_id else None
            now = datetime.now(UTC)
            if run is not None:
                if output_dir is not None and managed_output_dir is not None:
                    with suppress(Exception):
                        _record_interrupted_checkpoint(
                            settings, run, output_dir, managed_output_dir
                        )
                        log_path = output_dir / "training.jsonl"
                        if log_path.is_file():
                            shutil.copy2(
                                log_path, filesystem_io_path(managed_output_dir / "training.jsonl")
                            )
                run.result_checkpoint_path = None
                run.status = run.stage = "failed"
                run.error_message = str(exc)
                run.completed_at = now
            if job is not None:
                job.status = "failed"
                job.error_message = str(exc)
                job.completed_at = now
                job.result_json = {**dict(job.result_json or {}), "stage": "failed"}
            session.commit()
        if extraction_root is not None:
            shutil.rmtree(extraction_root, ignore_errors=True)
        if work_root is not None:
            shutil.rmtree(work_root, ignore_errors=True)
        return False
