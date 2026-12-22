"""Regression checks for frozen training labels on deep Windows profiles."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest
from PIL import Image

from reefvision.config import Settings
from reefvision.domain.errors import ValidationError
from reefvision.storage.projects import filesystem_io_path
from reefvision.storage.segmentation_exports import _verified_raster_mask


def test_deep_managed_mask_still_checks_identity(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    name = "projects/" + "study-" * 18 + "/masks/" + "version-" * 16 + "/mask.png"
    path = filesystem_io_path(tmp_path.resolve() / name)
    path.parent.mkdir(parents=True)
    image = Image.new("L", (4, 4))
    image.putpixel((1, 2), 255)
    with path.open("wb") as stream:
        image.save(stream, format="PNG")
    digest = sha256(path.read_bytes()).hexdigest()
    snapshot = {"mask_path": name, "mask_content_sha256": digest}
    result = _verified_raster_mask(settings, snapshot, expected_size=(4, 4))
    assert result.tobytes() == image.tobytes()
    path.write_bytes(b"altered")
    with pytest.raises(ValidationError, match="content no longer matches"):
        _verified_raster_mask(settings, snapshot, expected_size=(4, 4))
    with pytest.raises(ValidationError, match="escapes"):
        _verified_raster_mask(
            settings, {**snapshot, "mask_path": "../outside.png"}, expected_size=(4, 4)
        )
