import pytest
from pydantic import ValidationError

from reefvision.schemas.guided_reefpose import PosePromotionCriteria
from reefvision.services.pose_promotion_gate import pose_promotion_gate


def metrics(visible: int, coverage: float, pck: float):
    return {
        "visible_reference_count": visible,
        "localization_coverage": coverage,
        "pck": {"0.1": pck},
    }


@pytest.mark.parametrize(
    "actual,eligible",
    [
        (metrics(16, 0.5, 0.0), False),  # original flat, controlled imagery
        (metrics(16, 0.625, 0.0), False),  # third original round
        (metrics(8, 0.79, 1.0), False),
        (metrics(7, 1.0, 1.0), False),
        (metrics(16, 1.0, 0.49), False),
        (metrics(16, 1.0, 0.5), True),
    ],
)
def test_preregistered_coverage_pck_and_reference_floors(actual, eligible) -> None:
    gate = pose_promotion_gate(
        {"models": [{"model_id": "new", "metrics": actual}], "exclusions": []},
        "new",
        None,
        PosePromotionCriteria(),
    )
    assert gate["eligible"] is eligible
    assert bool(gate["blockers"]) is (not eligible)


def test_compared_incumbent_regression_or_exclusion_blocks_activation() -> None:
    report = {
        "models": [
            {"model_id": "candidate", "metrics": metrics(16, 1.0, 0.75)},
            {"model_id": "prior", "metrics": metrics(16, 1.0, 1.0)},
        ],
        "exclusions": [],
    }
    assert not pose_promotion_gate(report, "candidate", "prior", PosePromotionCriteria())[
        "eligible"
    ]
    assert not pose_promotion_gate(
        {**report, "exclusions": ["ineligible provider"]}, "prior", None, PosePromotionCriteria()
    )["eligible"]
    with pytest.raises(ValidationError):
        PosePromotionCriteria(minimum_pck_at_point_one=0.0)
    conditioned = {**report, "configuration": {"instance_mode": "reviewed_box"}}
    assert not pose_promotion_gate(conditioned, "prior", None, PosePromotionCriteria())["eligible"]
