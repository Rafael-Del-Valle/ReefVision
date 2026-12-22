"""Normalize older instance-mask artifact records for inspection and download."""

from pathlib import Path
from typing import Any

from reefvision.config import Settings
from reefvision.db.models import TrainingRun
from reefvision.domain.errors import ValidationError
from reefvision.storage.projects import resolve_managed_project_path


def readable_artifact_manifest(settings: Settings, run: TrainingRun) -> dict[str, Any]:
    """Expose only recorded legacy paths, retaining the stored manifest and artifact order."""
    manifest = dict(run.artifact_manifest_json or {})
    if run.task != "segment" or run.status != "completed" or "artifacts" in manifest:
        return manifest

    run_root = resolve_managed_project_path(
        settings, f"projects/{run.project_id}/training/{run.id}"
    )
    artifacts = []
    for key, name, category in (
        ("best_checkpoint_path", "best.pt", "checkpoint"),
        ("last_checkpoint_path", "last.pt", "checkpoint"),
        ("results_csv", "results.csv", "metrics"),
    ):
        relative = manifest.get(key)
        if not isinstance(relative, str) or Path(relative).name != name:
            continue
        try:
            path = resolve_managed_project_path(settings, relative)
        except ValidationError:
            continue
        if not path.is_relative_to(run_root):
            continue
        # Keep each index even when its original file is gone. The download endpoint
        # rechecks file availability before returning it.
        artifacts.append(
            {
                "name": name,
                "category": category,
                "relative_path": relative,
                "size_bytes": path.stat().st_size if path.is_file() else 0,
                "previewable": False,
            }
        )
    return {**manifest, "artifacts": artifacts}
