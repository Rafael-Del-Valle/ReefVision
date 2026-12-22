from datetime import UTC, datetime
from io import BytesIO
from typing import cast
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from reefvision.db.models import (
    ActiveLearningRound,
    DatasetVersion,
    DatasetVersionItem,
    ImageAsset,
    Job,
    ModelRegistration,
    ReviewQueue,
    TrainingDraft,
    TrainingRun,
)


def test_guide_requires_a_model_choice_and_excludes_scoring_inference(client: TestClient) -> None:
    project_id = client.post("/api/v1/projects", json={"name": "Multiple models"}).json()["id"]
    app = cast(FastAPI, client.app)
    with app.state.session_factory() as session:
        models = [
            ModelRegistration(
                project_id=project_id,
                purpose="detector",
                display_name=name,
                source_filename=name,
                managed_path=name,
                sha256=digit * 64,
                file_size_bytes=12,
                framework="ultralytics",
                task="detect",
                provider_name="ultralytics",
                provider_version="fixture",
            )
            for name, digit in (("one.pt", "1"), ("two.pt", "2"))
        ]
        session.add_all(models)
        session.flush()
        model_id = models[0].id
        session.add(
            Job(
                project_id=project_id,
                job_type="inference",
                status="succeeded",
                request_json={"model_id": model_id, "evaluation_only": True},
            )
        )
        session.commit()
    url = f"/api/v1/projects/{project_id}/study-progress?task=detect&intent=import"
    assert client.get(url).json()["model_id"] is None
    progress = client.get(url + "&model_id=" + model_id).json()
    assert progress["model_id"] == model_id
    assert progress["inference_status"] is None
    response = client.patch(
        f"/api/v1/projects/{project_id}",
        json={"study_preferences": {"task": "segment", "intent": "improve", "model_id": model_id}},
    )
    assert response.status_code == 404


def test_study_choices_are_saved_on_project_and_can_be_disabled(client: TestClient) -> None:
    choice = {"task": "segment", "intent": "train"}
    project = client.post(
        "/api/v1/projects", json={"name": "New researcher", "study_preferences": choice}
    ).json()
    url = "/api/v1/projects/" + project["id"]
    assert client.get(url).json()["study_preferences"]["task"] == "segment"
    assert (
        client.patch(url, json={"study_preferences": {"task": "pose", "intent": "import"}}).json()[
            "study_preferences"
        ]["intent"]
        == "import"
    )
    assert client.patch(url, json={"study_preferences": None}).is_success
    assert client.get(url).json()["study_preferences"] is None


