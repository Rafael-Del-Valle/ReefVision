from pathlib import Path
from typing import cast

from fastapi import FastAPI
from fastapi.testclient import TestClient

from reefvision.config import Settings
from reefvision.db.models import Job
from reefvision.jobs.pose_evaluation import process_pose_evaluation_job
from reefvision.jobs.pose_training import process_pose_training_job
from reefvision.tests.test_pose_training_frame_leakage_workers import (
    _frozen_recording,
    _frozen_split,
    _generated_mp4,
    _native_training_config,
)


def test_guided_training_reserves_historical_evaluation_and_resumes(
    client: TestClient, tmp_path: Path
) -> None:
    project, training, validation = _frozen_split(client, tmp_path, overlapping=False)
    project_id = project["id"]
    _, evaluation = _frozen_recording(
        client,
        project_id=project_id,
        label_id=project["label_classes"][0]["id"],
        schema={
            "id": training["pose_schema_id"],
            "revision": training["pose_schema_revision"],
            "content_hash": training["pose_schema_content_hash"],
        },
        video_bytes=_generated_mp4(tmp_path, variant=95),
        name="independent-evaluation",
    )
    route = f"/api/v1/pose-active-learning-rounds/{training['source_round_id']}/guided"
    payload = {
        "training_dataset_id": training["id"],
        "validation_dataset_id": validation["id"],
        "evaluation_dataset_id": evaluation["id"],
        "training_config": _native_training_config(),
        "device": "cpu",
        "random_seed": 101,
    }
    app = cast(FastAPI, client.app)
    with app.state.session_factory() as session:
        historical = Job(
            project_id=project_id,
            job_type="pose_evaluation",
            status="succeeded",
            request_json={"evaluation_dataset_id": training["id"]},
        )
        session.add(historical)
        session.commit()
        old_id = historical.id
    response = client.post(route + "/training", json=payload)
    assert response.status_code == 400, response.text
    assert "historical evaluation" in response.json()["detail"].lower()
    with app.state.session_factory() as session:
        session.delete(session.get(Job, old_id))
        session.commit()
    response = client.post(route + "/training", json=payload)
    assert response.status_code == 202, response.text
    state = response.json()
    assert state["training_status"] == "queued"
    assert state["evaluation_dataset_id"] == evaluation["id"]
    assert client.get(route).json() == state
    assert (
        client.post(route + "/training", json=payload).json()["training_job_id"]
        == state["training_job_id"]
    )


