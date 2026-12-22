"""Generate a CycloneDX 1.6 component inventory from local release inputs."""

import argparse
import hashlib
import json
import re
import tomllib
import uuid
from collections import defaultdict
from importlib.metadata import distributions
from pathlib import Path
from urllib.parse import quote


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument(
        "--python-metadata", type=Path, required=True, help="Build environment site-packages"
    )
    parser.add_argument(
        "--frozen-metadata", type=Path, help="Extracted PyInstaller _internal directory"
    )
    parser.add_argument("--source", required=True, help="Full Git commit of this distribution")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.source):
        parser.error("Expected a full commit hash")
    web = args.repo / "apps/web"
    components: dict[str, dict] = {}
    sources: dict[str, set[str]] = defaultdict(set)

    def add(ecosystem: str, name: str, version: str, location: str) -> None:
        if ecosystem == "pypi":
            name = re.sub(r"[-_.]+", "-", name).lower()
        purl = f"pkg:{ecosystem}/{quote(name, safe='/')}@{quote(version, safe='.')}"
        components[purl] = {
            "type": "library",
            "name": name,
            "version": version,
            "bom-ref": purl,
            "purl": purl,
        }
        sources[purl].add(location)

    for loc, label in [
        (args.python_metadata, "python-build-environment"),
        (args.frozen_metadata, "frozen-python-metadata"),
    ]:
        if loc is None:
            continue
        rows = list(distributions(path=[str(loc)]))
        if not rows:
            parser.error(f"Missing distribution metadata for {label}")
        for dist in rows:
            name = dist.metadata.get("Name")
            if name and dist.version:
                add("pypi", name, dist.version, label)
    npm_lock = web / "package-lock.json"
    for path, row in json.loads(npm_lock.read_text(encoding="utf8"))["packages"].items():
        if not path or "version" not in row or row.get("link"):
            continue
        name = row.get("name") or path.rsplit("node_modules/", 1)[-1]
        add(
            "npm",
            name,
            row["version"],
            "npm-development-lock" if row.get("dev") else "npm-runtime-lock",
        )
    locks = [web / "src-tauri/Cargo.lock", args.repo / "apps/windows-automation/Cargo.lock"]
    for lock in locks:
        for row in tomllib.loads(lock.read_text(encoding="utf8"))["package"]:
            if row.get("source", "").startswith("registry+"):
                add(
                    "cargo",
                    row["name"],
                    row["version"],
                    str(lock.relative_to(args.repo).as_posix()),
                )
    for purl, row in components.items():
        row["properties"] = [
            {"name": "reefvision:inventory-input", "value": s} for s in sorted(sources[purl])
        ]
    if args.frozen_metadata is not None:
        for file in args.frozen_metadata.rglob("*"):
            if not file.is_file() or file.suffix.lower() not in {".dll", ".exe", ".pyd", ".so"}:
                continue
            name = file.relative_to(args.frozen_metadata).as_posix()
            ref = "frozen-file:" + name
            with file.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            components[ref] = {
                "type": "file",
                "name": name,
                "bom-ref": ref,
                "hashes": [{"alg": "SHA-256", "content": digest}],
            }
    materials = [
        {
            "name": "reefvision:sha256:" + p.relative_to(args.repo).as_posix(),
            "value": hashlib.sha256(p.read_bytes()).hexdigest(),
        }
        for p in [npm_lock, *locks]
    ]
    fingerprint = hashlib.sha256(json.dumps(components, sort_keys=True).encode()).hexdigest()
    bom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": "urn:uuid:"
        + str(uuid.uuid5(uuid.NAMESPACE_URL, args.source + fingerprint)),
        "version": 1,
        "metadata": {
            "component": {"type": "application", "name": "ReefVision", "version": args.source},
            "properties": materials,
        },
        "components": [components[k] for k in sorted(components)],
    }
    args.output.write_text(json.dumps(bom, indent=2, ensure_ascii=False) + "\n", encoding="utf8")


if __name__ == "__main__":
    main()
