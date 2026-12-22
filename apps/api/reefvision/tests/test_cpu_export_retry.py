"""Exercise the WHPX convolution refusal at the actual download boundary."""

import asyncio
from pathlib import Path

import pytest

from reefvision.api.routes.ecosystem import download


def test_primitive_retry_rebuilds_in_a_clean_directory(monkeypatch: pytest.MonkeyPatch) -> None:
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.backends.mkldnn, "enabled", True)
    observed: list[Path] = []

    def create(target: Path) -> None:
        observed.append(target)
        if len(observed) == 1:
            assert torch.backends.mkldnn.enabled
            target.write_bytes(b"abandoned")
            raise RuntimeError("could not create a primitive")
        assert not torch.backends.mkldnn.enabled
        assert not observed[0].parent.exists()
        assert not target.exists()
        target.write_bytes(b"complete")

    response = download("model.zip", create, cpu_inference=True)
    assert torch.backends.mkldnn.enabled
    assert len(observed) == 2
    assert Path(response.path).read_bytes() == b"complete"
    assert response.background is not None
    asyncio.run(response.background())
    assert not observed[-1].parent.exists()


@pytest.mark.parametrize(
    ("enabled", "use_cpu", "reason", "attempts"),
    [
        (True, True, "could not create a primitive", 2),
        (False, True, "could not create a primitive", 1),
        (True, False, "could not create a primitive", 1),
        (True, True, "invalid checkpoint", 1),
        (True, True, "could not create a primitive descriptor", 1),
    ],
)
def test_only_one_retry_and_no_shared_setting_leak(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, use_cpu: bool, reason: str, attempts: int
) -> None:
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.backends.mkldnn, "enabled", enabled)
    paths: list[Path] = []

    def create(target: Path) -> None:
        paths.append(target)
        raise RuntimeError(reason)

    with pytest.raises(RuntimeError, match=reason):
        download("diagnostics.zip", create, cpu_inference=use_cpu)
    assert len(paths) == attempts
    assert torch.backends.mkldnn.enabled == enabled
    assert all(not path.parent.exists() for path in paths)
