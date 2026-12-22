"""Project and label-class request/response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from reefvision.schemas.study_progress import StudyPreferences

HEX_COLOR_PATTERN = r"^#[0-9A-Fa-f]{6}$"


class LabelClassResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    class_index: int
    display_order: int
    name: str
    scientific_name: str | None
    state_name: str | None
    description: str | None
    display_color: str
    is_active: bool
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProjectCreate(BaseModel):
    study_preferences: StudyPreferences | None = None
    name: str = Field(min_length=1, max_length=200)
    slug: str | None = Field(default=None, min_length=1, max_length=220)
    description: str | None = Field(default=None, max_length=5000)
    georeference_height_offset_m: float = Field(default=0.0, ge=-10000.0, le=10000.0)
    georeference_height_evidence: str | None = Field(default=None, max_length=2000)
    template: Literal["blank"] = "blank"

    @field_validator("name", "slug", "description", "georeference_height_evidence")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @model_validator(mode="after")
    def explicit_georeference_datum_requires_evidence(self) -> ProjectCreate:
        if self.study_preferences and (
            self.study_preferences.model_id or self.study_preferences.dataset_id
        ):
            raise ValueError("Choose existing records after creating the project")
        if (
            "georeference_height_offset_m" in self.model_fields_set
            and not self.georeference_height_evidence
        ):
            raise ValueError(
                "An explicitly configured georeference height offset requires datum evidence"
            )
        return self


class ProjectUpdate(BaseModel):
    study_preferences: StudyPreferences | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    slug: str | None = Field(default=None, min_length=1, max_length=220)
    description: str | None = Field(default=None, max_length=5000)
    georeference_height_offset_m: float = Field(default=0.0, ge=-10000.0, le=10000.0)
    georeference_height_evidence: str | None = Field(default=None, max_length=2000)

    @field_validator("name", "slug", "description", "georeference_height_evidence")
    @classmethod
    def strip_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @model_validator(mode="after")
    def height_offset_update_requires_evidence(self) -> ProjectUpdate:
        if (
            "georeference_height_offset_m" in self.model_fields_set
            and not self.georeference_height_evidence
        ):
            raise ValueError("Updating georeference height offset requires datum evidence")
        return self


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    study_preferences: StudyPreferences | None = None

    id: str
    name: str
    slug: str
    description: str | None
    storage_root: str
    default_annotation_type: str
    georeference_height_offset_m: float
    georeference_height_evidence: str | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    label_classes: list[LabelClassResponse] = []


class OverviewObservation(BaseModel):
    variable: str
    value: float
    unit: str
    source_kind: str
    qc: str


class ProjectOverviewResponse(BaseModel):
    recent_observation: OverviewObservation | None
    latest_round_kind: str | None
    image_status_counts: dict[str, int]
    dataset_versions: int
    active_image_models: list[str]
    registered_models: int
    videos: int
    scientific_records: int
    open_issues: int
    latest_round: str | None
    latest_round_status: str | None
    latest_round_samples: int | None


class ProjectSummaryResponse(BaseModel):
    id: str
    name: str
    slug: str
    description: str | None
    storage_root: str
    default_annotation_type: str
    georeference_height_offset_m: float
    georeference_height_evidence: str | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    label_class_count: int
    active_label_class_count: int


class LabelClassCreate(BaseModel):
    class_index: int = Field(ge=0)
    display_order: int | None = Field(default=None, ge=0)
    name: str = Field(min_length=1, max_length=200)
    scientific_name: str | None = Field(default=None, max_length=200)
    state_name: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=5000)
    display_color: str = Field(pattern=HEX_COLOR_PATTERN)

    @field_validator("name", "scientific_name", "state_name", "description")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class LabelClassUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_order: int | None = Field(default=None, ge=0)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    scientific_name: str | None = Field(default=None, max_length=200)
    state_name: str | None = Field(default=None, max_length=100)
    description: str | None = Field(default=None, max_length=5000)
    display_color: str | None = Field(default=None, pattern=HEX_COLOR_PATTERN)

    @field_validator("name", "scientific_name", "state_name", "description")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class LabelClassUsageCountResponse(BaseModel):
    key: str
    label: str
    count: int
    mutable: bool
    immutable: bool


class LabelClassUsageResponse(BaseModel):
    class_id: str
    project_id: str
    class_name: str
    reference_fingerprint: str
    is_active: bool
    archived_at: datetime | None
    total_references: int
    mutable_reference_count: int
    immutable_reference_count: int
    can_delete: bool
    delete_blockers: list[str]
    compatibility_warnings: list[str]
    counts: list[LabelClassUsageCountResponse]


class LabelClassMergeTargetIdentity(BaseModel):
    """Reviewed biological identity for class merge approval, excluding cosmetic styling."""

    name: str
    class_index: int
    scientific_name: str | None
    state_name: str | None


class LabelClassMergeRequest(BaseModel):
    target_class_id: str = Field(min_length=1, max_length=36)
    # The current desktop supplies the reviewed counts and exact reference fingerprint.
    expected_usage_counts: dict[str, int] | None = None
    # Optional for legacy callers; the reviewed GUI supplies the identity-set hash.
    expected_usage_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    # Optional for legacy clients; the GUI binds approval to target semantics.
    expected_target_identity: LabelClassMergeTargetIdentity | None = None
    # Optional for legacy clients; GUI approval also binds source semantics.
    expected_source_identity: LabelClassMergeTargetIdentity | None = None


class LabelClassMergeCountResponse(BaseModel):
    key: str
    label: str
    count: int


class LabelClassMergeResponse(BaseModel):
    source_class: LabelClassResponse
    target_class: LabelClassResponse
    affected_counts: list[LabelClassMergeCountResponse]
    immutable_reference_counts: list[LabelClassMergeCountResponse]
    warnings: list[str]
