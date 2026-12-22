"""Ultralytics can clip a detection from the padded margin onto a source edge."""

from types import SimpleNamespace

import pytest

from reefvision.ml.providers import DetectionPrediction, PixelBox, UltralyticsDetectionProvider


def test_padding_only_detections_leave_real_edge_boxes_and_their_scores_intact() -> None:
    np = pytest.importorskip("numpy")
    result = SimpleNamespace(
        orig_shape=(60, 80),
        names={0: "background", 1: "fish"},
        boxes=SimpleNamespace(
            xyxy=np.array(
                [
                    [12, 0, 42, 0],
                    [0, 9, 0, 44],
                    [6, 0, 31, 0.01],
                    [13, 60, 40, 60],
                    [80, 10, 80, 12],
                    [42, 9, 80, 60],
                ]
            ),
            conf=np.array([0.006, 0.1, 0.3, 0.51, 0.6, 0.8]),
            cls=np.array([0, 0, 1, 0, 0, 1]),
        ),
    )
    assert UltralyticsDetectionProvider()._result_predictions(result) == [
        DetectionPrediction("fish", 1, 0.3, PixelBox(6, 0, 31, 0.01)),
        DetectionPrediction("fish", 1, 0.8, PixelBox(42, 9, 80, 60)),
    ]


@pytest.mark.parametrize(
    "coords",
    [[9, 6, 12, 6], [17, 8, 7, 8], [0, -1, 0, 6], [0, 6, 0, float("inf")]],
)
def test_malformed_predictions_still_reach_the_job_validator(coords: list[float]) -> None:
    np = pytest.importorskip("numpy")
    result = SimpleNamespace(
        orig_shape=(60, 80),
        names={0: "fish"},
        boxes=SimpleNamespace(xyxy=np.array([coords]), conf=np.array([0.8]), cls=np.array([0])),
    )
    assert len(UltralyticsDetectionProvider()._result_predictions(result)) == 1
