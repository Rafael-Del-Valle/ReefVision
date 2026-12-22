"""Regression checks for source-pixel runs in large, sparse masks."""

import tracemalloc

import pytest
from PIL import Image

from reefvision.storage.segmentation_metric_masks import binary_mask_to_runs


def test_sparse_mask_does_not_allocate_an_image_sized_python_buffer() -> None:
    image = Image.new("L", (1024, 768))
    image.putpixel((1023, 767), 255)
    if tracemalloc.is_tracing():
        pytest.skip("An external profiler owns the process allocation trace")
    # Exclude Pillow's one-time encoder import from the per-mask measurement.
    Image.new("L", (1, 1)).tobytes()
    tracemalloc.start()
    try:
        runs = binary_mask_to_runs(image, width=image.width, height=image.height)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert runs == ((767, 1023, 1024),)
    assert peak < image.width * image.height


def test_rows_keep_global_offsets_and_never_merge_across_crop_edges() -> None:
    image = Image.new("L", (14, 8))
    image.paste(
        Image.frombytes("L", (4, 3), bytes([0, 3, 10, 255, 1, 0, 0, 9, 0, 0, 0, 1])), (7, 5)
    )
    assert binary_mask_to_runs(image, width=14, height=8) == (
        (5, 8, 11),
        (6, 7, 8),
        (6, 10, 11),
        (7, 10, 11),
    )


def test_palette_luminance_defines_foreground_before_bounding_the_mask() -> None:
    image = Image.frombytes("P", (4, 1), bytes([0, 1, 1, 0]))
    image.putpalette([255, 255, 255, 0, 0, 0])
    assert binary_mask_to_runs(image, width=4, height=1) == ((0, 0, 1), (0, 3, 4))
