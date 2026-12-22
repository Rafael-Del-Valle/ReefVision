"""Researcher controls and persisted state for a native ReefPose learning round."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class PosePromotionCriteria(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    minimum_visible_references: int = Field(default=8, ge=8)
    minimum_localization_coverage: float = Field(default=0.8, ge=0.8, le=1)
    minimum_pck_at_point_one: float = Field(default=0.5, ge=0.5, le=1)


class GuidedPoseTrainingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    training_dataset_id: str = Field(min_length=1, max_length=36)
    validation_dataset_id: str = Field(min_length=1, max_length=36)
    evaluation_dataset_id: str = Field(min_length=1, max_length=36)
    seed_model_id: str | None = Field(default=None, max_length=36)
    device: Literal["auto", "cpu", "cuda", "cuda:0"] = "auto"
    random_seed: int = Field(default=42, ge=0, le=2**32 - 1)
    training_config: dict[str, Any] = Field(default_factory=dict)
    promotion_criteria: PosePromotionCriteria = Field(default_factory=PosePromotionCriteria)
    evaluation_instance_mode: Literal["full_frame", "reviewed_box"] = "full_frame"


class GuidedPoseDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: Literal["activate", "retain", "rollback"]
    expected_active_model_id: str | None = Field(max_length=36)
    reviewed_by: str = Field(min_length=1, max_length=150)
    reason: str = Field(min_length=1, max_length=2000)


class GuidedPoseState(BaseModel):
    round_id: str
    training_dataset_id: str | None = None
    validation_dataset_id: str | None = None
    evaluation_dataset_id: str | None = None
    seed_model_id: str | None = None
    training_job_id: str | None = None
    training_run_id: str | None = None
    training_status: str | None = None
    candidate_model_id: str | None = None
    comparison_job_id: str | None = None
    comparison_status: str | None = None
    report: dict[str, Any] | None = None
    promotion_gate: dict[str, Any] | None = None
    active_model_id: str | None = None
    decisions: list[dict[str, Any]] = Field(default_factory=list)
