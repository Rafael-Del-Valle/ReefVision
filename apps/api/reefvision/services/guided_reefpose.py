"""Durable guided continuation from reviewed native pose truth to a researcher decision."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from reefvision.config import Settings
from reefvision.db.models import (
    Job,
    ModelRegistration,
    PoseActiveLearningRound,
    PoseTrainingDataset,
    Project,
    TrainingRun,
)
from reefvision.domain.errors import ConflictError, NotFoundError, ValidationError
from reefvision.schemas.guided_reefpose import (
    GuidedPoseDecisionRequest,
    GuidedPoseState,
    GuidedPoseTrainingRequest,
    PosePromotionCriteria,
)
from reefvision.schemas.models import RegisterModelFromRunRequest
from reefvision.schemas.pose_evaluation import PoseEvaluationComparisonCreateRequest
from reefvision.services.pose_evaluation_comparison import PoseEvaluationComparisonService
from reefvision.services.pose_holdouts import verify_guided_pose_holdouts
from reefvision.services.pose_promotion_gate import pose_promotion_gate
from reefvision.services.semantic_models import SemanticModelService
from reefvision.services.workflow_pose_sources import (
    resolve_frozen_pose_dataset,
    verify_pose_dataset_separation,
)
from reefvision.services.workflow_pose_training import create_pose_workflow_training_result
from reefvision.storage.datasets import canonical_json_sha256
from reefvision.storage.models import hash_model_file
from reefvision.storage.projects import resolve_managed_project_path


class GuidedReefPoseService:
    def __init__(self, session: Session, settings: Settings, round_id: str) -> None:
        self.session = session
        self.settings = settings
        round_ = session.get(PoseActiveLearningRound, round_id)
        if round_ is None:
            raise NotFoundError("Pose active learning round not found")
        self.round = round_

    def _lock(self) -> None:
        project = self.session.get(Project, self.round.project_id, with_for_update=True)
        if project is None:
            raise NotFoundError("Project not found")
        project.updated_at = datetime.now(UTC)
        self.session.flush()

    def _training(self) -> Job | None:
        return self.session.scalar(
            select(Job)
            .where(
                Job.project_id == self.round.project_id,
                Job.job_type == "training",
                Job.request_json["guided_reefpose"]["round_id"].as_string() == self.round.id,
            )
            .order_by(Job.created_at.desc(), Job.id.desc())
            .limit(1)
        )

    def _comparison(self) -> Job | None:
        return self.session.scalar(
            select(Job)
            .where(
                Job.project_id == self.round.project_id,
                Job.job_type == "pose_evaluation",
                Job.request_json["guided_round_id"].as_string() == self.round.id,
            )
            .order_by(Job.created_at.desc(), Job.id.desc())
            .limit(1)
        )

    def _decisions(self, dataset: PoseTrainingDataset) -> list[Job]:
        return list(
            self.session.scalars(
                select(Job)
                .where(
                    Job.project_id == self.round.project_id,
                    Job.job_type == "reefpose_model_decision",
                    Job.request_json["schema_hash"].as_string() == dataset.pose_schema_content_hash,
                    Job.request_json["schema_id"].as_string() == dataset.pose_schema_id,
                    Job.request_json["schema_revision"].as_integer()
                    == dataset.pose_schema_revision,
                )
                .order_by(Job.created_at, Job.id)
            )
        )

    def state(self) -> GuidedPoseState:
        snapshot = self.session.scalar(
            select(PoseTrainingDataset)
            .where(PoseTrainingDataset.source_round_id == self.round.id)
            .order_by(PoseTrainingDataset.created_at.desc(), PoseTrainingDataset.id)
            .limit(1)
        )
        job = self._training()
        config = (job.request_json.get("guided_reefpose") or {}) if job else {}
        run = self.session.get(TrainingRun, job.request_json["training_run_id"]) if job else None
        comparison = self._comparison()
        decisions = self._decisions(snapshot) if snapshot else []
        latest = (decisions[-1].result_json or {}) if decisions else {}
        gate = None
        if (
            comparison
            and comparison.status == "succeeded"
            and comparison.result_json
            and run
            and run.registered_model_id
        ):
            gate = pose_promotion_gate(
                comparison.result_json,
                run.registered_model_id,
                comparison.request_json.get("guided_incumbent_id") or None,
                PosePromotionCriteria.model_validate(config["promotion_criteria"]),
            )
        return GuidedPoseState(
            round_id=self.round.id,
            training_dataset_id=config.get("training_dataset_id")
            or (snapshot.id if snapshot else None),
            validation_dataset_id=config.get("validation_dataset_id"),
            evaluation_dataset_id=config.get("evaluation_dataset_id"),
            seed_model_id=config.get("seed_model_id"),
            training_job_id=job.id if job else None,
            training_run_id=run.id if run else None,
            training_status=job.status if job else None,
            candidate_model_id=run.registered_model_id if run else None,
            comparison_job_id=comparison.id if comparison else None,
            comparison_status=comparison.status if comparison else None,
            report=comparison.result_json
            if comparison and comparison.status == "succeeded"
            else None,
            active_model_id=latest.get("active_model_id"),
            promotion_gate=gate,
            decisions=[
                {
                    "id": item.id,
                    "created_at": item.created_at.isoformat(),
                    **item.request_json,
                    **(item.result_json or {}),
                }
                for item in decisions
                if item.request_json["round_id"] == self.round.id
            ],
        )

    def train(self, payload: GuidedPoseTrainingRequest) -> GuidedPoseState:
        self._lock()
        request = {"round_id": self.round.id, **payload.model_dump(mode="json")}
        existing = self._training()
        if existing is not None:
            saved = existing.request_json.get("guided_reefpose") or {}
            if any(saved.get(key) != value for key, value in request.items()):
                raise ConflictError("This round already pins a different training request")
            return self.state()
        datasets = {}
        for role in ("training", "validation", "evaluation"):
            dataset = resolve_frozen_pose_dataset(
                self.session,
                project_id=self.round.project_id,
                payload={"dataset_id": request[role + "_dataset_id"]},
                role=role,
            )
            if (
                dataset.item_count < 1
                or canonical_json_sha256(dataset.manifest_json) != dataset.manifest_sha256
            ):
                raise ValidationError(f"Frozen {role} truth is empty or its manifest changed")
            origin = self.session.get(PoseActiveLearningRound, dataset.source_round_id)
            manifest = origin.selection_manifest_json if origin else {}
            if (
                manifest.get("schema_version") == "first-manual-pose-review-0001"
                and manifest.get("role") != role
            ):
                raise ValidationError(
                    f"This frozen manual cohort is reserved for {manifest.get('role')}, not {role}"
                )
            datasets[role] = dataset
        training = datasets["training"]
        if training.source_round_id != self.round.id:
            raise ValidationError("Training truth must come from this reviewed round")
        for reserved in ("validation", "evaluation"):
            verify_pose_dataset_separation(self.session, training, datasets[reserved])
        verify_guided_pose_holdouts(self.session, self.settings, self.round.project_id, datasets)
        request["dataset_manifest_sha256"] = {
            role: dataset.manifest_sha256 for role, dataset in datasets.items()
        }
        create_pose_workflow_training_result(
            self.session,
            self.settings,
            project_id=self.round.project_id,
            dataset_payload={
                "dataset_id": training.id,
                "manifest_sha256": training.manifest_sha256,
            },
            validation_dataset_payload={
                "dataset_id": datasets["validation"].id,
                "manifest_sha256": datasets["validation"].manifest_sha256,
            },
            initial_model_payload={"model_id": payload.seed_model_id}
            if payload.seed_model_id
            else None,
            parameters={
                "provider_id": "reefpose",
                "architecture": "reefpose-s",
                "device": payload.device,
                "run_name": self.round.name,
                "random_seed": payload.random_seed,
                "training_config": payload.training_config,
            },
            guided_request=request,
        )
        return self.state()

    def compare(self) -> GuidedPoseState:
        self._lock()
        state = self.state()
        if state.comparison_job_id:
            return state
        if (
            state.training_status != "succeeded"
            or not state.training_run_id
            or not state.evaluation_dataset_id
        ):
            raise ValidationError("Complete native training before comparing its candidate")
        job = self._training()
        assert job is not None
        pins = job.request_json["guided_reefpose"]["dataset_manifest_sha256"]
        resolve_frozen_pose_dataset(
            self.session,
            project_id=self.round.project_id,
            payload={
                "dataset_id": state.evaluation_dataset_id,
                "manifest_sha256": pins["evaluation"],
            },
            role="evaluation",
        )
        candidate = SemanticModelService(self.session, self.settings).register_model_from_run(
            self.round.project_id,
            RegisterModelFromRunRequest(training_run_id=state.training_run_id),
        )
        self._lock()
        state = self.state()
        if state.comparison_job_id:
            return state
        models = list(
            dict.fromkeys(
                m for m in (candidate.id, state.active_model_id, state.seed_model_id) if m
            )
        )
        job = self._training()
        assert job is not None and state.evaluation_dataset_id is not None
        PoseEvaluationComparisonService(self.session, self.settings).submit(
            self.round.project_id,
            PoseEvaluationComparisonCreateRequest(
                model_ids=models,
                evaluation_dataset_id=state.evaluation_dataset_id,
                device=job.request_json["guided_reefpose"]["device"],
                instance_mode=job.request_json["guided_reefpose"]["evaluation_instance_mode"],
            ),
            submission_context={
                "guided_round_id": self.round.id,
                "guided_incumbent_id": state.active_model_id or "",
            },
        )
        return self.state()

    def _checked_model(self, model_id: str, digest: str) -> ModelRegistration:
        model = self.session.get(ModelRegistration, model_id)
        if (
            not model
            or model.project_id != self.round.project_id
            or model.provider_name != "reefpose"
            or model.task != "pose"
        ):
            raise ValidationError("Registered native pose model is unavailable")
        path = resolve_managed_project_path(self.settings, model.managed_path)
        if (
            model.sha256 != digest
            or not path.is_file()
            or hash_model_file(path) != (digest, model.file_size_bytes)
        ):
            raise ValidationError("Registered native pose checkpoint changed since comparison")
        return model

    def decide(self, payload: GuidedPoseDecisionRequest) -> GuidedPoseState:
        self._lock()
        state = self.state()
        comparison = self._comparison()
        if state.active_model_id != payload.expected_active_model_id:
            raise ConflictError("The active pose model changed. Refresh before deciding")
        if (
            comparison is None
            or not state.report
            or not state.candidate_model_id
            or not state.training_dataset_id
        ):
            raise ValidationError("A completed native holdout comparison is required")
        report = dict(state.report)
        report_sha = report.pop("report_sha256", None)
        if (
            canonical_json_sha256(report) != report_sha
            or report.get("evaluation_dataset_id") != state.evaluation_dataset_id
        ):
            raise ValidationError("The immutable holdout comparison report changed")
        rows = {row["model_id"]: row for row in report["models"]}
        candidate_id = state.candidate_model_id
        active = state.active_model_id
        if payload.action == "rollback":
            if (
                not state.decisions
                or state.decisions[-1]["action"] != "activate"
                or candidate_id != active
            ):
                raise ConflictError(
                    "Only the current activation from this round can be rolled back"
                )
            activation = state.decisions[-1]
            dataset = self.session.get(PoseTrainingDataset, state.training_dataset_id)
            assert dataset is not None
            later = self._decisions(dataset)
            changes = [d for d in later if d.request_json["action"] != "retain"]
            if changes[-1].id != activation["id"]:
                raise ConflictError("A later pose decision superseded this activation")
            active = activation["previous_model_id"]
            if active:
                self._checked_model(active, rows[active]["checkpoint_sha256"])
        else:
            if state.decisions:
                raise ConflictError("This pose round already has a researcher decision")
            if (comparison.request_json["guided_incumbent_id"] or None) != active:
                raise ConflictError("The active pose model changed since comparison")
            if payload.action == "activate":
                if not state.promotion_gate or not state.promotion_gate["eligible"]:
                    blockers = (state.promotion_gate or {}).get("blockers") or ["No valid evidence"]
                    raise ValidationError(
                        "Native pose promotion gate failed: " + "; ".join(blockers)
                    )
                if candidate_id == active:
                    raise ConflictError("The candidate is already active")
                if report["exclusions"] or set(comparison.request_json["model_ids"]) != rows.keys():
                    raise ValidationError("The holdout did not evaluate every requested model")
                for row in rows.values():
                    self._checked_model(row["model_id"], row["checkpoint_sha256"])
                    if (
                        not row["metrics"].get("matched_visible_count")
                        or row["metrics"].get("mean_euclidean_error") is None
                    ):
                        raise ValidationError(
                            "Visible held-out reference and matched localization "
                            "evidence are required"
                        )
                active = candidate_id
        dataset = self.session.get(PoseTrainingDataset, state.training_dataset_id)
        assert dataset is not None
        self.session.add(
            Job(
                project_id=self.round.project_id,
                job_type="reefpose_model_decision",
                status="succeeded",
                request_json={
                    **payload.model_dump(mode="json"),
                    "round_id": self.round.id,
                    "schema_hash": dataset.pose_schema_content_hash,
                    "schema_id": dataset.pose_schema_id,
                    "schema_revision": dataset.pose_schema_revision,
                    "candidate_model_id": candidate_id,
                    "comparison_job_id": comparison.id,
                    "report_sha256": report_sha,
                    "promotion_gate": state.promotion_gate,
                },
                result_json={"previous_model_id": state.active_model_id, "active_model_id": active},
                completed_at=datetime.now(UTC),
            )
        )
        self.session.commit()
        return self.state()
