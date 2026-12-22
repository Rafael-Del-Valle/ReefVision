"""Controlled researcher decisions following real native prediction in acceptance."""

from typing import Any, cast

from fastapi import FastAPI
from fastapi.testclient import TestClient

from reefvision.config import Settings
from reefvision.jobs.video_tracking import process_video_tracking_job
from reefvision.tests.test_pose_training_frame_leakage_workers import _checked


def predict_and_review(
    client: TestClient,
    settings: Settings,
    project: dict[str, Any],
    *,
    clip: bytes,
    name: str,
    seed: str,
    schema: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    project_id = project["id"]
    video = _checked(
        client.post(
            f"/api/v1/projects/{project_id}/imports/videos",
            files={"file": (name + ".mp4", clip, "video/mp4")},
        ),
        201,
    )
    job = _checked(
        client.post(
            f"/api/v1/videos/{video['id']}/tracking-jobs",
            json={"model_id": seed, "confidence": 0, "device": "cpu", "minimum_track_frames": 1},
        ),
        200,
    )
    assert process_video_tracking_job(
        settings, cast(FastAPI, client.app).state.session_factory, job["id"]
    )
    finished = _checked(client.get(f"/api/v1/jobs/{job['id']}"), 200)
    assert finished["status"] == "succeeded", finished.get("error_message")
    tracks = _checked(client.get(f"/api/v1/videos/{video['id']}/tracks"), 200)
    track = max(
        (t for t in tracks if t["source_model_id"] == seed), key=lambda t: len(t["keyframes_json"])
    )
    assert len(track["keyframes_json"]) >= 2
    round_ = _checked(
        client.post(
            f"/api/v1/projects/{project_id}/pose-active-learning-rounds",
            json={
                "name": name,
                "video_id": video["id"],
                "track_ids": [track["id"]],
                "model_ids": [seed],
                "grouping": {"recording_id": name, "animal_id": "controlled-" + name},
                "selection_mode": "uncertainty_diverse",
                "requested_size": 4,
                "minimum_frame_spacing": 0,
            },
        ),
        201,
    )
    route = f"/api/v1/pose-active-learning-rounds/{round_['id']}"
    candidates = _checked(client.get(route + "/candidates"), 200)
    assert len(candidates) >= 2
    premature = client.post(route + "/training-dataset", json={"name": name})
    assert premature.status_code == 400 and "verify at least one pose" in premature.text, (
        premature.text
    )

    def review(candidate: dict[str, Any], action: str) -> dict[str, Any]:
        return _checked(
            client.put(
                f"/api/v1/pose-active-learning-candidates/{candidate['id']}/review",
                json={"action": action, "reviewed_by": "controlled fixture researcher"},
            ),
            200,
        )

    review(candidates[-1], "skip")
    selected = candidates[:-1]
    for c in selected:
        review(c, "start_review")
    keyframes = track["keyframes_json"]
    for frame in keyframes:
        frame["bbox"] = [20, 16, 32, 26]
        frame["pose_observations"] = [
            {
                "id": f"{k}-{frame['frame']}",
                "landmark_id": k,
                "semantic_label": label,
                "occurrence_index": 0,
                "x": x,
                "y": 24,
                "status": "occluded" if k == "b" and frame["frame"] % 2 else "visible",
                "source": "corrected",
            }
            for k, label, x in (("a", "A", 26), ("b", "B", 43))
        ]
    corrected = _checked(
        client.put(
            f"/api/v1/video-tracks/{track['id']}",
            json={
                "base_revision": track["revision"],
                "label_class_id": track["label_class_id"],
                "status": "verified",
                "pose_schema_binding": {
                    "schema_id": schema["id"],
                    "schema_revision": schema["revision"],
                    "content_hash": schema["content_hash"],
                },
                "keyframes": keyframes,
            },
        ),
        200,
    )
    for c in selected:
        review(c, "verify")
    frozen = _checked(
        client.post(
            route + "/training-dataset",
            json={"name": name, "created_by": "controlled fixture researcher"},
        ),
        201,
    )
    assert frozen["item_count"] == len(selected)
    return frozen, {
        "tracking_job_id": job["id"],
        "tracking_model_id": seed,
        "recording_id": video["id"],
        "source_sha256": video["sha256"],
        "model_track_revision": track["revision"],
        "corrected_track_revision": corrected["revision"],
        "reviewed": len(selected),
        "skipped": 1,
        "selection_sha256": round_["selection_sha256"],
    }
