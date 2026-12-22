"""Anatomy identity and skeleton topology across video and frozen pose interchange."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from reefvision.domain.errors import ValidationError
from reefvision.services.pose_interoperability import PoseInteroperabilityService
from reefvision.storage.pose_exchange_text import read_text
from reefvision.tests.reefpose.guided_landmark_media import target_video
from reefvision.tests.test_annotations import create_project
from reefvision.tests.test_pose_interoperability import _import_neutral_clip, _neutral_clip
from reefvision.tests.test_pose_training_frame_leakage_workers import _frozen_recording


@pytest.mark.parametrize("fmt", ["coco", "dlc_csv", "ultralytics_pose"])
def test_bound_skeleton_survives_transfer(client: TestClient, tmp_path: Path, fmt: str) -> None:
    source = create_project(client, "Bound pose")
    destination = create_project(client, "Imported pose")
    clip = _neutral_clip(tmp_path)
    video = _import_neutral_clip(client, source["id"], clip)
    target = _import_neutral_clip(client, destination["id"], clip)
    landmarks = [
        {"id": "arm_l", "name": "Arm", "symmetric_with": "arm_r"},
        {"id": "apex", "name": "Center"},
        {"id": "arm_r", "name": "Arm", "symmetric_with": "arm_l"},
    ]
    edges = [{"from_id": "apex", "to_id": arm} for arm in ("arm_l", "arm_r")]
    schema = client.post(
        f"/api/v1/projects/{source['id']}/pose-schemas",
        json={"name": "Arms", "landmarks": landmarks, "edges": edges},
    ).json()
    annotations = [
        {
            "id": f"control-{index}",
            "landmark_id": item["id"],
            "semantic_label": item["name"],
            "occurrence_index": int(index == 2),
            "x": 10 + index * 5,
            "y": 12,
            "source": "manual",
            "status": "occluded" if index == 2 else "visible",
        }
        for index, item in enumerate(landmarks)
    ]
    track = client.post(
        f"/api/v1/videos/{video['id']}/tracks",
        json={
            "label_class_id": source["label_classes"][0]["id"],
            "pose_schema_binding": {
                "schema_id": schema["id"],
                "schema_revision": 1,
                "content_hash": schema["content_hash"],
            },
            "keyframes": [{"frame": 0, "bbox": [5, 5, 25, 24], "pose_observations": annotations}],
        },
    )
    assert track.status_code == 201, track.text
    exported = client.get(f"/api/v1/videos/{video['id']}/pose-interoperability/export?format={fmt}")
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(io.BytesIO(exported.content)) as bundle:
        if fmt == "coco":
            filename = next(n for n in bundle.namelist() if n.endswith(".coco.json"))
            assert json.loads(bundle.read(filename))["categories"][0]["skeleton"] == [
                [2, 1],
                [2, 3],
            ]
        if fmt == "ultralytics_pose":
            header = yaml.safe_load(bundle.read("data.yaml"))
            assert header["reefvision_skeleton_edges"] == [[1, 0], [1, 2]]
    received = client.post(
        f"/api/v1/videos/{target['id']}/pose-interoperability/import",
        params={"format": fmt, "label_class_id": destination["label_classes"][0]["id"]},
        files={"file": ("poses.zip", exported.content, "application/zip")},
    )
    assert received.status_code == 201, received.text
    imported = client.get(f"/api/v1/pose-schemas/{received.json()['pose_schema_id']}").json()
    revision = imported["revisions"][0]
    assert revision["content_hash"] == schema["content_hash"]
    assert revision["landmarks"] == schema["landmarks"] and revision["edges"] == edges
    [row] = client.get(f"/api/v1/videos/{target['id']}/tracks").json()
    assert row["status"] == "imported_review_required"
    assert row["metadata_json"]["pose_landmark_schema"]["edges"] == edges
    observed = row["keyframes_json"][0]["pose_observations"]
    assert [o["landmark_id"] for o in observed] == [item["id"] for item in landmarks]
    assert [o["status"] for o in observed] == ["visible", "visible", "occluded"]


def test_frozen_skeleton_exports_use_the_bound_revision(client: TestClient, tmp_path: Path) -> None:
    project = create_project(client, "Frozen pose")
    schema = client.post(
        f"/api/v1/projects/{project['id']}/pose-schemas",
        json={
            "name": "Targets",
            "landmarks": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
            "edges": [{"from_id": "b", "to_id": "a"}],
        },
    ).json()
    _, frozen = _frozen_recording(
        client,
        project_id=project["id"],
        label_id=project["label_classes"][0]["id"],
        schema=schema,
        video_bytes=target_video(tmp_path, 11),
        name="Pinned markers",
    )
    url = f"/api/v1/pose-training-datasets/{frozen['id']}/export"
    for fmt in ("coco", "ultralytics_pose"):
        response = client.get(url, params={"format": fmt})
        assert response.status_code == 200, response.text
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            if fmt == "coco":
                doc = json.loads(archive.read("annotations/instances_pose.json"))
                assert doc["categories"][0]["skeleton"] == [[2, 1]]
            else:
                doc = yaml.safe_load(archive.read("data.yaml"))
                assert doc["reefvision_skeleton_edges"] == [[1, 0]]


@pytest.mark.parametrize("edge", [[0, 1], [1, 3], [1, 1], [True, 2], [1.5, 2]])
def test_invalid_external_coco_skeleton_is_rejected(tmp_path: Path, edge: list[object]) -> None:
    path = tmp_path / "invalid.json"
    path.write_text(
        json.dumps(
            {
                "categories": [
                    {"id": 1, "name": "Test", "keypoints": ["A", "B"], "skeleton": [edge]}
                ],
                "images": [],
                "annotations": [],
            }
        )
    )
    with pytest.raises(ValidationError, match="skeleton"):
        read_text(path, "coco")


def test_external_coco_uses_ordered_slots_and_rejects_mixed_graphs(tmp_path: Path) -> None:
    path = tmp_path / "external.json"
    category = {
        "id": 1,
        "name": "Test",
        "keypoints": ["Upper jaw", "Lower jaw"],
        "skeleton": [[2, 1]],
    }
    content = {
        "categories": [category],
        "images": [{"id": 1, "file_name": "source.png", "width": 100, "height": 100}],
        "annotations": [
            {"id": 1, "image_id": 1, "category_id": 1, "keypoints": [8, 10, 2, 8, 13, 2]}
        ],
    }
    path.write_text(json.dumps(content))
    labels = read_text(path, "coco")
    assert labels.skeletons[0].edge_inds == [[1, 0]]
    schema = PoseInteroperabilityService._imported_schema(labels)
    assert schema.definition is not None
    assert schema.definition["edges"] == [{"from_id": "point_1", "to_id": "point_0"}]
    content["categories"].append({**category, "id": 2, "skeleton": []})
    path.write_text(json.dumps(content))
    with pytest.raises(ValidationError, match="incompatible skeletons"):
        read_text(path, "coco")
