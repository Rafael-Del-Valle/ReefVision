"""The Windows detector must parse training metrics on a CPU without AVX2."""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[4]


def test_compatible_runtime_is_pinned_and_collected() -> None:
    requirements = (ROOT / "requirements/providers-windows-cu126-py312.txt").read_text(
        encoding="utf-8"
    )
    build = (ROOT / "scripts/build-desktop-backend.ps1").read_text(encoding="utf-8")
    desktop = (ROOT / "apps/api/reefvision/desktop.py").read_text(encoding="utf-8")
    assert "polars-runtime-compat==1.35.2" in requirements.splitlines()
    assert '"_polars_runtime_compat"' in build
    assert '"polars-runtime-compat"' in build
    assert "require_polars_training_runtime()" in build
    assert "require_polars_training_runtime()" in desktop.split("def run_self_test(")[1]


def test_training_preflight_rejects_the_standard_extension(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("polars")
    from reefvision.desktop import require_polars_training_runtime

    monkeypatch.setitem(sys.modules, "polars._plr", ModuleType("_polars_runtime_32"))
    with pytest.raises(RuntimeError, match="polars-runtime-compat"):
        require_polars_training_runtime()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows provider stack")
def test_installed_compatible_runtime_reads_metrics() -> None:
    pytest.importorskip("polars")
    from reefvision.desktop import require_polars_training_runtime

    require_polars_training_runtime()
