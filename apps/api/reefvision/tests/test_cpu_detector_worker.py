"""The isolated detector may rebuild a failed scratch model, never retry training."""

import os
from contextlib import ExitStack
from typing import cast
from unittest.mock import Mock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from reefvision.jobs.detector_training_process import run_child
from reefvision.ml.adapters import ultralytics_training
from reefvision.tests.test_training_workspace import (
    _patch_training_foundation,
    _seed_training_dataset,
)

REFUSAL = "could not create a primitive"


def test_scratch_refusal_restores_rng_and_limits_backend_change_to_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    torch = pytest.importorskip("torch")
    ultralytics = pytest.importorskip("ultralytics")
    backend = torch.backends.mkldnn
    monkeypatch.setattr(backend, "enabled", True)
    attempts = []
    model = Mock()
    model.train.side_effect = RuntimeError(REFUSAL)

    def build(source: str) -> Mock:
        assert source == "yolo11n.yaml"
        attempts.append((backend.enabled, torch.rand(3)))
        if backend.enabled:
            raise RuntimeError(REFUSAL)
        return model

    monkeypatch.setattr(ultralytics, "YOLO", build)
    with pytest.raises(RuntimeError, match=REFUSAL), ExitStack() as worker:
        loaded, fallback = ultralytics_training.build_detector("yolo11n.yaml", "cpu", worker)
        assert fallback and not backend.enabled
        loaded.train()
    assert [enabled for enabled, _ in attempts] == [True, False]
    assert torch.equal(attempts[0][1], attempts[1][1])
    model.train.assert_called_once()
    assert backend.enabled


@pytest.mark.parametrize(
    ("source", "device", "isolated", "enabled", "error", "attempts"),
    [
        ("yolo11n.yaml", "cpu", True, True, None, 1),
        ("yolo11n.yaml", "cpu", True, True, REFUSAL, 2),
        ("yolo11n.yaml", "cpu", True, True, REFUSAL + " descriptor", 1),
        ("yolo11n.yaml", "cpu", True, False, REFUSAL, 1),
        ("yolo11n.yaml", "cpu", False, True, REFUSAL, 1),
        ("yolo11n.yaml", 0, True, True, REFUSAL, 1),
        ("approved.pt", "cpu", True, True, REFUSAL, 1),
    ],
)
def test_only_isolated_cpu_scratch_initialization_can_retry_once(
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    device: str | int,
    isolated: bool,
    enabled: bool,
    error: str | None,
    attempts: int,
) -> None:
    torch = pytest.importorskip("torch")
    ultralytics = pytest.importorskip("ultralytics")
    monkeypatch.setattr(torch.backends.mkldnn, "enabled", enabled)
    constructor = Mock(side_effect=RuntimeError(error) if error else None)
    monkeypatch.setattr(ultralytics, "YOLO", constructor)
    with ExitStack() as worker:
        context = worker if isolated else None
        if error:
            with pytest.raises(RuntimeError, match=error):
                ultralytics_training.build_detector(source, device, context)
        else:
            model, fallback = ultralytics_training.build_detector(source, device, context)
            assert model is constructor.return_value and not fallback
            assert torch.backends.mkldnn.enabled
    assert constructor.call_count == attempts
    assert torch.backends.mkldnn.enabled == enabled


@pytest.mark.parametrize("refuse_initialization", [False, True])
def test_isolated_training_failure_is_final_even_if_convolution_fails(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, refuse_initialization: bool
) -> None:
    torch = pytest.importorskip("torch")
    ultralytics = pytest.importorskip("ultralytics")
    _patch_training_foundation(monkeypatch)
    project, version = _seed_training_dataset(client)
    prefix = f"/api/v1/projects/{project['id']}"
    draft = (
        client.post(
            f"{prefix}/training-drafts",
            json={
                "name": "CPU detector",
                "architecture": "yolo11n.yaml",
                "dataset_version_id": version["id"],
                "task": "detect",
                "device": "cpu",
            },
        )
        .raise_for_status()
        .json()
    )
    run = (
        client.post(f"{prefix}/training-runs", json={"draft_id": draft["id"]})
        .raise_for_status()
        .json()
    )

    model = Mock()
    model.train.side_effect = RuntimeError(REFUSAL)
    responses = [RuntimeError(REFUSAL), model] if refuse_initialization else [model]
    constructor = Mock(side_effect=responses)
    monkeypatch.setattr(ultralytics, "YOLO", constructor)
    monkeypatch.setattr(torch.backends.mkldnn, "enabled", True)
    monkeypatch.setattr("reefvision.jobs.training.require_provider_ready", Mock())
    monkeypatch.setattr("reefvision.jobs.training.configure_local_training_runtime", Mock())
    with patch("reefvision.jobs.detector_training_process.threading.Thread.start"):
        assert run_child(cast(FastAPI, client.app).state.settings, run["job_id"], os.getppid()) == 1
    assert torch.backends.mkldnn.enabled
    assert constructor.call_count == len(responses)
    model.train.assert_called_once()
    result = client.get(f"/api/v1/training-runs/{run['id']}").raise_for_status().json()
    assert result["status"] == "failed" and result["error_message"] == REFUSAL
    assert not result["result_checkpoint_path"] and not result["registered_model_id"]
