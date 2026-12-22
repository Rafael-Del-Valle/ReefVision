"""The first native study can start from reviewed source pixels without a model."""

from io import BytesIO
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from reefvision.db.models import PoseTrainingDataset, PoseTrainingDatasetItem
from reefvision.domain.errors import ConflictError, ValidationError
from reefvision.services.pose_evaluation import PoseEvaluationService
from reefvision.services.pose_holdouts import protect_existing_guided_holdouts
from reefvision.services.pose_training_datasets import PoseTrainingDatasetService
from reefvision.tests.test_images import create_project, import_one


def test_manual_pose_source_freezes_without_model_and_retains_recorded_groups(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = create_project(client)
    scope = "/api/v1/projects/" + project["id"]
    schema = client.post(
        scope + "/pose-schemas",
        json={
            "name": "Anatomy",
            "landmarks": [{"id": "eye", "name": "Eye"}, {"id": "tail", "name": "Tail"}],
            "edges": [],
        },
    ).json()
    contents = BytesIO()
    Image.new("RGB", (72, 48), (120, 55, 50)).save(contents, format="PNG")
    image = import_one(client, project["id"], filename="specimen.png", content=contents.getvalue())[
        "successful"
    ][0]["image_id"]
    video = client.post(scope + "/images/" + image + "/pose-source").json()
    track = client.post(
        "/api/v1/videos/" + video["id"] + "/tracks",
        json={
            "label_class_id": project["label_classes"][0]["id"],
            "status": "verified",
            "keyframes": [
                {
                    "frame": 0,
                    "bbox": [6, 6, 50, 25],
                    "pose_observations": [
                        {
                            "id": landmark,
                            "landmark_id": landmark,
                            "semantic_label": label,
                            "occurrence_index": 0,
                            "x": x,
                            "y": 15,
                            "status": "visible",
                            "source": "manual",
                        }
                        for landmark, label, x in [("eye", "Eye", 12), ("tail", "Tail", 46)]
                    ],
                }
            ],
            "pose_schema_binding": {
                "schema_id": schema["id"],
                "schema_revision": schema["revision"],
                "content_hash": schema["content_hash"],
            },
        },
    )
    assert track.status_code == 201, track.text
    saved = track.json()
    assert saved["metadata_json"]["pose_landmark_schema"]["schema_id"] == schema["id"]
    body = {
        "role": "training",
        "tracks": [
            {"track_id": saved["id"], "revision": saved["revision"], "animal_id": "animal-1"}
        ],
        "recording_id": "dive-1",
        "reviewed_by": "analyst",
        "confirmed": True,
    }
    route = scope + "/videos/" + video["id"] + "/manual-pose-dataset"
    assert client.post(route, json={**body, "confirmed": False}).status_code in (400, 422)

    def cannot_finish(*args: object, **kwargs: object) -> None:
        raise ConflictError("Simulated storage failure after candidate verification")

    with monkeypatch.context() as m:
        m.setattr(PoseTrainingDatasetService, "create_from_round", cannot_finish)
        assert client.post(route, json=body).status_code == 409
    assert not client.get(scope + "/manual-pose-cohorts").json()
    assert not client.get(
        scope + "/pose-active-learning-rounds", params={"video_id": video["id"]}
    ).json()
    dataset = client.post(route, json=body)
    assert dataset.status_code == 201, dataset.text
    assert dataset.json()["item_count"] == 1
    app = cast(FastAPI, client.app)
    with Session(app.state.engine) as session:
        snapshot = session.get(PoseTrainingDataset, dataset.json()["id"])
        assert snapshot is not None
        rows = list(
            session.scalars(
                select(PoseTrainingDatasetItem).where(
                    PoseTrainingDatasetItem.dataset_id == snapshot.id
                )
            )
        )
        verifier = PoseEvaluationService(session, app.state.settings)
        verifier._validate_frozen_dataset(snapshot, rows)
        saved_provenance = rows[0].acquisition_provenance_json
        rows[0].acquisition_provenance_json = {
            **saved_provenance,
            "pose_still_source": {
                **saved_provenance["pose_still_source"],
                "image_sha256": "0" * 64,
            },
        }
        with pytest.raises(ValidationError, match="integrity check failed"):
            verifier._validate_frozen_dataset(snapshot, rows)
        rows[0].acquisition_provenance_json = saved_provenance
        with pytest.raises(ValidationError, match="historical training"):
            protect_existing_guided_holdouts(
                session, app.state.settings, project["id"], {"evaluation": snapshot}
            )

    assert [
        (r["role"], r["dataset"]["id"]) for r in client.get(scope + "/manual-pose-cohorts").json()
    ] == [("training", dataset.json()["id"])]
    assert client.post(route, json=body).json()["id"] == dataset.json()["id"]
    item = client.get("/api/v1/pose-training-datasets/" + dataset.json()["id"] + "/items").json()[0]
    assert item["source_models_json"] == []
    assert item["acquisition_provenance_json"]["source_grouping"] == {
        "animal_id": "animal-1",
        "recording_id": "dive-1",
    }
    assert client.post(route, json={**body, "role": "evaluation"}).status_code in (400, 409)

    progress = client.get(
        scope + "/study-progress", params={"task": "pose", "intent": "train"}
    ).json()
    assert (
        progress["schema_count"],
        progress["media_count"],
        progress["reviewed_count"],
        progress["reviewed_groups"],
    ) == (1, 1, 1, 1)
    assert progress["dataset_id"] == dataset.json()["id"] and progress["split_counts"] == {
        "training": 1
    }
    assert progress["round_id"] is None and progress["model_id"] is None
    other = create_project(client)
    foreign = client.get(
        "/api/v1/projects/" + other["id"] + "/study-progress",
        params={"task": "pose", "intent": "train", "dataset_id": dataset.json()["id"]},
    )
    assert foreign.status_code == 404


def test_pose_improvement_progress_pins_incumbent_round_candidate_and_inference(
    client: TestClient, tmp_path: Path
) -> None:
    from reefvision.db.models import Job, ModelRegistration, PoseActiveLearningRound, TrainingRun
    from reefvision.tests.test_pose_training_frame_leakage_workers import _frozen_split

    project, cohort, other = _frozen_split(client, tmp_path, overlapping=False)
    project_id = project["id"]
    app = cast(FastAPI, client.app)
    pixels = BytesIO()
    Image.new("RGB", (64, 48), "purple").save(pixels, format="PNG")
    image_id = import_one(client, project_id, filename="unseen.png", content=pixels.getvalue())[
        "successful"
    ][0]["image_id"]
    fresh_video = client.post(
        f"/api/v1/projects/{project_id}/images/{image_id}/pose-source"
    ).json()["id"]
    with Session(app.state.engine) as session:
        models = [
            ModelRegistration(
                project_id=project_id,
                purpose="detector",
                display_name=name,
                source_filename=name,
                managed_path=name,
                sha256=str(i) * 64,
                file_size_bytes=12,
                framework="pytorch",
                task="pose",
                provider_name="reefpose",
                provider_version="fixture",
            )
            for i, name in enumerate(["Incumbent", "Other", "Candidate"], 1)
        ]
        session.add_all(models)
        session.flush()
        incumbent, foreign, candidate = [m.id for m in models]
        source = session.get(PoseActiveLearningRound, cohort["source_round_id"])
        assert source
        source.model_ids_json = [incumbent]
        run = TrainingRun(
            project_id=project_id,
            task="pose",
            dataset_manifest_sha256=cohort["manifest_sha256"],
            split_manifest_sha256="f" * 64,
            provider_id="reefpose",
            architecture="reefpose",
            initial_checkpoint_source="registered",
            initial_checkpoint_model_id=incumbent,
            registered_model_id=candidate,
            device="cpu",
            precision="fp32",
            run_name="Candidate A",
        )
        session.add(run)
        session.flush()
        training = Job(
            project_id=project_id,
            job_type="training",
            status="succeeded",
            request_json={
                "training_run_id": run.id,
                "guided_reefpose": {
                    "round_id": source.id,
                    "training_dataset_id": cohort["id"],
                    "evaluation_dataset_id": other["id"],
                    "seed_model_id": incumbent,
                },
            },
        )
        scoring = Job(
            project_id=project_id,
            job_type="pose_evaluation",
            status="succeeded",
            request_json={
                "guided_round_id": source.id,
                "evaluation_dataset_id": other["id"],
                "model_ids": [incumbent, foreign],
            },
        )
        old_inference = Job(
            project_id=project_id,
            job_type="video_tracking",
            status="succeeded",
            request_json={"model_id": incumbent},
        )
        training_source_run = Job(
            project_id=project_id,
            job_type="video_tracking",
            status="succeeded",
            request_json={"model_id": candidate, "video_id": source.video_id},
        )
        session.add_all([training, scoring, old_inference, training_source_run])
        session.commit()
        round_id = source.id
    scope = "/api/v1/projects/" + project_id + "/study-progress"

    def progress(model: str | None = None) -> dict[str, Any]:
        response = client.get(
            scope,
            params={"task": "pose", "intent": "improve", **({"model_id": model} if model else {})},
        )
        assert response.status_code == 200
        return cast(dict[str, Any], response.json())

    assert progress()["model_id"] is None
    assert progress(foreign)["train_run_id"] is None
    pinned = progress(incumbent)
    assert (
        pinned["incumbent_id"],
        pinned["candidate_id"],
        pinned["round_id"],
        pinned["model_id"],
    ) == (incumbent, candidate, round_id, candidate)
    assert pinned["evaluation_id"] is None and pinned["inference_id"] is None
    with Session(app.state.engine) as session:
        correct = Job(
            project_id=project_id,
            job_type="pose_evaluation",
            status="succeeded",
            request_json={
                "guided_round_id": round_id,
                "evaluation_dataset_id": other["id"],
                "model_ids": [candidate, incumbent],
            },
        )
        fresh = Job(
            project_id=project_id,
            job_type="video_tracking",
            status="succeeded",
            request_json={"model_id": candidate, "video_id": fresh_video},
        )
        session.add_all([correct, fresh])
        session.commit()
        evaluation_id, inference_id = correct.id, fresh.id
    qualified = progress(incumbent)
    assert (qualified["evaluation_id"], qualified["inference_id"]) == (evaluation_id, inference_id)

    def import_scope(model: str) -> dict[str, Any]:
        response = client.get(scope, params={"task": "pose", "intent": "import", "model_id": model})
        assert response.status_code == 200
        return cast(dict[str, Any], response.json())

    assert import_scope(foreign)["schema_count"] > 0
    assert not import_scope(foreign)["model_schema_confirmed"]
    binding = client.put(
        f"/api/v1/models/{foreign}/pose-landmark-schema",
        json={"groups": [{"name": "tip", "count": 1}]},
    )
    assert binding.status_code == 200, binding.text
    assert import_scope(foreign)["model_schema_confirmed"]
    assert not import_scope(incumbent)["model_schema_confirmed"]
