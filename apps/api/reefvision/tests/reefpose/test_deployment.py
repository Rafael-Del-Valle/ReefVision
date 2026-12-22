"""Model export and unverified return must preserve every native anatomy slot."""

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from reefvision.ml.reefpose.checkpoints import load_checkpoint, save_checkpoint
from reefvision.ml.reefpose.model import ReefPoseConfig, ReefPoseS
from reefvision.ml.reefpose.schema import AnatomySchema, LandmarkDefinition, SkeletonEdge
from reefvision.storage.ecosystem import json_bytes, write_archive
from reefvision.tests.test_annotation_imports import image_bytes
from reefvision.tests.test_annotations import create_project


def _anatomy() -> AnatomySchema:
    return AnatomySchema(
        schema_id="control",
        name="Arms",
        revision=3,
        landmarks=(
            LandmarkDefinition("left", "Arm", symmetric_with="right"),
            LandmarkDefinition("right", "Arm", occurrence_index=1, symmetric_with="left"),
        ),
        skeleton=(SkeletonEdge("left", "right", "axis"),),
    )


# The locked Windows runtime uses PyTorch's opset-17 TorchScript exporter.
@pytest.mark.filterwarnings(
    "always:You are using the legacy TorchScript-based ONNX export:DeprecationWarning"
)
@pytest.mark.filterwarnings("always:The feature will be removed:DeprecationWarning:torch.onnx.*")
def test_deployment_retains_ordered_anatomy_and_native_heads(
    client: TestClient, tmp_path: Path
) -> None:
    onnx = pytest.importorskip("onnx")
    path = tmp_path / "control.pt"
    config = ReefPoseConfig(num_keypoints=2, input_width=96, input_height=64, base_channels=8)
    save_checkpoint(path, model=ReefPoseS(config), schema=_anatomy(), epoch=0, global_step=1)
    project = create_project(client)
    other = create_project(client, name="Other project")
    base = f"/api/v1/projects/{project['id']}"
    response = client.post(
        base + "/models/register",
        files={"file": ("control.pt", path.read_bytes(), "application/octet-stream")},
        data={"purpose": "detector", "provider_name": "reefpose", "display_name": "Test ReefPose"},
    )
    assert response.status_code == 200, response.text
    model = response.json()
    route = f"/reefpose/models/{model['id']}/edge"
    assert client.post(f"/api/v1/projects/{other['id']}" + route, json={}).status_code == 404
    assert client.post(base + route, json={"confidence": 1.1}).status_code == 422
    result = client.post(base + route, json={"confidence": 0.0})
    assert result.status_code == 200, result.text
    with zipfile.ZipFile(io.BytesIO(result.content)) as package:
        manifest = json.loads(package.read("exchange.json"))
        metadata = json.loads(package.read("metadata.json"))
        graph = package.read("model.onnx")
        assert metadata["anatomy"] == _anatomy().to_dict()
        assert metadata["confidence_threshold"] == 0.0
        assert metadata["version"] == manifest["version"]
        assert manifest["metadata"]["source_model_sha256"] == model["sha256"]
        assert manifest["metadata"]["model_sha256"] == hashlib.sha256(graph).hexdigest()
        assert "track_id" not in metadata
        network = onnx.load_model_from_string(graph)
        onnx.checker.check_model(network)
        assert {
            tensor.name: [d.dim_value for d in tensor.type.tensor_type.shape.dim]
            for tensor in network.graph.output
        } == {"heatmaps": [1, 2, 16, 24], "visibility_logits": [1, 2]}


def test_incomplete_native_anatomy_cannot_be_deployed(tmp_path: Path) -> None:
    import torch

    path = tmp_path / "original.pt"
    model = ReefPoseS(ReefPoseConfig(num_keypoints=2, base_channels=4))
    save_checkpoint(path, model=model, schema=_anatomy(), epoch=0, global_step=1)
    payload = torch.load(path, weights_only=True)
    del payload["anatomy_schema"]["description"]
    torch.save(payload, path)
    assert load_checkpoint(path).schema == _anatomy()
    with pytest.raises(ValueError, match="complete current anatomy"):
        load_checkpoint(path, deployment=True)


