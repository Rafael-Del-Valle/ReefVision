from io import BytesIO
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image

from reefvision.tests.test_scientific_data import observation


def test_new_overview_counts_only_this_projects_sources(client: TestClient) -> None:
    first = client.post(
        "/api/v1/projects", json={"name": "Observation", "template": "blank"}
    ).json()["id"]
    other = client.post(
        "/api/v1/projects", json={"name": "Comparison", "template": "blank"}
    ).json()["id"]

    picture = BytesIO()
    Image.new("RGB", (12, 8), "navy").save(picture, format="PNG")
    imported = client.post(
        f"/api/v1/projects/{first}/imports/images",
        files=[("files", ("field.png", picture.getvalue(), "image/png"))],
    )
    assert imported.status_code == 200
    recorded = client.post(
        f"/api/v1/projects/{first}/scientific-records",
        json={"records": [observation(qc="suspect")]},
    )
    assert recorded.status_code == 201
    first_summary = client.get(f"/api/v1/projects/{first}/overview")
    assert first_summary.status_code == 200
    assert first_summary.json()["image_status_counts"] == {"unannotated": 1}
    assert first_summary.json()["dataset_versions"] == 0
    assert first_summary.json()["recent_observation"] == {
        "variable": "water_temperature",
        "value": 68,
        "unit": "degF",
        "source_kind": "observed",
        "qc": "suspect",
    }
    assert client.get(f"/api/v1/projects/{other}/overview").json()["recent_observation"] is None
    assert client.get(f"/api/v1/projects/{other}/overview").json()["image_status_counts"] == {}
    assert client.get(f"/api/v1/projects/{uuid4()}/overview").status_code == 404
