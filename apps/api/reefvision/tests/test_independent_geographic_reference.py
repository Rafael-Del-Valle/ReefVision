from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from reefvision.geospatial.independent_reference import (
    Estimate,
    EstimateSet,
    ReferencePoint,
    Survey,
    evaluate_independent_reference,
)

NOW = datetime(2020, 1, 1, tzinfo=UTC)


def point(key: str, target: str = "marker") -> ReferencePoint:
    return ReferencePoint(observation_id=key, target_id=target, latitude=0, longitude=0)


def survey(*points: ReferencePoint) -> Survey:
    return Survey(
        method="surveyed_control",
        organization="Fixture survey",
        reference_source_sha256="a" * 64,
        horizontal_datum="WGS84",
        reference_uncertainty_m=0.04,
        uncertainty_basis="Fixture 95% horizontal interval",
        independence_evidence="Control observations acquired separately",
        max_sync_error_ms=100,
        points=list(points),
    )


def estimate(key: str, longitude: float = 0, **kwargs) -> Estimate:
    return Estimate(
        observation_id=key,
        latitude=0,
        longitude=longitude,
        timestamp_utc=NOW,
        sync_error_ms=kwargs.get("sync_error_ms", 5),
    )


def batch(*items: Estimate) -> EstimateSet:
    return EstimateSet(
        calibration_sha256="b" * 64,
        surface_assumption="Known test plane",
        projection_source="ReefVision fixture",
        estimates=list(items),
    )


def test_all_planned_observations_remain_in_coverage_and_bias_is_signed() -> None:
    ref = survey(point("east"), point("missing"), point("late"))
    pred = batch(estimate("east", 0.001), estimate("late", sync_error_ms=101))
    result = evaluate_independent_reference(ref, pred)
    assert result.attempted == 3 and result.scored == 1 and result.coverage == pytest.approx(1 / 3)
    assert result.unique_reference_targets == 1
    assert result.errors is not None and result.errors.mean_m == pytest.approx(111.31949, abs=0.001)
    assert result.mean_east_error_m == pytest.approx(111.31949, abs=0.001)
    assert result.mean_north_error_m == pytest.approx(0, abs=0.001)
    assert [item.status for item in result.observations] == [
        "scored",
        "missing_estimate",
        "timing_excluded",
    ]
    assert result.reference_uncertainty_m == 0.04


def test_moving_reference_requires_synchronized_independent_timestamp() -> None:
    with pytest.raises(ValidationError):
        ReferencePoint.model_validate({**point("moving").model_dump(), "target_motion": "moving"})
    moving = ReferencePoint.model_validate(
        {
            **point("moving").model_dump(),
            "target_motion": "moving",
            "reference_time_utc": NOW + timedelta(seconds=1),
        }
    )
    result = evaluate_independent_reference(survey(moving), batch(estimate("moving")))
    assert result.observations[0].status == "timing_excluded"
    assert result.scored == 0 and result.errors is None


def test_shared_reference_duplicate_ids_and_unplanned_estimates_are_refused() -> None:
    with pytest.raises(ValidationError):
        Survey.model_validate({**survey(point("x")).model_dump(), "method": "dvm_derived"})
    with pytest.raises(ValueError, match="Duplicate"):
        evaluate_independent_reference(survey(point("x"), point("x")), batch())
    with pytest.raises(ValueError, match="Duplicate"):
        evaluate_independent_reference(survey(point("x")), batch(estimate("x"), estimate("x")))
    with pytest.raises(ValueError, match="unplanned"):
        evaluate_independent_reference(survey(point("x")), batch(estimate("different")))


def test_a_fixed_survey_epoch_is_independent_of_flight_time() -> None:
    fixed = point("marker").model_copy(update={"reference_time_utc": NOW - timedelta(days=365)})
    scored = evaluate_independent_reference(survey(fixed), batch(estimate("marker")))
    assert scored.scored == 1
    assert scored.observations[0].independent_time_difference_ms is None
    late = evaluate_independent_reference(
        survey(fixed), batch(estimate("marker", sync_error_ms=101))
    )
    assert late.observations[0].status == "timing_excluded"
