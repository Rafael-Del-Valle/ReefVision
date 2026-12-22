"""A finite, checksummed archive shared by ReefVision, Edge and Synthesis."""

import hashlib
import json
import math
import re
import shutil
import stat
import zipfile
from pathlib import Path, PureWindowsPath
from typing import IO, Any, BinaryIO

from reefvision.domain.errors import ValidationError

SCHEMA = "reefvision-exchange/1"
MAX_ARCHIVE = 4 << 30
MAX_MEMBER = 1 << 30
MAX_JSON = 128 << 20
HEX = re.compile(r"[0-9a-f]{64}")


def json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


JsonObject = dict[str, Any]


def load_json(stream: IO[bytes]) -> JsonObject:
    data = stream.read(MAX_JSON + 1)
    if len(data) > MAX_JSON:
        raise ValidationError("Exchange JSON exceeds the supported size")
    try:

        def unique(pairs: list[tuple[str, Any]]) -> JsonObject:
            result = dict(pairs)
            if len(result) != len(pairs):
                raise ValueError("Repeated JSON key")
            return result

        def invalid_number(value: str) -> None:
            raise ValueError("Non-finite JSON number")

        def finite_float(value: str) -> float:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("Non-finite JSON number")
            return number

        value = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=invalid_number,
            parse_float=finite_float,
        )
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise ValidationError("Expected a UTF-8 JSON object") from exc


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def valid_path(name: str) -> bool:
    parts = name.split("/")
    return bool(
        parts
        and len(name) <= 500
        and not PureWindowsPath(name).drive
        and all(
            p not in ("", ".", "..")
            and not p.endswith((" ", "."))
            and not PureWindowsPath(p).is_reserved()
            and not re.search(r'[<>:"\\|?*\x00-\x1f]', p)
            for p in parts
        )
    )


def verify_archive(source: BinaryIO, staging: Path) -> tuple[JsonObject, dict[str, Path]]:
    """Verified entries use private generated local names, independent of ZIP path spelling."""
    source.seek(0, 2)
    require(
        0 < source.tell() <= MAX_ARCHIVE, "Exchange archive size is outside the supported range"
    )
    source.seek(0)
    try:
        with zipfile.ZipFile(source) as archive:
            items = archive.infolist()
            require(0 < len(items) <= 50000, "Exchange member count is outside the supported range")
            names = [entry.filename for entry in items]
            require(
                len({name.casefold() for name in names}) == len(names) and "exchange.json" in names,
                "Expected unique member paths and exchange.json",
            )
            require(
                sum(i.file_size for i in items) <= MAX_ARCHIVE, "Expanded package exceeds 4 GiB"
            )
            for i in items:
                require(
                    valid_path(i.filename)
                    and i.file_size <= MAX_MEMBER
                    and not i.flag_bits & 1
                    and stat.S_IFMT(i.external_attr >> 16) in (0, stat.S_IFREG),
                    "Invalid, encrypted or oversized exchange member",
                )
            with archive.open("exchange.json") as data:
                manifest = load_json(data)
            require(
                manifest.get("schema") == SCHEMA
                and manifest.get("kind") in ("dataset", "observations", "model", "failures")
                and isinstance(manifest.get("metadata"), dict),
                "Unsupported exchange envelope",
            )
            for field in ("id", "version"):
                require(
                    isinstance(manifest.get(field), str)
                    and manifest[field].strip()
                    and len(manifest[field]) <= 256,
                    f"Exchange {field} is required",
                )
            rows = manifest.get("files")
            if not isinstance(rows, list):
                raise ValidationError("Missing package inventory")
            require(
                isinstance(rows, list) and rows and len(rows) == len(items) - 1,
                "Manifest must declare every payload exactly once",
            )
            paths: dict[str, Path] = {}
            for index, row in enumerate(rows):
                require(isinstance(row, dict), "Invalid exchange file record")
                name = row.get("path")
                require(
                    isinstance(name, str)
                    and name in archive.NameToInfo
                    and name != "exchange.json"
                    and name not in paths,
                    "Unknown or repeated payload",
                )
                require(
                    type(row.get("bytes")) is int
                    and row["bytes"] == archive.getinfo(name).file_size
                    and isinstance(row.get("sha256"), str)
                    and HEX.fullmatch(row["sha256"]),
                    "Invalid payload size or digest",
                )
                require(
                    PureWindowsPath(name).suffix.lower()
                    in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".json", ".onnx"}
                    or name == "SHA256SUMS",
                    "Unsupported payload type in exchange archive",
                )
                path = staging / str(index)
                with archive.open(name) as incoming, path.open("xb") as out:
                    shutil.copyfileobj(incoming, out, 1 << 20)
                require(file_hash(path) == row["sha256"], f"Checksum mismatch for {name}")
                paths[name] = path
            return manifest, paths
    except (zipfile.BadZipFile, NotImplementedError, EOFError) as exc:
        raise ValidationError("Unreadable exchange ZIP") from exc


def write_archive(
    target: Path,
    kind: str,
    identity: str,
    version: str,
    metadata: JsonObject,
    files: dict[str, Path | bytes],
) -> None:
    records = []
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for name, value in sorted(files.items()):
            digest = hashlib.sha256()
            count = 0
            with archive.open(name, "w", force_zip64=True) as dest:
                if isinstance(value, Path):
                    with value.open("rb") as src:
                        while block := src.read(1 << 20):
                            count += len(block)
                            digest.update(block)
                            dest.write(block)
                else:
                    digest.update(value)
                    count = len(value)
                    dest.write(value)
            records.append({"path": name, "bytes": count, "sha256": digest.hexdigest()})
        archive.writestr(
            "exchange.json",
            json_bytes(
                {
                    "schema": SCHEMA,
                    "kind": kind,
                    "id": identity,
                    "version": version,
                    "metadata": metadata,
                    "files": records,
                }
            ),
        )
