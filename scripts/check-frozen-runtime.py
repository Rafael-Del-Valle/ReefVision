"""Check the intended runtime boundary of the Windows PyInstaller bundle."""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

EXCLUDED_MODULES = (
    "pytest",
    "_pytest",
    "pip",
    "pandas.tests",
    "reefvision.tests",
    "alembic.testing",
    "onnx.backend.test",
    "onnx.test",
)


# The locked Windows ONNX wheel adds a sibling onnx.libs directory to its DLL
# search path. A copy supplied by another package (e.g. pandas.libs) is insufficient.
ONNX_RUNTIME = "msvcp140-a4c2229bdc2a2a630acdc095b4d86008.dll"
ONNX_RUNTIME_SHA256 = "a4c2229bdc2a2a630acdc095b4d86008e5c3e3bc7773174354f3da4f5beb9cde"


def onnx_library(bundle: Path, source: Path, digest: str, *, stage: bool) -> None:
    target = bundle / "_internal" / "onnx.libs" / source.name
    if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != digest:
        raise RuntimeError("Missing or changed ONNX wheel library. Verify the Windows lock.")
    if stage and not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as dst:
            dst.write(source.read_bytes())
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        raise RuntimeError("Missing or changed ONNX library in the frozen onnx.libs directory.")


def check_embedded_modules(names: set[str]) -> None:
    for name in sorted(names):
        if any(name == root or name.startswith(root + ".") for root in EXCLUDED_MODULES):
            raise RuntimeError(f"Development module in packaged runtime: {name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--excluded-modules", action="store_true")
    options.add_argument("--bundle", type=Path)
    parser.add_argument("--stage-onnx", action="store_true")
    args = parser.parse_args()
    if args.excluded_modules:
        print("\n".join(EXCLUDED_MODULES))
        return
    from PyInstaller.archive.readers import CArchiveReader

    archive = CArchiveReader(str(args.bundle / "reefvision-api.exe"))
    pyz = archive.open_embedded_archive("PYZ.pyz")
    check_embedded_modules(set(pyz.toc))
    source = Path(sys.prefix) / "Lib" / "site-packages" / "onnx.libs" / ONNX_RUNTIME
    onnx_library(args.bundle, source, ONNX_RUNTIME_SHA256, stage=args.stage_onnx)


if __name__ == "__main__":
    main()