def test_improvement_follows_the_rounds_frozen_parent_and_prepared_draft(
    client: TestClient,
) -> None:
    project = client.post("/api/v1/projects", json={"name": "Two frozen studies"}).json()["id"]
    app = cast(FastAPI, client.app)
    with app.state.session_factory() as session:
        versions = [
            DatasetVersion(
                project_id=project,
                version_number=i,
                name=name,
                status="complete",
                requested_split_method="grouped",
                resolved_split_method="grouped",
                manifest_sha256=str(i) * 64,
                reefvision_version="2.0",
                schema_version="1",
                annotation_count=4,
            )
            for i, name in enumerate(("Reef A", "Reef B", "Successor A", "Successor B"), 1)
        ]
        queue = ReviewQueue(
            project_id=project, scope_type="project", formula_id="hybrid", formula_version="1"
        )
        incumbent = ModelRegistration(
            project_id=project,
            purpose="detector",
            task="detect",
            display_name="Incumbent",
            source_filename="coral.pt",
            managed_path="coral.pt",
            sha256="a" * 64,
            file_size_bytes=12,
            framework="ultralytics",
            provider_name="ultralytics",
            provider_version="test",
        )
        candidate = ModelRegistration(
            project_id=project,
            purpose="detector",
            task="detect",
            display_name="Improved",
            source_filename="improved.pt",
            managed_path="improved.pt",
            sha256="e" * 64,
            file_size_bytes=12,
            framework="ultralytics",
            provider_name="ultralytics",
            provider_version="test",
        )
        session.add_all([*versions, queue, incumbent, candidate])
        session.flush()
        parent_a, parent_b, successor_a, successor_b = [v.id for v in versions]
        drafts = [
            TrainingDraft(project_id=project, name="Improvement draft", dataset_version_id=child)
            for child in (successor_a, successor_b)
        ]
        session.add_all(drafts)
        session.flush()
        rounds = [
            ActiveLearningRound(
                project_id=project,
                name="Study " + str(i),
                strategy="hybrid",
                review_queue_id=queue.id,
                requested_size=1,
                selected_count=1,
                selection_sha256=str(i) * 64,
                created_at=datetime(2025, 1, i, tzinfo=UTC),
                strategy_config_json={
                    "guided": {
                        "task": "detect",
                        "incumbent_model_id": incumbent.id,
                        "training_parent_version_id": parent,
                    }
                },
                feedback_summary_json={
                    "guided_training": {
                        "training_dataset_version_id": child,
                        "training_draft_id": drafts[i - 1].id,
                    }
                },
            )
            for i, (parent, child) in enumerate(
                ((parent_a, successor_a), (parent_b, successor_b)), 1
            )
        ]
        # A used its guided draft. B has only a manual fit on its successor and incumbent.
        runs = [
            TrainingRun(
                project_id=project,
                task="detect",
                dataset_version_id=child,
                draft_id=draft_id,
                initial_checkpoint_model_id=incumbent.id,
                initial_checkpoint_source="registered_model",
                registered_model_id=candidate.id if draft_id else None,
                dataset_manifest_sha256="1" * 64,
                split_manifest_sha256="2" * 64,
                provider_id="ultralytics",
                architecture="yolo",
                device="cpu",
                precision="fp32",
                run_name="Completed fit",
                status="completed",
            )
            for child, draft_id in ((successor_a, drafts[0].id), (successor_b, None))
        ]
        session.add_all([*rounds, *runs])
        session.commit()
        model_id, round_a, round_b = incumbent.id, rounds[0].id, rounds[1].id
        run_a = runs[0].id
    url = (
        f"/api/v1/projects/{project}/study-progress?task=detect&intent=improve&model_id={model_id}"
    )
    explicit_a = client.get(url + "&dataset_id=" + parent_a).json()
    explicit_b = client.get(url + "&dataset_id=" + parent_b).json()
    implicit = client.get(url).json()
    no_round = client.get(url + "&dataset_id=" + successor_a).json()
    assert (explicit_a["dataset_id"], explicit_a["round_id"], explicit_a["round_dataset_id"]) == (
        parent_a,
        round_a,
        successor_a,
    )
    assert explicit_a["train_run_id"] == run_a
    assert explicit_a["inference_training_dataset_id"] == successor_a
    for selected in (explicit_b, implicit):
        assert (selected["dataset_id"], selected["round_id"], selected["round_dataset_id"]) == (
            parent_b,
            round_b,
            successor_b,
        )
        assert selected["train_run_id"] is None
    assert no_round["dataset_id"] == successor_a
    assert no_round["round_id"] is None and no_round["round_dataset_id"] is None


def test_study_progress_uses_project_truth_and_rejects_stale_selections(client: TestClient) -> None:
    project = client.post("/api/v1/projects", json={"name": "Corals"}).json()["id"]
    other = client.post("/api/v1/projects", json={"name": "Fish"}).json()["id"]
    root = f"/api/v1/projects/{project}"
    image = BytesIO()
    Image.new("RGB", (20, 20), "green").save(image, format="PNG")
    assert client.post(
        f"{root}/imports/images", files={"files": ("reef.png", image.getvalue(), "image/png")}
    ).is_success
    assert client.post(
        f"{root}/classes", json={"name": "Coral", "class_index": 0, "display_color": "#009988"}
    ).is_success
    url = f"{root}/study-progress"
    result = client.get(url, params={"task": "segment", "intent": "train"})
    assert result.status_code == 200
    data = result.json()
    assert (data["media_count"], data["label_count"], data["reviewed_count"]) == (1, 1, 0)
    assert data["model_id"] is None and data["train_status"] is None
    assert (
        client.get(f"/api/v1/projects/{other}/study-progress?task=detect&intent=train").json()[
            "media_count"
        ]
        == 0
    )
    assert client.get(f"{url}?task=unknown&intent=train").status_code == 422
    assert client.get(f"{url}?task=detect&intent=train&dataset_id={uuid4()}").status_code == 404
    assert client.get(f"{url}?task=detect&intent=import&model_id={uuid4()}").status_code == 404
    assert (
        client.get(
            f"/api/v1/projects/{uuid4()}/study-progress?task=detect&intent=train"
        ).status_code
        == 404
    )


