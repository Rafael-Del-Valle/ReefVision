"""A field package enters ordinary review. Failed admission cannot alter scientific data."""

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as SchemaError
from sqlalchemy import func, select

from reefvision.db.models import Annotation, ImageAsset, PredictionProposal
from reefvision.domain.errors import ValidationError
from reefvision.schemas.ecosystem import Deployment
from reefvision.services.ecosystem_lineage import ProjectLineage
from reefvision.storage.ecosystem import json_bytes, load_json, write_archive
from reefvision.tests.test_annotation_imports import create_project, image_bytes


@pytest.mark.parametrize("content", [b'{"a": 1, "a":2}', b'{"a": NaN}', b'{"a": 1e999}'])
def test_ambiguous_or_nonfinite_json_is_rejected(content: bytes) -> None:
    with pytest.raises(ValidationError):
        load_json(io.BytesIO(content))


def test_deployment_shares_edge_crop_limits() -> None:
    assert Deployment(profile="custom_tiling", tile_width=8192, overlap=0.9).tile_width == 8192
    for options in ({"tile_width": 8193}, {"tile_height": 8193}, {"overlap": 0.91}):
        with pytest.raises(SchemaError):
            Deployment(profile="custom_tiling", **options)


def field_package(*, changed: bool = False) -> bytes:
    image = image_bytes()
    checksum = hashlib.sha256(image).hexdigest()
    coco = {
        "images": [{"id": 1, "file_name": "images/field.png", "width": 100, "height": 80}],
        "annotations": [
            {"id": 1, "category_id": 0, "image_id": 1, "bbox": [10, 15, 20, 20], "score": 0.8}
        ],
        "categories": [{"id": 0, "name": "target"}],
    }
    prov = {
        "station_id": "lab",
        "images": [
            {
                "image_id": 1,
                "source_sha256": checksum,
                "split": "unassigned",
                "camera_id": "c",
                "model_id": "test-model",
                "model_sha256": "a" * 64,
            }
        ],
    }
    files = {
        "images/field.png": image,
        "annotations.json": json.dumps(coco).encode(),
        "provenance.json": json.dumps(prov).encode(),
    }
    manifest = {
        "schema": "reefvision-exchange/1",
        "id": "study-1",
        "version": "1",
        "kind": "observations",
        "metadata": {},
        "files": [
            {"path": p, "sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b)}
            for p, b in files.items()
        ],
    }
    if changed:
        files["images/field.png"] += b"a"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
        z.writestr("exchange.json", json.dumps(manifest))
    return buf.getvalue()


def test_field_package_becomes_pending_proposals_and_can_be_retried(client: TestClient) -> None:
    project = create_project(client, seed_classes=False)
    endpoint = f"/api/v1/projects/{project['id']}/ecosystem/import"
    bad = client.post(
        endpoint, files={"package": ("e.zip", field_package(changed=True), "application/zip")}
    )
    assert bad.status_code == 400, bad.text
    with client.app.state.session_factory() as db:  # type: ignore[union-attr]
        assert db.scalar(select(func.count()).select_from(ImageAsset)) == 0
    uploaded = field_package()
    res = client.post(endpoint, files={"package": ("e.zip", uploaded, "application/zip")})
    assert res.status_code == 200, res.text
    again = client.post(endpoint, files={"package": ("e.zip", uploaded, "application/zip")})
    assert again.status_code == 200, again.text
    with client.app.state.session_factory() as db:  # type: ignore[union-attr]
        proposal = db.scalars(select(PredictionProposal)).one()
        assert (proposal.x_min, proposal.x_max, proposal.confidence, proposal.review_status) == (
            10,
            30,
            0.8,
            "pending",
        )
        assert proposal.provenance_json["image"]["camera_id"] == "c"
        assert db.scalar(select(func.count()).select_from(Annotation)) == 0


def test_reviewed_return_checks_transitive_identity_and_locks_split(
    client: TestClient, tmp_path: Path
) -> None:
    project = create_project(client, seed_classes=False)
    root = "/api/v1/projects/" + project["id"]
    with zipfile.ZipFile(io.BytesIO(field_package())) as initial:
        coco = json.loads(initial.read("annotations.json"))
        prov = json.loads(initial.read("provenance.json"))
        first = initial.read("images/field.png")
    origin_sha = hashlib.sha256(first).hexdigest()
    image = client.post(
        root + "/imports/images", files={"files": ("source.png", first, "image/png")}
    ).json()["successful"][0]["image_id"]
    client.patch(
        "/api/v1/images/" + image, json={"annotation_status": "reviewed", "group_key": "station"}
    )
    frozen = client.post(
        root + "/dataset-versions",
        json={
            "name": "Approved training image",
            "split_method": "manual",
            "manual_assignments": [{"image_id": image, "split": "train"}],
        },
    )
    assert frozen.status_code == 201, frozen.text
    model_id = "source-pinning-control"
    from types import SimpleNamespace
    from unittest.mock import MagicMock, patch

    from reefvision.services import ecosystem_exports

    with client.app.state.session_factory() as db:  # type: ignore[union-attr]
        src = db.get(ImageAsset, image)
        src.metadata_json = {
            **src.metadata_json,
            "source_image_id": "survey-photo-5",
            "specimen_id": "specimen-7",
            "parent_colony_id": "colony-3",
        }
        db.commit()
    predict = MagicMock()
    predict.return_value.predict.return_value = [MagicMock()]
    with (
        patch.object(
            ecosystem_exports,
            "detector",
            return_value=(SimpleNamespace(id=model_id, sha256="f" * 64), tmp_path / "control.pt"),
        ),
        patch("ultralytics.models.yolo.model.YOLO", predict),
    ):
        response = client.get(root + "/ecosystem/failures/" + frozen.json()["id"] + "/" + model_id)
    assert response.status_code == 200, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as zipped:
        failures = json.loads(zipped.read("failures.json"))
    assert failures["dataset_id"] == frozen.json()["id"]
    assert {
        key: failures["cohort"][0][key]
        for key in ("source_group", "source_image_id", "specimen_id", "parent_colony_id")
    } == {
        "source_group": "station",
        "source_image_id": "survey-photo-5",
        "specimen_id": "specimen-7",
        "parent_colony_id": "colony-3",
    }
    altered = image_bytes((101, 80))
    coco["images"][0]["width"] = 101
    prov["images"][0].update(
        {
            "source_sha256": hashlib.sha256(altered).hexdigest(),
            "split": "train",
            "synthetic": True,
            "review_status": "approved",
            "source_group": "station",
            "ancestors": [origin_sha],
            "ancestor_records": [
                {
                    "source_sha256": origin_sha,
                    "source_group": "station",
                    "source_image_id": "survey-photo-5",
                    "specimen_id": "specimen-7",
                    "parent_colony_id": "colony-3",
                    "split": "train",
                }
            ],
        }
    )

    def submit(name: str):
        path = tmp_path / (name + ".zip")
        write_archive(
            path,
            "dataset",
            name,
            "1",
            {},
            {
                "images/field.png": altered,
                "annotations.json": json_bytes(coco),
                "provenance.json": json_bytes(prov),
            },
        )
        return client.post(
            root + "/ecosystem/import",
            files={"package": (path.name, path.read_bytes(), "application/zip")},
        )

    prov["images"][0]["ancestor_records"][0]["split"] = "test"
    assert submit("invalid").status_code == 400
    prov["images"][0]["ancestor_records"][0]["split"] = "train"
    mask = {"size": [80, 101], "counts": [815, 2, 7263]}
    coco["annotations"][0].update(
        {"segmentation": mask, "track_id": "t7", "keypoints": [10, 15, 2], "num_keypoints": 1}
    )
    coco["categories"][0]["keypoints"] = ["apex"]
    approved = submit("valid")
    assert approved.status_code == 200, approved.text
    derivative = approved.json()["image_ids"][0]
    assert approved.json()["annotations"] == 1
    assert approved.json()["masks"] == 1
    next_version = client.post(
        root + "/dataset-versions",
        json={"name": "Returned training cohort", "split_method": "manual"},
    )
    assert next_version.status_code == 201, next_version.text
    package = client.get(root + "/ecosystem/dataset/" + next_version.json()["id"])
    assert package.status_code == 200, package.text[:1000] if package.status_code != 200 else ""
    with zipfile.ZipFile(io.BytesIO(package.content)) as z:
        recovered = json.loads(z.read("annotations.json"))
    (single,) = recovered["annotations"]
    assert (
        single["segmentation"] == mask
        and single["track_id"] == "t7"
        and single["keypoints"] == [10, 15, 2]
    )
    assert recovered["categories"][0]["keypoints"] == ["apex"]
    forbidden = client.post(
        root + "/dataset-versions",
        json={
            "name": "Protected assignment",
            "split_method": "manual",
            "manual_assignments": [{"image_id": derivative, "split": "test"}],
        },
    )
    assert forbidden.status_code == 400, forbidden.text
    with client.app.state.session_factory() as db:  # type: ignore[union-attr]
        # A historical holdout and the direct ancestor share an intermediate specimen's colony.
        for i, metadata in enumerate(
            (
                {"split": "test", "specimen_id": "pair"},
                {"specimen_id": "pair", "parent_colony_id": "colony"},
            )
        ):
            db.add(
                ImageAsset(
                    project_id=project["id"],
                    original_filename=f"historical-{i}",
                    managed_path=f"{project['id']}/historical/{i}",
                    sha256=str(i + 3) * 64,
                    width_px=1,
                    height_px=1,
                    file_size_bytes=1,
                    media_type="image/png",
                    metadata_json=metadata,
                )
            )
        src = db.get(ImageAsset, image)
        src.metadata_json = {**src.metadata_json, "parent_colony_id": "colony"}
        db.commit()
        assert not ProjectLineage(db, project["id"]).eligible(prov["images"][0])
