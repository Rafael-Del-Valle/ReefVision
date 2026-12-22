from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from reefvision import __version__
from reefvision_sdk import __version__ as sdk_version

EXPECTED_VERSION = "2.0.6"


def test_authoritative_version_sources_match_release_line() -> None:
    root = Path(__file__).resolve().parents[4]

    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    workspace_package = json.loads((root / "package.json").read_text(encoding="utf-8"))
    web_package = json.loads((root / "apps" / "web" / "package.json").read_text(encoding="utf-8"))
    web_lock = json.loads((root / "apps" / "web" / "package-lock.json").read_text(encoding="utf-8"))
    tauri_config = json.loads(
        (root / "apps" / "web" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    )
    cargo_toml = tomllib.loads(
        (root / "apps" / "web" / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
    )
    cargo_lock = tomllib.loads(
        (root / "apps" / "web" / "src-tauri" / "Cargo.lock").read_text(encoding="utf-8")
    )

    cargo_lock_version = next(
        package["version"]
        for package in cargo_lock["package"]
        if package["name"] == "reefvision-desktop"
    )

    command_source = (root / "scripts" / "lib" / "reefvision-commands.ps1").read_text(
        encoding="utf-8"
    )
    command_match = re.search(
        r'\$script:ReefVisionCommandVersion\s*=\s*"([^"]+)"',
        command_source,
    )
    assert command_match is not None

    app_source = (root / "apps" / "web" / "src" / "App.tsx").read_text(encoding="utf-8")
    onboarding_match = re.search(
        r'ONBOARDING_DISMISS_KEY\s*=\s*"reefvision\.onboarding\.dismissed\.([^"]+)"',
        app_source,
    )
    assert onboarding_match is not None

    authoritative_versions = {
        "python_package": __version__,
        "automation_sdk": sdk_version,
        "pyproject": pyproject["project"]["version"],
        "workspace_package": workspace_package["version"],
        "web_package": web_package["version"],
        "web_lockfile": web_lock["version"],
        "web_lockfile_root_package": web_lock["packages"][""]["version"],
        "tauri_config": tauri_config["version"],
        "cargo_toml": cargo_toml["package"]["version"],
        "cargo_lock": cargo_lock_version,
        "command_tools": command_match.group(1),
        "onboarding_key": onboarding_match.group(1),
    }

    assert authoritative_versions
    assert set(authoritative_versions.values()) == {EXPECTED_VERSION}


def test_desktop_build_and_rust_guard_stage_the_candidate_version() -> None:
    root = Path(__file__).resolve().parents[4]
    tauri_dir = root / "apps" / "web" / "src-tauri"
    config = json.loads((tauri_dir / "tauri.conf.json").read_text(encoding="utf-8"))
    version = config["version"]
    staging = f"release-{version}"
    assert config["bundle"]["resources"] == {
        f"../../../.desktop/{staging}/automation/": "automation/",
        f"../../../.desktop/{staging}/backend/": "backend/",
        f"../../../.desktop/{staging}/bundled-models/": "bundled-models/",
    }
    for path in (
        tauri_dir / "build.rs",
        root / "scripts" / "build-desktop.ps1",
        root / "scripts" / "build-desktop-backend.ps1",
    ):
        release_paths = re.findall(r"release-\d+\.\d+\.\d+", path.read_text(encoding="utf-8"))
        assert set(release_paths) == {staging}, path


def test_web_tooling_supports_only_the_verified_node_lts_range() -> None:
    root = Path(__file__).resolve().parents[4]
    web_package = json.loads((root / "apps" / "web" / "package.json").read_text(encoding="utf-8"))
    node_tools = (root / "scripts" / "lib" / "node-tools.ps1").read_text(encoding="utf-8")
    workflow = (root / ".github" / "workflows" / "build-desktop.yml").read_text(encoding="utf-8")

    assert web_package["engines"]["node"] == ">=22 <25"
    assert "[int]$MaximumNodeMajor = 24" in node_tools
    assert "$nodeMajor -gt $MaximumNodeMajor" in node_tools
    assert 'node-version: "22"' in workflow


def test_desktop_release_bump_preserves_alloc_archive_identity() -> None:
    # The 2.0.4 desktop release and this third-party crate shared a version.
    # Check the archive identity separately from the first-party product version.
    root = Path(__file__).resolve().parents[4]
    lock = tomllib.loads((root / "apps/web/src-tauri/Cargo.lock").read_text(encoding="utf-8"))
    versions = [
        pkg["version"]
        for pkg in lock["package"]
        if pkg["name"] == "alloc-no-stdlib"
        and pkg.get("checksum")
        == "cc7bb162ec39d46ab1ca8c77bf72e890535becd1751bb45f64c597edb4c8c6b3"
    ]
    assert versions == ["2.0.4"]
