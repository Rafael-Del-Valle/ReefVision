"""Small input validation and session examples. No external services."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from reefvision.api.browser_origin import DesktopSessionMiddleware
from reefvision.config import Settings
from reefvision.db.models import ImageAsset
from reefvision.domain.errors import ValidationError
from reefvision.services.ecosystem_masks import publish_raster
from reefvision.services.enhanced_annotation_imports import (
    EnhancedAnnotationImportService as Importer,
)


def test_launch_capability_and_host() -> None:
    app = FastAPI()

    @app.api_route("/api/v1/check", methods=["GET", "POST", "DELETE"])
    def check() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(DesktopSessionMiddleware, secret="a" * 64)
    with TestClient(app, base_url="http://127.0.0.1:38120") as client:
        for method in ["GET", "POST", "DELETE"]:
            for value in ("", "b" * 64):
                assert (
                    client.request(
                        method, "/api/v1/check", headers={"X-ReefVision-Session": value}
                    ).status_code
                    == 403
                )
            assert (
                client.request(
                    method, "/api/v1/check", headers={"X-ReefVision-Session": "a" * 64}
                ).status_code
                == 200
            )
        assert (
            client.get(
                "/api/v1/check", headers=[("X-ReefVision-Session", "a" * 64)] * 2
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/v1/check",
                headers={"X-ReefVision-Session": "a" * 64, "Host": "example.invalid"},
            ).status_code
            == 400
        )
        assert (
            client.get(
                "/api/v1/check",
                headers={"X-ReefVision-Session": "a" * 64, "Origin": "https://example.invalid"},
            ).status_code
            == 403
        )
        assert client.get("/api/v1/health").status_code == 404
        assert client.get("/api/v1/check").status_code == 403


def test_reject_empty_launch_capability() -> None:
    with pytest.raises(ValueError):
        DesktopSessionMiddleware(FastAPI(), secret="")


@pytest.mark.parametrize("counts", [[4], "4"])
def test_validate_raster_before_decoding(counts: object) -> None:
    with pytest.raises(ValidationError, match="dimensions do not match"):
        Importer._decode_external_coco_rle({"size": [2, 2], "counts": counts}, expected_size=(4, 1))


def test_matching_raster() -> None:
    mask = Importer._decode_external_coco_rle(
        {"size": [2, 3], "counts": [1, 2, 3]}, expected_size=(3, 2)
    )
    assert mask.size == (3, 2)
    assert sum(mask.tobytes()) == 510


def test_transfer_raster_checks_source_before_publishing(tmp_path: Path) -> None:
    image = ImageAsset(id="sample", width_px=3, height_px=2)
    settings = Settings(data_dir=tmp_path)
    with pytest.raises(ValidationError, match="dimensions"):
        publish_raster(
            settings, "projects/p", image, "rejected", {"size": [3, 2], "counts": [1, 2, 3]}
        )
    assert not (tmp_path / "projects").exists()
    _, path, area, *bounds = publish_raster(
        settings, "projects/p", image, "accepted", {"size": [2, 3], "counts": [1, 2, 3]}
    )
    assert path.is_file() and area == 2
    assert bounds == [0, 0, 2, 2]