def test_scratch_study_and_ordinary_inference_follow_checkpoint_exposure(
    client: TestClient,
) -> None:
    project = client.post("/api/v1/projects", json={"name": "Known cohort"}).json()["id"]
    other = client.post("/api/v1/projects", json={"name": "Other cohort"}).json()["id"]
    app = cast(FastAPI, client.app)
    with app.state.session_factory() as session:
        version = DatasetVersion(
            project_id=project,
            version_number=1,
            name="Train, validate, test",
            status="complete",
            requested_split_method="manual",
            resolved_split_method="manual",
            manifest_sha256="a" * 64,
            annotation_count=1,
            reefvision_version="2.0",
            schema_version="1",
        )
        local, external = [
            ModelRegistration(
                project_id=project,
                purpose="detector",
                task="detect",
                display_name=name,
                source_filename=name,
                managed_path=name,
                sha256=digest * 64,
                file_size_bytes=12,
                framework="ultralytics",
                provider_name="ultralytics",
                provider_version="test",
            )
            for name, digest in (("scratch.pt", "1"), ("outside.pt", "2"))
        ]
        seen, novel, foreign = [
            ImageAsset(
                project_id=owner,
                original_filename=key + ".png",
                managed_path=key + ".png",
                sha256=key * 64,
                width_px=96,
                height_px=96,
                file_size_bytes=100,
                media_type="image/png",
            )
            for key, owner in (("a", project), ("b", project), ("c", other))
        ]
        session.add_all([version, local, external, seen, novel, foreign])
        session.flush()
        session.add(
            DatasetVersionItem(
                dataset_version_id=version.id,
                image_id=seen.id,
                image_sha256=seen.sha256,
                original_filename=seen.original_filename,
                width_px=96,
                height_px=96,
                image_annotation_status="reviewed",
                split="test",
                snapshot_sha256="4" * 64,
            )
        )
        fits = [
            TrainingRun(
                project_id=project,
                task="detect",
                dataset_version_id=version.id,
                registered_model_id=registered,
                initial_checkpoint_source=start,
                initial_checkpoint_model_id=seed,
                dataset_manifest_sha256="a" * 64,
                split_manifest_sha256="3" * 64,
                provider_id="ultralytics",
                architecture="yolo",
                device="cpu",
                precision="fp32",
                run_name=start,
                status="completed",
                created_at=datetime(2025, 1, day, tzinfo=UTC),
            )
            for day, (start, registered, seed) in enumerate(
                (("scratch", local.id, None), ("registered_model", None, local.id)), 1
            )
        ]
        session.add_all(fits)

        def inference(model: str, images: list[str], **extra: object) -> Job:
            return Job(
                project_id=project,
                job_type="inference",
                status="succeeded",
                request_json={"model_id": model, "image_ids": images, **extra},
            )

        external_job = inference(external.id, [seen.id])
        session.add_all(
            [
                inference(local.id, [seen.id]),
                inference(local.id, [foreign.id]),
                inference(local.id, [novel.id], evaluation_only=True),
                inference(local.id, [novel.id], comparison_id=str(uuid4())),
                external_job,
            ]
        )
        session.commit()
        model, outside, dataset, scratch = local.id, external.id, version.id, fits[0].id
        known_image, new_image, external_job_id = seen.id, novel.id, external_job.id
    url = f"/api/v1/projects/{project}/study-progress?task=detect"
    result = client.get(url + "&intent=train&dataset_id=" + dataset).json()
    assert result["train_run_id"] == scratch
    for intent in ("train", "import"):
        data = client.get(url + "&intent=" + intent + "&model_id=" + model).json()
        assert data["inference_id"] is None
        assert data["inference_training_dataset_id"] == dataset
    imported = client.get(url + "&intent=import&model_id=" + outside).json()
    assert imported["inference_id"] == external_job_id
    assert imported["inference_training_dataset_id"] is None
    with app.state.session_factory() as session:
        mixed = inference(model, [known_image, new_image])
        session.add(mixed)
        session.flush()
        session.add(inference(model, [known_image]))
        session.commit()
        mixed_id = mixed.id
    assert (
        client.get(url + "&intent=train&dataset_id=" + dataset).json()["inference_id"] == mixed_id
    )
