"""Verify the exact Windows provider pins and the entry points used by ReefVision."""

from importlib import import_module
from importlib.metadata import version
from pathlib import Path


def main() -> None:
    requirements = (
        Path(__file__).resolve().parents[1] / "requirements/advanced-providers-windows-py312.txt"
    )
    for line in requirements.read_text(encoding="utf-8").splitlines():
        pin = line.partition("#")[0].strip()
        if not pin:
            continue
        name, expected = pin.split("==")
        installed = version(name)
        if installed != expected:
            raise SystemExit(f"{name} requires {expected}, found {installed}")
        import_module(name.replace("-", "_"))
    transformers = import_module("transformers")
    for entry in (
        "AutoImageProcessor",
        "AutoModelForDepthEstimation",
        "AutoModelForImageTextToText",
        "AutoModelForZeroShotObjectDetection",
        "AutoProcessor",
        "Sam2Model",
        "Sam2Processor",
        "TrOCRProcessor",
        "VisionEncoderDecoderModel",
    ):
        getattr(transformers, entry)
    print("Verified the pinned optional provider packages and their local model entry points.")


if __name__ == "__main__":
    main()
