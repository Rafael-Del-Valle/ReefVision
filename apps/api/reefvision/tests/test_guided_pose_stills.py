import hashlib
import io
import zipfile
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

from reefvision.tests.test_images import create_project, import_one
from reefvision.tests.test_pose_training_frame_leakage_workers import _checked


def test_gallery_still_preserves_pixels_and_distinct_animals(client: TestClient) -> None:
    project = create_project(client)
    pid = project["id"]
    schema = _checked(
        client.post(
            f"/api/v1/projects/{pid}/pose-schemas",
            json={
                "name": "Custom anatomy",
                "landmarks": [{"id": "eye", "name": "Eye"}, {"id": "tail", "name": "Tail"}],
                "edges": [{"from_id": "eye", "to_id": "tail"}],
            },
        ),
        201,
    )
    assert schema["edges"] == [{"from_id": "eye", "to_id": "tail"}]
    pixels = bytes((i * 37) % 251 for i in range(95 * 53 * 3))
    image = Image.frombytes("RGB", (95, 53), pixels)
    raw = io.BytesIO()
    image.save(raw, format="PNG")
    imported = import_one(client, pid, filename="two-animals.png", content=raw.getvalue())
    iid = imported["successful"][0]["image_id"]
    route = f"/api/v1/projects/{pid}/images/{iid}/pose-source"
    video = _checked(client.post(route), 200)
    assert (_checked(client.post(route), 200)["id"], video["frame_count"]) == (video["id"], 1)
    provenance = video["metadata_json"]["pose_still_source"]
    assert provenance["rgb_sha256"] == hashlib.sha256(pixels).hexdigest()
    assert provenance["image_sha256"] == hashlib.sha256(raw.getvalue()).hexdigest()
    assert provenance["source_time_seconds"] is None and provenance["image_id"] == iid
    track_ids = []
    for individual, x in enumerate((10, 55)):
        payload: dict[str, Any] = {
            "label_class_id": project["label_classes"][0]["id"],
            "status": "verified",
            "keyframes": [
                {
                    "frame": 0,
                    "bbox": [x, 8, 25, 26],
                    "pose_observations": [
                        {
                            "id": f"{k}-{individual}",
                            "landmark_id": k,
                            "semantic_label": label,
                            "occurrence_index": 0,
                            "x": x + offset,
                            "y": 15,
                            "status": "occluded" if k == "tail" and individual else "visible",
                            "source": "manual",
                        }
                        for k, label, offset in (("eye", "Eye", 4), ("tail", "Tail", 19))
                    ],
                }
            ],
        }
        track = _checked(client.post(f"/api/v1/videos/{video['id']}/tracks", json=payload), 201)
        track = _checked(
            client.put(
                f"/api/v1/video-tracks/{track['id']}",
                json={
                    **payload,
                    "base_revision": track["revision"],
                    "pose_schema_binding": {
                        "schema_id": schema["id"],
                        "schema_revision": schema["revision"],
                        "content_hash": schema["content_hash"],
                    },
                },
            ),
            200,
        )
        _checked(
            client.post(f"/api/v1/video-tracks/{track['id']}/pose-temporal-associations", json={}),
            200,
        )
        track_ids.append(track["id"])
    round_ = _checked(
        client.post(
            f"/api/v1/projects/{pid}/pose-active-learning-rounds",
            json={
                "name": "Two animals in one still",
                "video_id": video["id"],
                "track_ids": track_ids,
                "requested_size": 2,
                "minimum_frame_spacing": 0,
            },
        ),
        201,
    )
    base = f"/api/v1/pose-active-learning-rounds/{round_['id']}"
    candidates = _checked(client.get(base + "/candidates"), 200)
    assert {c["video_track_id"] for c in candidates} == set(track_ids)
    assert all(
        "motion_anomaly" not in c["score_components_json"]
        and "association_uncertainty" not in c["score_components_json"]
        for c in candidates
    )
    for c in candidates:
        _checked(
            client.put(
                f"/api/v1/pose-active-learning-candidates/{c['id']}/review",
                json={"action": "verify", "reviewed_by": "controlled still researcher"},
            ),
            200,
        )
    snapshot = _checked(
        client.post(base + "/training-dataset", json={"name": "Two verified individuals"}), 201
    )
    assert snapshot["item_count"] == 2
    assert (
        client.get(f"/api/v1/pose-training-datasets/{snapshot['id']}/export?format=nwb").status_code
        == 400
    )
    export = client.get(f"/api/v1/pose-training-datasets/{snapshot['id']}/export?format=coco")
    assert export.status_code == 200, export.text
    with zipfile.ZipFile(io.BytesIO(export.content)) as package:
        frames = [entry for entry in package.namelist() if entry.endswith(".png")]
        assert len(frames) == 1
        with Image.open(io.BytesIO(package.read(frames[0]))) as recovered:
            assert recovered.convert("RGB").tobytes() == pixels
