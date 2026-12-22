"""Typed active-learning round contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ActiveLearningStrategy = Literal[
    "hybrid", "uncertainty", "group_diversity", "rare_class", "quality"
]


class GuidedRoundContext(BaseModel):
    task: Literal["detect", "segment"]
    training_parent_version_id: str = Field(min_length=1, max_length=36)
    incumbent_model_id: str = Field(min_length=1, max_length=36)
    previous_round_id: str | None = Field(default=None, max_length=36)


class GuidedTrainingResponse(BaseModel):
    training_dataset_version_id: str
    training_draft_id: str
    training_manifest_sha256: str
    training_parent_version_id: str
    feedback_dataset_version_id: str
    incumbent_model_id: str
    task: Literal["detect", "segment"]


class GuidedDecisionRequest(BaseModel):
    model_id: str = Field(min_length=1, max_length=36)
    reviewer: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=1000)
    evaluation_id: str | None = Field(default=None, max_length=36)


class GuidedProgressResponse(BaseModel):
    evaluation_ids: list[str]
    deployment_ids: dict[str, str]


class AcquisitionQueueScope(BaseModel):
    requested_size: int = Field(default=50, ge=1, le=5000)
    model_ids: list[str] = Field(default_factory=list, max_length=20)


class ActiveLearningRoundCreateRequest(AcquisitionQueueScope):
    guided: GuidedRoundContext | None = None
    name: str = Field(min_length=1, max_length=200)
    dataset_version_id: str | None = Field(default=None, max_length=36)
    strategy: ActiveLearningStrategy = "hybrid"
    created_by: str | None = Field(default=None, max_length=100)


class ActiveLearningRoundResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    dataset_version_id: str | None
    review_queue_id: str
    name: str
    strategy: str
    status: str
    requested_size: int
    selected_count: int
    model_ids_json: list[str]
    strategy_config_json: dict[str, Any]
    selection_manifest_json: dict[str, Any]
    selection_sha256: str
    feedback_summary_json: dict[str, Any]
    created_by: str
    created_at: datetime
    completed_at: datetime | None


class ActiveLearningFeedbackResponse(BaseModel):
    round_id: str
    status: str
    selected_count: int
    pending_count: int
    in_progress_count: int
    completed_count: int
    reviewed_completed_image_count: int | None = None
    skipped_count: int
    completion_fraction: float
    prediction_review_counts: dict[str, int]
    feedback_dataset_version_id: str | None = None
    feedback_manifest_sha256: str | None = None
