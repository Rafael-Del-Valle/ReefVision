"""Identify unverifiable exposure inherited through registered warm-start checkpoints."""

from sqlalchemy.orm import Session

from reefvision.db.models import ModelRegistration, TrainingRun

EXTERNAL_EXPOSURE_WARNING = (
    "Prior external training exposure is unknown. These validation scores are diagnostic. "
    "Independent validation is unverified and promotion is blocked."
)


def unknown_training_exposure(session: Session, model: ModelRegistration | None) -> bool:
    visited = set()
    while model is not None and model.id not in visited:
        visited.add(model.id)
        run_id = (model.metadata_json or {}).get("source_training_run_id")
        if not isinstance(run_id, str):
            return True
        run = session.get(TrainingRun, run_id)
        if not run or run.project_id != model.project_id or run.task != model.task:
            return True
        if run.initial_checkpoint_source != "registered_model":
            return False
        model = (
            session.get(ModelRegistration, run.initial_checkpoint_model_id)
            if run.initial_checkpoint_model_id
            else None
        )
    return True
