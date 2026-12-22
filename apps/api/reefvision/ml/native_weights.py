"""Open the tensor-state ZIP format emitted by ReefVision's native writers."""

import re
from pathlib import Path
from typing import Any
from zipfile import ZIP_STORED, ZipFile

_MEMBER = re.compile(
    r"[^/\\]+/(data\.pkl|version|byteorder|\.format_version|\.storage_alignment|"
    r"\.data/serialization_id|data/[0-9]+)\Z"
)


def load_native_weights(path: Path, device: Any) -> Any:
    import torch

    # Validate and load the same open file so a concurrent replacement cannot change its format.
    with path.open("rb") as stream:
        if stream.read(4) != b"PK\x03\x04":
            raise ValueError("Expected a native tensor-state ZIP")
        with ZipFile(stream) as archive:
            members = archive.infolist()
            if not members or len(members) > 65536:
                raise ValueError("Unsupported native checkpoint entry count")
            names = set()
            prefixes = set()
            size = 0
            for member in members:
                match = _MEMBER.fullmatch(member.filename)
                if not match or member.compress_type != ZIP_STORED or member.flag_bits & 1:
                    raise ValueError("Unsupported member in native tensor-state checkpoint")
                name = match.group(1)
                if name in names:
                    raise ValueError("Duplicate native checkpoint member")
                names.add(name)
                prefixes.add(member.filename.split("/", 1)[0])
                size += member.file_size
            if len(prefixes) != 1 or not {"data.pkl", "version"} <= names or size > 8 * 1024**3:
                raise ValueError("Invalid native checkpoint structure or size")
        stream.seek(0)
        return torch.load(stream, map_location=device, weights_only=True)