def test_three_native_guided_rounds(
    client: TestClient, test_settings: Settings, tmp_path: Path
) -> None:
    import json
    import os

    from reefvision.main import create_app
    from reefvision.tests.reefpose.guided_landmark_media import target_video
    from reefvision.tests.test_images import create_project

    project = create_project(client)
    project_id = project["id"]
    schema = client.post(
        f"/api/v1/projects/{project_id}/pose-schemas",
        json={
            "name": "Preregistered red and green targets",
            "landmarks": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}],
            "edges": [{"from_id": "a", "to_id": "b"}],
        },
    ).json()

    def freeze(name: str, variant: int):
        return _frozen_recording(
            client,
            project_id=project_id,
            label_id=project["label_classes"][0]["id"],
            schema=schema,
            video_bytes=target_video(tmp_path, variant),
            name=name,
        )[1]

    training = freeze("bootstrap training", 0)
    validation = freeze("validation recording", 50)
    evaluation = freeze("held-for-evaluation", 111)
    factory = cast(FastAPI, client.app).state.session_factory
    from reefvision.schemas.models import RegisterModelFromRunRequest
    from reefvision.services.semantic_models import SemanticModelService
    from reefvision.services.workflow_pose_training import create_pose_workflow_training_result
    from reefvision.tests.reefpose.guided_acquisition_fixture import predict_and_review

    with factory() as session:
        bootstrap = create_pose_workflow_training_result(
            session,
            test_settings,
            project_id=project_id,
            dataset_payload={"dataset_id": training["id"]},
            validation_dataset_payload={"dataset_id": validation["id"]},
            parameters={
                "provider_id": "reefpose",
                "architecture": "reefpose-s",
                "device": "cpu",
                "random_seed": 91,
                "training_config": {
                    **_native_training_config(),
                    "epochs": 160,
                    "batch": 4,
                    "base_channels": 16,
                    "fpn_channels": 32,
                    "learning_rate": 0.002,
                },
            },
        )
        seed = (
            SemanticModelService(session, test_settings)
            .register_model_from_run(
                project_id,
                RegisterModelFromRunRequest(training_run_id=bootstrap["training_run_id"]),
            )
            .id
        )
    active = None
    results = []
    for cycle, variant in enumerate((12, 24, 130), start=1):
        training, acquisition = predict_and_review(
            client,
            test_settings,
            project,
            clip=target_video(tmp_path, variant),
            name=f"review-round-{cycle}",
            seed=active or seed,
            schema=schema,
        )
        route = f"/api/v1/pose-active-learning-rounds/{training['source_round_id']}/guided"
        payload = {
            "training_dataset_id": training["id"],
            "validation_dataset_id": validation["id"],
            "evaluation_dataset_id": evaluation["id"],
            "seed_model_id": active or seed,
            "device": "cpu",
            "training_config": {"epochs": 1, "batch": 2, "learning_rate": 0.0001},
            "random_seed": cycle,
            "promotion_criteria": {"minimum_pck_at_point_one": 0.8 if cycle == 2 else 0.5},
        }
        queued = client.post(route + "/training", json=payload)
        assert queued.status_code == 202, queued.text
        assert process_pose_training_job(test_settings, factory, queued.json()["training_job_id"])
        comparison = client.post(route + "/comparison")
        assert comparison.status_code == 202, comparison.text
        assert process_pose_evaluation_job(
            test_settings, factory, comparison.json()["comparison_job_id"]
        )
        state = client.get(route).json()
        assert state["comparison_status"] == "succeeded", state
        report = state["report"]
        assert report["models"] and not report["exclusions"], report
        decision = "retain" if cycle == 2 else "activate"
        if cycle == 2:
            assert not state["promotion_gate"]["eligible"]
            blocked = client.post(
                route + "/decision",
                json={
                    "action": "activate",
                    "expected_active_model_id": active,
                    "reviewed_by": "researcher",
                    "reason": "Verify the tighter preregistered PCK criterion is enforced",
                },
            )
            assert blocked.status_code == 400 and "PCK" in blocked.text
            assert client.get(route).json()["active_model_id"] == active
        else:
            assert state["promotion_gate"]["eligible"]
        saved = client.post(
            route + "/decision",
            json={
                "action": decision,
                "expected_active_model_id": active,
                "reviewed_by": "controlled-test researcher",
                "reason": "Controlled workflow decision after inspecting holdout",
            },
        )
        assert saved.status_code == 200, saved.text
        prior = active
        active = saved.json()["active_model_id"]
        assert active == (prior if decision == "retain" else state["candidate_model_id"])
        if cycle == 3:
            restored = client.post(
                route + "/decision",
                json={
                    "action": "rollback",
                    "expected_active_model_id": active,
                    "reviewed_by": "controlled-test researcher",
                    "reason": "Verify reactivation of the previous checkpoint",
                },
            )
            assert restored.status_code == 200, restored.text
            assert restored.json()["active_model_id"] == prior
        state = client.get(route).json()
        restarted = create_app(test_settings)
        with TestClient(restarted) as new_client:
            assert new_client.get(route).json() == state
        restarted.state.engine.dispose()
        results.append({"acquisition": acquisition, **state})
    if target := os.environ.get("REEFVISION_POSE_ACCEPTANCE_RECEIPT"):
        Path(target).write_text(json.dumps(results, indent=2), encoding="utf-8")
