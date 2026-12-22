"""Transfer full-resolution binary masks in COCO column-major order."""

import base64
import io
from pathlib import Path

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageDraw

from reefvision.config import Settings
from reefvision.db.models import ImageAsset
from reefvision.services.enhanced_annotation_imports import EnhancedAnnotationImportService
from reefvision.storage.ecosystem import JsonObject, file_hash, require
from reefvision.storage.masks import write_mask_png


def encode_raster(path: Path, digest: str, width: int, height: int) -> JsonObject:
    require(path.is_file() and file_hash(path) == digest, "Frozen mask bytes changed")
    with Image.open(path) as raster:
        require(raster.size == (width, height), "Mask and source resolutions disagree")
        flat = (np.asarray(raster.convert("L")) > 0).ravel(order="F")
    return _runs(flat, width, height)


def encode_polygon(points: list[list[float]], width: int, height: int) -> JsonObject:
    """Use the same PIL fill as native semantic PNG, separately for every instance."""
    require(
        len(points) >= 3 and 0 < width * height <= 64_000_000,
        "Invalid polygon or excessive mask dimensions",
    )
    with Image.new("L", (width, height), 0) as canvas:
        ImageDraw.Draw(canvas).polygon([(float(x), float(y)) for x, y in points], fill=1)
        return _runs((np.asarray(canvas) > 0).ravel(order="F"), width, height)


def _runs(flat: NDArray[np.bool_], width: int, height: int) -> JsonObject:
    changes = np.flatnonzero(flat[1:] != flat[:-1]) + 1
    runs = np.diff(np.concatenate(([0], changes, [len(flat)]))).tolist()
    if flat[0]:
        runs.insert(0, 0)
    return {"size": [height, width], "counts": runs}


def empty_observation(encoded: JsonObject, width: int, height: int) -> bool:
    """Edge encodes a box prediction with no positive mask pixels as one background run."""
    counts = encoded.get("counts")
    return (
        encoded.get("size") == [height, width]
        and isinstance(counts, list)
        and len(counts) == 1
        and type(counts[0]) is int
        and counts[0] == width * height
        and 0 < counts[0] <= 64_000_000
    )


def publish_raster(
    settings: Settings, storage_root: str, image: ImageAsset, mask_id: str, encoded: JsonObject
) -> tuple[str, Path, int, float, float, float, float]:
    require(
        encoded.get("size") == [image.height_px, image.width_px]
        and image.width_px * image.height_px <= 64_000_000,
        "COCO mask dimensions exceed this source",
    )
    counts = encoded.get("counts")
    require(
        isinstance(counts, str)
        or (isinstance(counts, list) and all(type(v) is int and v >= 0 for v in counts)),
        "Invalid COCO run lengths",
    )
    if isinstance(counts, list):
        require(
            bool(counts)
            and sum(counts) == image.width_px * image.height_px
            and sum(counts[1::2]) > 0,
            "Mask runs must cover the frame and contain foreground.",
        )
    with EnhancedAnnotationImportService._decode_external_coco_rle(
        encoded, expected_size=(image.width_px, image.height_px)
    ) as raster:
        stream = io.BytesIO()
        raster.save(stream, format="PNG")
    return write_mask_png(
        settings,
        project_storage_root=storage_root,
        image_id=image.id,
        mask_annotation_id=mask_id,
        png_base64=base64.b64encode(stream.getvalue()).decode("ascii"),
        expected_width=image.width_px,
        expected_height=image.height_px,
    )
