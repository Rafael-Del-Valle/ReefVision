from pathlib import Path
from zipfile import ZipFile

import pytest

from reefvision.ml.reefpose.checkpoints import load_checkpoint
from reefvision.ml.reefpose.errors import ReefPoseValidationError


@pytest.mark.parametrize("format_name", ["plain", "unrelated_zip", "scripted_zip"])
def test_native_checkpoints_validate_container_before_deserialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, format_name: str
) -> None:
    path = tmp_path / "fixture.pt"
    if format_name == "plain":
        path.write_bytes(b"plain non-model fixture")
    else:
        with ZipFile(path, "w") as archive:
            archive.writestr("control/readme.txt", "ordinary fixture")
            if format_name == "scripted_zip":
                archive.writestr("control/data.pkl", b"")
                archive.writestr("control/constants.pkl", b"")
                archive.writestr("control/version", "3")
    calls = []
    monkeypatch.setattr("torch.load", lambda *args, **kwargs: calls.append(True))
    with pytest.raises(ReefPoseValidationError):
        load_checkpoint(path)
    assert calls == []
