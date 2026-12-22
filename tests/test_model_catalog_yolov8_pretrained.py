import json
from pathlib import Path


def test_yolov8_detection_architectures_require_registered_weights_for_inference() -> None:
    catalog_path = Path(__file__).resolve().parents[1] / "config" / "model_catalog.json"
    payload = json.loads(catalog_path.read_text(encoding="utf-8"))
    entries = {
        entry["catalog_id"]: entry
        for entry in payload["models"]
        if entry["catalog_id"].startswith("ultralytics/yolov8/detect/")
    }

    expected_ids = {f"ultralytics/yolov8/detect/{variant}" for variant in ("n", "s", "m", "l", "x")}
    assert set(entries) == expected_ids

    for catalog_id, entry in entries.items():
        variant = catalog_id.rsplit("/", 1)[-1]
        assert entry["category"] == "architecture"
        assert entry["selection_kind"] == "builtin_architecture"
        assert entry["checkpoint_source"] == "builtin_architecture"
        assert entry["architecture_id"] == catalog_id
        assert entry["architecture_reference"] == f"yolov8{variant}.yaml"
        assert entry["trainable"] is True
        assert entry["training_supported"] is True
        assert entry["inference"] is False
        assert entry["inference_supported"] is False
        assert entry["inference_requires_registered_model"] is True
        assert entry["installation_state"] == "Available"
        assert entry["provider_pack_id"] == "ultralytics-base"
        assert not entry.get("checkpoint_identifier")
        assert not entry.get("expected_files")
        assert not entry.get("expected_checksum")
        assert not entry.get("expected_file_size")
