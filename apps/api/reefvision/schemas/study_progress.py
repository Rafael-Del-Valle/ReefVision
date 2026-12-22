"""Saved evidence for the guided research workflow."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

StudyTask = Literal["detect", "segment", "pose"]
StudyIntent = Literal["train", "improve", "import"]


class StudyPreferences(BaseModel):
    task: StudyTask
    intent: StudyIntent
    dataset_id: UUID | None = None
    model_id: UUID | None = None


class StudyProgress(BaseModel):
    media_count: int = 0
    label_count: int = 0
    schema_count: int = 0
    model_schema_confirmed: bool = False
    reviewed_count: int = 0
    positive_count: int = 0
    reviewed_groups: int = 0
    incumbent_id: str | None = None
    candidate_id: str | None = None
    round_training_draft_id: str | None = None
    round_dataset_id: str | None = None
    qc_status: str | None = None
    findings: int = 0
    dataset_id: str | None = None
    dataset_name: str | None = None
    split_counts: dict[str, int] = Field(default_factory=dict)
    train_run_id: str | None = None
    train_name: str | None = None
    train_status: str | None = None
    model_id: str | None = None
    model_name: str | None = None
    evaluation_id: str | None = None
    evaluation_status: str | None = None
    inference_id: str | None = None
    inference_status: str | None = None
    inference_training_dataset_id: str | None = None
    round_id: str | None = None
    round_status: str | None = None
