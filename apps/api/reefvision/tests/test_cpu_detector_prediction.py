"""Detect and tile inference must survive the same CPU refusal as export."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from PIL import Image

from reefvision.ml.providers import DetectionSettings, UltralyticsDetectionProvider
from reefvision.schemas.models import DetectionTiling


@pytest.mark.parametrize("tiled", [True, False])
@pytest.mark.parametrize(
    ("device", "enabled", "reason", "attempts"),
    [
        ("cpu", True, "could not create a primitive", [True, False]),
        ("cpu", False, "could not create a primitive", [False]),
        ("cpu", True, "could not create a primitive descriptor", [True]),
        ("cuda", True, "could not create a primitive", [True]),
    ],
)
def test_cpu_prediction_retries_only_the_refused_batch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tiled: bool,
    device: str,
    enabled: bool,
    reason: str,
    attempts: list[bool],
) -> None:
    torch = pytest.importorskip("torch")
    backend = torch.backends.mkldnn
    monkeypatch.setattr(backend, "enabled", enabled)
    monkeypatch.setattr("reefvision.ml.providers.ultralytics_inference_device", torch.device)
    calls = []

    def predict(source: object, **kwargs: object) -> list[Mock]:
        calls.append(backend.enabled)
        if len(calls) == 1:
            raise RuntimeError(reason)
        return [Mock(boxes=None)]

    provider = UltralyticsDetectionProvider()
    provider._model = Mock(predict=predict)
    image = tmp_path / "frame.png"
    Image.new("RGB", (64, 64)).save(image)
    options = DetectionSettings(0.25, 0.45, device, DetectionTiling() if tiled else None)
    if len(attempts) == 2:
        assert provider.predict(image, options) == []
    else:
        with pytest.raises(RuntimeError, match=reason):
            provider.predict(image, options)
    assert calls == attempts and backend.enabled == enabled


def test_first_cpu_prediction_uses_the_same_nms_as_after_export() -> None:
    """A clean process must select torchvision NMS even before export loads it."""
    import os
    import subprocess
    import sys

    pytest.importorskip("torchvision")
    probe = """
import sys
from pathlib import Path
from reefvision.ml.providers import DetectionSettings, UltralyticsDetectionProvider

class Detector:
    def predict(self, source, **options):
        # Ultralytics 8.3.228 selects NMS based on module presence at prediction time.
        assert "torchvision" in sys.modules, "First call would use TorchNMS instead"
        return []

provider = UltralyticsDetectionProvider()
provider._model = Detector()
options = DetectionSettings(0.25, 0.45, "cpu")
provider.predict(Path("frame.png"), options)
import torchvision
provider.predict(Path("frame.png"), options)
"""
    completed = subprocess.run(
        [sys.executable, "-B", "-c", probe],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
        capture_output=True,
        text=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert completed.returncode == 0, completed.stderr
