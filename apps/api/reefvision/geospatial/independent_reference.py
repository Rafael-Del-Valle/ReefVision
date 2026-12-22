"""Score frozen WGS84 estimates against a separately acquired reference roster."""

from math import cos, radians, sin
from statistics import mean
from typing import Annotated, Literal, Self

from geographiclib.geodesic import Geodesic
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StringConstraints,
    model_validator,
)

from reefvision.geospatial.validation import GeolocationErrorStatistics, summarize_errors

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
NonNegative = Annotated[FiniteFloat, Field(ge=0)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Coordinate(Record):
    observation_id: Text
    latitude: FiniteFloat = Field(ge=-90, le=90)
    longitude: FiniteFloat = Field(ge=-180, le=180)


class ReferencePoint(Coordinate):
    target_id: Text
    target_motion: Literal["fixed", "moving"] = "fixed"
    # A fixed survey marker may be observed at any time. A moving target
    # requires the time of its independently measured position.
    reference_time_utc: AwareDatetime | None = None

    @model_validator(mode="after")
    def require_moving_timestamp(self) -> Self:
        if self.target_motion == "moving" and self.reference_time_utc is None:
            raise ValueError("Moving reference positions require an independent timestamp.")
        return self


class Estimate(Coordinate):
    timestamp_utc: AwareDatetime
    sync_error_ms: NonNegative
    horizontal_uncertainty_m: NonNegative | None = None
    uncertainty_basis: Text | None = None

    @model_validator(mode="after")
    def require_uncertainty_basis(self) -> Self:
        if (self.horizontal_uncertainty_m is None) != (self.uncertainty_basis is None):
            raise ValueError("Estimated uncertainty requires both a magnitude and its basis.")
        return self


class Survey(Record):
    method: Literal["surveyed_control", "independent_rtk", "independent_gnss", "total_station"]
    organization: Text
    reference_source_sha256: Digest
    horizontal_datum: Literal["WGS84"]
    reference_uncertainty_m: NonNegative
    uncertainty_basis: Text
    independence_evidence: Text
    max_sync_error_ms: NonNegative
    points: list[ReferencePoint] = Field(min_length=1)


class EstimateSet(Record):
    calibration_sha256: Digest
    surface_assumption: Text
    projection_source: Text
    estimates: list[Estimate]


class Residual(Record):
    observation_id: str
    target_id: str
    status: Literal["scored", "missing_estimate", "timing_excluded"]
    sync_error_ms: float | None = None
    independent_time_difference_ms: float | None = None
    horizontal_error_m: float | None = None
    east_error_m: float | None = None
    north_error_m: float | None = None
    estimated_horizontal_uncertainty_m: float | None = None
    estimate_uncertainty_basis: str | None = None


class IndependentReferenceReport(Record):
    status: Literal["independent_reference_comparison"] = "independent_reference_comparison"
    attempted: int
    scored: int
    unique_reference_targets: int
    coverage: float
    errors: GeolocationErrorStatistics | None
    mean_east_error_m: float | None
    mean_north_error_m: float | None
    reference_uncertainty_m: float
    observations: list[Residual]


def evaluate_independent_reference(
    survey: Survey, batch: EstimateSet
) -> IndependentReferenceReport:
    roster = {point.observation_id for point in survey.points}
    estimates = {item.observation_id: item for item in batch.estimates}
    if len(roster) != len(survey.points) or len(estimates) != len(batch.estimates):
        raise ValueError("Duplicate observation IDs in a reference or estimate roster")
    if estimates.keys() - roster:
        raise ValueError("Estimate contains an unplanned observation ID")
    rows = []
    errors: list[float] = []
    east: list[float] = []
    north: list[float] = []
    for point in survey.points:
        row = Residual(
            observation_id=point.observation_id,
            target_id=point.target_id,
            status="missing_estimate",
        )
        rows.append(row)
        estimate = estimates.get(point.observation_id)
        if estimate is None:
            continue
        row.sync_error_ms = estimate.sync_error_ms
        row.estimated_horizontal_uncertainty_m = estimate.horizontal_uncertainty_m
        row.estimate_uncertainty_basis = estimate.uncertainty_basis
        if point.target_motion == "moving" and point.reference_time_utc is not None:
            difference = estimate.timestamp_utc - point.reference_time_utc
            row.independent_time_difference_ms = abs(difference.total_seconds()) * 1000
        if (
            max(estimate.sync_error_ms, row.independent_time_difference_ms or 0)
            > survey.max_sync_error_ms
        ):
            row.status = "timing_excluded"
            continue
        vector = Geodesic.WGS84.Inverse(
            point.latitude, point.longitude, estimate.latitude, estimate.longitude
        )
        distance = float(vector["s12"])
        heading = radians(float(vector["azi1"]))
        row.status = "scored"
        row.horizontal_error_m = distance
        row.east_error_m = distance * sin(heading)
        row.north_error_m = distance * cos(heading)
        errors.append(distance)
        east.append(row.east_error_m)
        north.append(row.north_error_m)
    return IndependentReferenceReport(
        attempted=len(rows),
        scored=len(errors),
        unique_reference_targets=len({p.target_id for p in survey.points}),
        coverage=len(errors) / len(rows),
        errors=summarize_errors(errors),
        mean_east_error_m=mean(east) if east else None,
        mean_north_error_m=mean(north) if north else None,
        reference_uncertainty_m=survey.reference_uncertainty_m,
        observations=rows,
    )
