"""Closed, harmless local fixtures for 2.0.1 exchanges."""

from __future__ import annotations

import io
from typing import Any

import numpy as np
import pytest
from PIL import Image, ImageDraw

from reefvision.domain.errors import ValidationError
from reefvision.services.ecosystem_exports import summarized_errors
from reefvision.services.ecosystem_lineage import check_supplement
from reefvision.services.ecosystem_masks import encode_polygon
from reefvision.storage.ecosystem import verify_archive
from reefvision.tests.test_ecosystem_exchange import field_package


def test_polygon_rle_matches_semantic_export() -> None:
    points = [[1.25, 2.5], [8.75, 1], [4.25, 9.5]]
    encoded = encode_polygon(points, 12, 10)
    values = np.repeat(np.arange(len(encoded["counts"])) % 2, encoded["counts"])
    expected = Image.new("L", (12, 10), 0)
    ImageDraw.Draw(expected).polygon([tuple(x) for x in points], fill=1)
    assert encoded["size"] == [10, 12]
    assert np.array_equal(values.reshape((10, 12), order="F"), np.asarray(expected))


def test_experimental_requires_explicit_choice() -> None:
    meta = {
        "qualification": "experimental",
        "application": "ReefVision Synthesis",
        "purpose": "experimental",
    }
    origin: dict[str, Any] = dict(
        review_status="pending",
        split="train",
        synthetic=True,
        review_basis="technical",
        technical_valid=True,
        stale=False,
        qualification="experimental",
        annotation_revision=1,
        generation={"seed": 123},
    )
    with pytest.raises(ValidationError):
        check_supplement(origin, meta, False)
    assert check_supplement(origin, meta, True) == "experimental"
    for bad in [
        {"stale": True},
        {"technical_valid": False},
        {"review_status": "rejected"},
        {"split": "test"},
        {"review_basis": "human"},
        {"synthetic": False},
        {"annotation_revision": None},
        {"generation": None},
        {"qualification": "human_reviewed"},
    ]:
        with pytest.raises(ValidationError):
            check_supplement(origin | bad, meta, True)
    with pytest.raises(ValidationError):
        check_supplement(origin, meta | {"qualification": "future"}, True)


@pytest.mark.parametrize(
    "bad",
    [
        {"stale": True},
        {"technical_valid": False},
        {"review_status": "rejected"},
        {"quality": {"stale": True}},
    ],
)
def test_stale_and_rejected_stay_blocked(bad: dict[str, Any]) -> None:
    row = {"review_status": "approved", "split": "train", "synthetic": True}
    with pytest.raises(ValidationError):
        check_supplement(row | bad, {}, False)


def test_diagnostics_are_class_aware_and_training_only() -> None:
    label = {"class_name": "open", "bbox": [1, 2, 5, 5]}
    refs = [{"annotations": [label], "source_split": "train", "source_sha256": "f" * 64}]
    det = {"f" * 64: [dict(label, score=0.9), dict(label, class_name="closed", score=0.5)]}
    result = summarized_errors(refs, det)
    assert result["per_class"]["closed"]["false_positives"] == 1
    assert result["per_class"]["open"]["true_positives"] == 1
    assert result["difficulty"][0]["uncertainty"] == 1
    refs[0]["source_split"] = "test"
    with pytest.raises(ValidationError):
        summarized_errors(refs, det)


def test_export_decodes_multiple_classes_and_crops_masks() -> None:
    import torch

    from reefvision.ml.edge_segmentation import mask_outputs

    anchors = torch.tensor(
        [[[16.0, 16.0, 16.0, 16.0, 0.1, 0.9, 1.0], [12.0, 8.0, 4.0, 4.0, 0.6, 0.4, -1.0]]]
    )
    b, s, c, m = mask_outputs(anchors.transpose(1, 2), torch.ones(1, 1, 8, 8), 2, 32)
    assert b[0, 0].tolist() == [8, 8, 24, 24] and c.tolist() == [[1, 0]]
    assert s[0].tolist() == pytest.approx([0.9, 0.6])
    assert (m[0, 0] > 0.5).sum().item() == 16 and m[0, 1].sum().item() == 0


def test_empty_observation_preserves_only_the_exact_background_run() -> None:
    from reefvision.services.ecosystem_masks import empty_observation

    def check(run: list[Any]) -> bool:
        return empty_observation({"size": [3, 4], "counts": run}, 4, 3)

    assert check([12])
    for invalid in ([11], [12.0], [True], [3, 4, 5], []):
        assert not check(invalid)
    assert not empty_observation({"size": [4, 3], "counts": [12]}, 4, 3)


def test_checksums_are_mandatory(tmp_path: Any) -> None:
    with pytest.raises(ValidationError):
        verify_archive(io.BytesIO(field_package(changed=True)), tmp_path)
