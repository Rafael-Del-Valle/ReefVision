import importlib.util
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest


@pytest.fixture(scope="module")
def scorer():
    path = Path(__file__).resolve().parents[1] / "scripts" / "score_tiled_detection.py"
    spec = importlib.util.spec_from_file_location("score_tiled_detection", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_scores_ten_thresholds_and_keeps_missed_classes(scorer, tmp_path):
    # The first box has IoU 2/3. It passes exactly the first four thresholds.
    truth = {"first": [(0, [0, 0, 30, 10]), (1, [60, 0, 80, 10])], "negative": []}
    detections = {"first": [(0, 0.9, [0, 0, 20, 10])], "negative": []}
    scores = scorer.metrics(truth, detections, {0: "A", 1: "B", 2: "C"}, tmp_path)
    a, b, c = scores["per_class"]
    assert a["ap_by_iou"] == pytest.approx([0.995] * 4 + [0.0] * 6)
    assert b["ground_truth_count"] == 1 and b["ap_by_iou"] == [0.0] * 10
    assert c["ground_truth_count"] == 0 and c["ap_by_iou"] is None
    assert scores["map50"] == pytest.approx(0.995 / 2)
    assert scores["map50_95"] == pytest.approx(0.995 * 4 / 20)
    assert scores["count_at_operating_confidence"] == {
        "confidence": 0.25,
        "mean_absolute_error_per_image": 0.5,
        "mean_bias_per_image": -0.5,
    }


def test_empty_predictions_preserve_every_reference(scorer, tmp_path):
    truth = {"first": [(0, [0, 0, 10, 10])], "negative": []}
    result = scorer.metrics(truth, {"first": [], "negative": []}, {0: "A"}, tmp_path)
    assert result["map50"] == result["map50_95"] == 0
    with pytest.raises(ValueError, match="reference"):
        scorer.metrics({"negative": []}, {"negative": []}, {0: "A"}, tmp_path)


def test_export_manifest_must_be_unique_and_match_the_trusted_bytes(scorer, tmp_path):
    member = "dataset-version-manifest.json"
    trusted = b'{"items":[]}'
    archive = tmp_path / "frozen.zip"
    with ZipFile(archive, "w") as writer:
        writer.writestr(member, trusted)
    scorer.verify_export(archive, trusted)
    with ZipFile(archive, "a") as writer, pytest.warns(UserWarning, match="Duplicate"):
        writer.writestr(member, trusted)
    with pytest.raises(ValueError, match="exactly one"):
        scorer.verify_export(archive, trusted)
    for contents in (b"x" * 100, b"z" * len(trusted)):
        with ZipFile(archive, "w", ZIP_DEFLATED) as writer:
            writer.writestr(member, contents)
        with pytest.raises(ValueError, match="manifest"):
            scorer.verify_export(archive, trusted)


def test_split_uses_only_reviewed_references_and_keeps_reviewed_negatives(scorer):
    def item(ident, split, boxes):
        return {
            "image_id": ident,
            "image_sha256": ident,
            "split": split,
            "group_key": ident,
            "annotations": boxes,
            "annotation_status": "reviewed",
        }

    first = item("positive", "validation", [{"class_index": 0}])
    empty = item("negative", "validation", [])
    held = item("held", "test", [])
    assert scorer.frozen_cohort({"items": [held, empty, first]}, "validation") == [empty, first]
    for change, reason in [
        ({"image_id": "positive"}, "Repeated"),
        ({"image_sha256": "negative"}, "Repeated"),
        ({"group_key": "negative"}, "group crosses"),
    ]:
        with pytest.raises(ValueError, match=reason):
            scorer.frozen_cohort({"items": [empty, first, {**held, **change}]}, "validation")
    with pytest.raises(ValueError, match="reviewed"):
        scorer.frozen_cohort(
            {"items": [first, {**empty, "annotation_status": "unannotated"}]}, "validation"
        )
