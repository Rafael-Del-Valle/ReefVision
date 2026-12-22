from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from reefvision.tests.test_active_learning_phase7 import _import_images, _seed_detector_proposals
from reefvision.tests.test_annotations import create_project, import_one


def test_guided_round_merges_exact_frozen_study_and_resumes_its_draft(client: TestClient) -> None:
    project = create_project(client, "Consecutive study")
    p = "/api/v1/projects/" + project["id"]
    seed, held = _import_images(client, project["id"])
    for image_id in (seed, held):
        assert client.patch(
            "/api/v1/images/" + image_id,
            json={"annotation_status": "reviewed", "group_key": image_id},
        ).is_success
    baseline = client.post(
        p + "/dataset-versions",
        json={
            "name": "Original study",
            "eligible_annotation_statuses": ["reviewed"],
            "split_method": "manual",
            "manual_assignments": [
                {"image_id": seed, "split": "train"},
                {"image_id": held, "split": "validation"},
            ],
        },
    ).json()
    baseline_items = client.get("/api/v1/dataset-versions/" + baseline["id"] + "/items").json()
    pool = []
    for i in range(2):
        im = import_one(
            client,
            project["id"],
            filename=f"pool{i}.png",
            relative_path=f"p{i}.png",
            size=(92 + i, 63),
        )
        pool.append(im["successful"][0]["image_id"])
    model = _seed_detector_proposals(
        client, project, {seed: 0.1, held: 0.02, pool[0]: 0.3, pool[1]: 0.95}
    )
    body: dict[str, Any] = {
        "name": "Round one",
        "requested_size": 1,
        "strategy": "uncertainty",
        "model_ids": [model],
        "guided": {
            "task": "detect",
            "incumbent_model_id": model,
            "training_parent_version_id": baseline["id"],
        },
    }
    unrelated = _seed_detector_proposals(client, project, {pool[0]: 0.01, pool[1]: 0.01}, "e" * 64)
    inclusive = client.post(
        p + "/active-learning-rounds",
        json={**body, "name": "Include zero-proposal fields", "model_ids": [], "requested_size": 2},
    )
    assert inclusive.is_success, inclusive.text
    inclusive_queue = client.get(
        "/api/v1/review-queues/" + inclusive.json()["review_queue_id"] + "/items"
    ).json()
    assert all(unrelated not in item["model_ids_json"] for item in inclusive_queue["items"])
    mismatch = {**body, "guided": {**body["guided"], "task": "segment"}}
    assert not client.post(p + "/active-learning-rounds", json=mismatch).is_success
    created = client.post(p + "/active-learning-rounds", json=body)
    assert created.is_success, created.text
    first = created.json()
    assert first["strategy_config_json"]["guided"]["training_parent_version_id"] == baseline["id"]
    selected = first["selection_manifest_json"]["items"][0]
    assert selected["image_id"] in pool
    round_url = "/api/v1/active-learning-rounds/" + first["id"]
    assert client.post(round_url + "/prepare-training").status_code == 409
    assert client.patch(
        "/api/v1/images/" + selected["image_id"], json={"annotation_status": "reviewed"}
    ).is_success
    assert client.post(
        "/api/v1/review-queue-items/" + selected["queue_item_id"] + "/complete"
    ).is_success
    assert client.post(round_url + "/complete").is_success
    assert client.patch(
        "/api/v1/images/" + held, json={"group_key": "edited after freeze"}
    ).is_success
    prepared = client.post(round_url + "/prepare-training")
    assert prepared.is_success, prepared.text
    result = prepared.json()
    assert client.post(round_url + "/prepare-training").json() == result
    rows = client.get(
        "/api/v1/dataset-versions/" + result["training_dataset_version_id"] + "/items"
    ).json()
    assert {r["image_id"]: r["snapshot_sha256"] for r in rows if r["image_id"] in (seed, held)} == {
        r["image_id"]: r["snapshot_sha256"] for r in baseline_items
    }
    assert {r["image_id"] for r in rows if r["split"] == "train"} == {seed, selected["image_id"]}
    draft = client.get("/api/v1/training-drafts/" + result["training_draft_id"]).json()
    assert (
        draft["initial_checkpoint_model_id"] == model
        and draft["dataset_version_id"] == result["training_dataset_version_id"]
    )
    body["guided"].update(
        previous_round_id=first["id"],
        training_parent_version_id=result["training_dataset_version_id"],
    )
    assert client.post(p + "/active-learning-rounds", json=body).status_code == 409
    decision = {
        "model_id": model,
        "reviewer": "QA",
        "reason": "Keep the incumbent and collect more reviewed evidence.",
    }
    recorded = client.post(round_url + "/decision", json=decision)
    assert recorded.is_success, recorded.text
    assert recorded.json()["feedback_summary_json"]["guided_decisions"][-1]["action"] == "retain"
    second = client.post(p + "/active-learning-rounds", json=body)
    assert second.is_success, second.text
    assert [i["image_id"] for i in second.json()["selection_manifest_json"]["items"]] == [
        next(i for i in pool if i != selected["image_id"])
    ]