def test_return_preserves_track_and_missing_landmark(client: TestClient, tmp_path: Path) -> None:
    image = image_bytes()
    project = create_project(client)
    route = f"/api/v1/projects/{project['id']}/ecosystem/import"
    annotations = {
        "images": [{"id": 1, "file_name": "images/frame.png", "width": 100, "height": 80}],
        "annotations": [
            {
                "id": 1,
                "image_id": 1,
                "bbox": [21, 29, 3, 3],
                "score": 0.6,
                "track_id": "T9",
                "category_id": 0,
            }
        ],
        "categories": [{"id": 0, "name": "animal"}],
    }
    classes = {"0": "animal"}
    pin = {"model_id": "pose-1", "model_sha256": "f" * 64}
    slots = [
        {
            "id": "left",
            "name": "Arm",
            "visible": True,
            "confidence": 0.6,
            "visibility": 0.8,
            "x": 22,
            "y": 30,
        },
        {
            "id": "right",
            "name": "Arm",
            "visible": False,
            "confidence": 0.2,
            "visibility": 0.3,
            "x": None,
            "y": None,
        },
    ]
    pose = {"schema_id": "control", "track_id": "T9", "landmarks": slots}
    record = {
        **pin,
        "image_id": 1,
        "camera_id": "station",
        "event_id": "e1",
        "utc": "2026-12-13T12:00:00Z",
        "source_sha256": hashlib.sha256(image).hexdigest(),
        "split": "unassigned",
        "ground_truth": False,
        "review_status": "unreviewed",
        "task": "pose",
        "class_mapping": classes,
        "output_details": {"pose": pose, "skeleton": [[0, 1]]},
    }
    meta = {
        "classes": classes,
        "format": "reefpose_s_v1",
        "task": "pose",
        "anatomy": _anatomy().to_dict(),
    }
    provenance = {"images": [record], "model_pins": {"station": {**pin, "metadata": meta}}}

    def submit(name: str):
        package = tmp_path / (name + ".zip")
        write_archive(
            package,
            "observations",
            name,
            "1",
            {},
            {
                "images/frame.png": image,
                "annotations.json": json_bytes(annotations),
                "provenance.json": json_bytes(provenance),
            },
        )
        return client.post(
            route, files={"package": ("events.zip", package.read_bytes(), "application/zip")}
        )

    for i, (target, field, wrong) in enumerate(
        [
            (pose, "track_id", "T10"),
            (slots[1], "x", 0),
            (slots[0], "x", 101),
            (slots[0], "confidence", 1.5),
            (slots[1], "id", "left"),
            (pose, "landmarks", slots[::-1]),
            (record, "ground_truth", True),
            (meta["anatomy"], "skeleton", []),
            (record, "model_sha256", "a" * 64),
        ]
    ):
        original = target[field]
        target[field] = wrong
        assert submit(str(i)).status_code == 400
        target[field] = original
    result = submit("valid")
    assert result.status_code == 200, result.text
    receipt = result.json()
    assert receipt["annotations"] == 0 and receipt["proposals"] == 1
    [item] = client.get(f"/api/v1/images/{receipt['image_ids'][0]}/prediction-proposals").json()[
        "items"
    ]
    assert item["review_status"] == "pending"
    assert item["provenance_json"]["image"] == record
    assert item["provenance_json"]["model_pins"] == provenance["model_pins"]


def test_model_rebinding_uses_verified_ids_and_edges(client: TestClient, tmp_path: Path) -> None:
    path = tmp_path / "native.pt"
    save_checkpoint(
        path,
        model=ReefPoseS(ReefPoseConfig(num_keypoints=2, base_channels=4)),
        schema=_anatomy(),
        epoch=0,
        global_step=1,
    )
    project = create_project(client)
    response = client.post(
        f"/api/v1/projects/{project['id']}/models/register",
        files={"file": ("native.pt", path.read_bytes(), "application/octet-stream")},
        data={"purpose": "detector", "provider_name": "reefpose", "display_name": "Bound pose"},
    )
    assert response.status_code == 200, response.text
    route = f"/api/v1/models/{response.json()['id']}/pose-landmark-schema"
    for _ in range(2):
        bound = client.put(route, json={"groups": [{"name": "Arm", "count": 2}]})
        assert bound.status_code == 200, bound.text
        snapshot = bound.json()["metadata_json"]["pose_landmark_schema"]
        assert [p["id"] for p in snapshot["landmarks"]] == ["left", "right"]
        assert snapshot["edges"] == [{"from_id": "left", "to_id": "right"}]
        revision = client.get("/api/v1/pose-schemas/" + snapshot["schema_id"]).json()["revisions"][
            0
        ]
        assert [p["symmetric_with"] for p in revision["landmarks"]] == ["right", "left"]
        assert revision["edges"] == snapshot["edges"]
        assert revision["revision"] == 1 and revision["legacy_projection"] is False