def test_group_diversity_balances_frozen_field_groups_before_truncation(client: TestClient) -> None:
    project = create_project(client, "Diverse sites")
    root = "/api/v1/projects/" + project["id"]
    images = []
    for n, group in enumerate(("reef-A", "reef-A", "reef-B")):
        imported = import_one(
            client,
            project["id"],
            filename=f"site-{n}.png",
            relative_path=f"site-{n}.png",
            size=(91 + n, 66),
        )
        im = imported["successful"][0]["image_id"]
        assert client.patch("/api/v1/images/" + im, json={"group_key": group}).is_success
        images.append(im)
    version = client.post(
        root + "/dataset-versions",
        json={
            "name": "Pool",
            "eligible_annotation_statuses": ["unannotated"],
            "split_method": "none",
        },
    ).json()
    assert client.patch("/api/v1/images/" + images[-1], json={"group_key": "reef-A"}).is_success
    model = _seed_detector_proposals(
        client, project, dict(zip(images, (0.05, 0.08, 0.95), strict=True))
    )
    body = {
        "name": "Representative sites",
        "strategy": "group_diversity",
        "requested_size": 2,
        "model_ids": [model],
        "dataset_version_id": version["id"],
    }
    result = client.post(root + "/active-learning-rounds", json=body)
    assert result.is_success, result.text
    assert {i["image_id"] for i in result.json()["selection_manifest_json"]["items"]} == {
        images[0],
        images[2],
    }


def test_guided_feedback_requires_unassigned_images_at_selection_and_closure(
    client: TestClient,
) -> None:
    project = create_project(client, "Fresh guided acquisition")
    root = f"/api/v1/projects/{project['id']}"
    seed, held = _import_images(client, project["id"])

    def freeze(name: str, assignments: dict[str, str]) -> str:
        response = client.post(
            root + "/dataset-versions",
            json={
                "name": name,
                "eligible_annotation_statuses": ["unannotated", "reviewed"],
                "split_method": "manual",
                "manual_assignments": [
                    {"image_id": image, "split": split} for image, split in assignments.items()
                ],
            },
        )
        assert response.is_success, response.text
        return response.json()["id"]

    parent = freeze("Original study", {seed: "train", held: "validation"})
    pool = []
    for i in range(2):
        response = import_one(
            client,
            project["id"],
            filename=f"new-{i}.png",
            relative_path=f"p/{i}.png",
            size=(90 + i, 60),
        )
        pool.append(response["successful"][0]["image_id"])
    previously_assigned, fresh = pool
    frozen_pool = freeze("Unassigned acquisition pool", {})
    freeze("A separate training study", {previously_assigned: "train"})
    model = _seed_detector_proposals(client, project, {previously_assigned: 0.01, fresh: 0.9})
    request = {
        "name": "Acquire unseen images",
        "requested_size": 2,
        "strategy": "uncertainty",
        "model_ids": [model],
        "guided": {
            "task": "detect",
            "incumbent_model_id": model,
            "training_parent_version_id": parent,
        },
    }
    for scope in ({}, {"dataset_version_id": frozen_pool}):
        response = client.post(root + "/active-learning-rounds", json={**request, **scope})
        assert response.is_success, response.text
        record = response.json()
        selected = record["selection_manifest_json"]["items"]
        assert [item["image_id"] for item in selected] == [fresh]

    assert client.patch(
        f"/api/v1/images/{fresh}", json={"annotation_status": "reviewed"}
    ).is_success
    item_url = f"/api/v1/review-queue-items/{selected[0]['queue_item_id']}"
    assert client.post(item_url + "/complete").is_success
    freeze("Parallel training assignment", {fresh: "train"})
    url = f"/api/v1/active-learning-rounds/{record['id']}"
    closed = client.post(url + "/complete")
    assert closed.status_code == 409, closed.text
    assert "training" in closed.json()["detail"].lower()
    assert client.get(url + "/feedback").json()["feedback_dataset_version_id"] is None
    assert client.post(root + "/active-learning-rounds", json=request).status_code == 400
