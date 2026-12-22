"""Offline, read-only validation. No authentication, tagging or upload capability."""

import argparse
import hashlib
import json
import re
from pathlib import Path

APP = "ReefVision"
VERSION = "2.0.1"
COMMIT = "663b1c23c893911bd2acf34a1516e3089a381362"
REQUIRED = [
    "DEVELOPMENT-STATUS.md",
    "RELEASE-READINESS.md",
    "SECURITY-REGISTER.md",
    "LICENSE-AND-REDISTRIBUTION.md",
    "BENCHMARK-RESULTS.md",
    "INSTALLER-INVENTORY.md",
    "BUILD-INSTRUCTIONS.md",
    "KNOWN-LIMITATIONS.md",
    "OWNER-ACTIONS.md",
    "GITHUB-RELEASE-DRAFT.md",
    "RELEASE-NOTES.md",
    "THIRD-PARTY-NOTICES.md",
    "docs/index.html",
    "SBOM/components.cdx.json",
    "license-inventory.csv",
    "SIGNING.md",
    "SOURCE-PRIVACY.md",
    "HARDWARE-COMPATIBILITY.md",
    "CITATION.cff",
    "guest-records.json",
    "SBOM/LICENSE-TEXTS.txt",
]
GATES = [
    "qualification",
    "security",
    "redistribution",
    "source_privacy",
    "scientific_claims",
    "hardware_scope",
    "owner_approval",
]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(p):
    return json.loads(p.read_bytes())


def inspect(root, proof=None, proof_digest=None):
    index = read(root / "release.json")
    require(
        [index[k] for k in ("application", "version", "commit")] == [APP, VERSION, COMMIT],
        "Wrong product, version or tested commit",
    )
    require(
        index["publish"] is False and index["upload_assets"] == [], "Snapshot must remain private"
    )
    require(
        index.get("qualification") is True and all(index.get(k) is False for k in GATES[1:]),
        "Unexpected historical gate state",
    )
    guest = read(root / "guest-records.json")
    require(
        guest["commit"] == COMMIT
        and [x["role"] for x in guest["guests"] if x["status"] == "passed"] == ["clean", "upgrade"],
        "Missing guest evidence",
    )
    for n in REQUIRED:
        require(
            (root / n).is_file() and (root / n).stat().st_size > 0, "Required file missing " + n
        )
    sb = read(root / "SBOM/components.cdx.json")
    require(
        sb.get("bomFormat") == "CycloneDX" and len(sb.get("components", [])) > 0,
        "Missing component inventory",
    )
    expected = {}
    for line in (root / "SHA256SUMS.txt").read_text(encoding="utf8").splitlines():
        digest, n = line.split("  ", 1)
        p = root / n
        require(
            p.resolve().is_relative_to(root.resolve()) and n not in expected and p.is_file(),
            "Invalid inventory path",
        )
        require(re.fullmatch("[0-9a-f]{64}", digest) and sha(p) == digest, "Changed content " + n)
        expected[n] = digest
    require(
        set(expected)
        == {
            p.relative_to(root).as_posix()
            for p in root.rglob("*")
            if p.is_file() and p != root / "SHA256SUMS.txt"
        },
        "Incomplete inventory",
    )
    pins = {
        "ARCHIVE.sha256": "14dd75629c6d3053529eb5a7088761bd8f616e557d07f1230f8784e9ccac75ab",
        "COMPONENTS.sha256": "fa1e68e9afdecffde42d69379fa3c673bee754507af9b2c106ad2374e64c742b",
        "PARTS.sha256": "fdd03fa9fd60b809ff7580d540c507c6b3e91ed977213f008d476549b5f87d67",
        "ReefVision-2.0.1-Windows-x64.zip.001": "1771080a2f5dd5b65972536ce5db8971cc01b873b90bf8334a94a6d09c15b740",
        "ReefVision-2.0.1-Windows-x64.zip.002": "63cd89a20a3f47512da1dd99abc89fc773fa96f036b272879821975d588a4190",
        "Restore-Installer.ps1": "31f3a0707fe394fdf240cff0e4fa9769c131eb3e8d88b51bb7b2a48aaf527cf9",
    }
    require(
        len(pins) == len(index["media"])
        and pins == {r["file"]: r["sha256"] for r in index["media"]},
        "Wrong media identity",
    )
    for item in index["media"]:
        require(
            (root / "Media-HOLD" / item["file"]).stat().st_size == item["bytes"], "Size mismatch"
        )
    require(
        guest["sha256"] == "830717c088dd8cb5c3b443cc1bba3ea1a96410edbd840d01407c20cff70c028a",
        "Wrong test media",
    )
    require({p.name for p in (root / "Media-HOLD").iterdir()} == set(pins), "Unlisted media")
    for f, h in pins.items():
        require(
            expected.get("Media-HOLD/" + f) == h
            and (root / "Media-HOLD" / f).stat().st_size < 2**31,
            "Media failed " + f,
        )
    if APP == "ReefVision":
        require(
            index["components"]
            == {
                "ReefVision_2.0.1_x64_en-US.msi": {
                    "bytes": 301641764,
                    "sha256": "830717c088dd8cb5c3b443cc1bba3ea1a96410edbd840d01407c20cff70c028a",
                },
                "rv1.cab": {
                    "bytes": 486904327,
                    "sha256": "9857693ded2364f0aff20b1cfdb1369fe922a02328682d61ac3af199ef45472c",
                },
                "rv2.cab": {
                    "bytes": 244221934,
                    "sha256": "0029e694e6301180395377c9b6dc7a51019fd933c95cadf6b9c61a420f07c70f",
                },
                "rv3.cab": {
                    "bytes": 674249506,
                    "sha256": "c2c6bd63bb1dd23ef67c2856085e2ba35a67d792730f6a14a5c15ff7e2948e86",
                },
                "rv4.cab": {
                    "bytes": 598217290,
                    "sha256": "d5369195217b8198cbbc5c254adc8e4adc184cda99727730b41cffb2e67225a2",
                },
                "rv5.cab": {
                    "bytes": 339581224,
                    "sha256": "10772727a1ffcb47aa51fbbdf48325e56ece45135626a8d83bb80c2571f9cb09",
                },
                "rv6.cab": {
                    "bytes": 651376367,
                    "sha256": "e2852565542aba5cbd1e58fce34815087915ff36978f27d20f0164114c7e5795",
                },
            }
            and len(index["components"]) == 7
            and index["combined"]
            == "8e4ac4dc80785fefe201652b6694e4e26662b9758b43f47a93ee32742209d149",
            "Missing cabinet or wrong combined digest",
        )
        import zipfile, tempfile

        with tempfile.TemporaryFile() as z:
            h = hashlib.sha256()
            for part in sorted((root / "Media-HOLD").glob("*.zip.00?")):
                with part.open("rb") as f:
                    while block := f.read(2**20):
                        h.update(block)
                        z.write(block)
            require(h.hexdigest() == index["combined"], "Reassembly mismatch")
            with zipfile.ZipFile(z) as archive:
                for name, record in index["components"].items():
                    match = [n for n in archive.namelist() if Path(n).name == name]
                    require(len(match) == 1, "Installer component missing or duplicated")
                    with archive.open(match[0]) as f:
                        require(
                            hashlib.file_digest(f, "sha256").hexdigest() == record["sha256"],
                            "Corrupt MSI or cabinet",
                        )
    if proof is not None:
        require(proof_digest and sha(proof) == proof_digest, "Untrusted external record")
        record = read(proof)
        require(
            record.get("commit") == COMMIT
            and record.get("version") == VERSION
            and record.get("application") == APP,
            "Approval identity",
        )
        require(record.get("inventory") == sha(root / "SHA256SUMS.txt"), "Approval inventory")
        for k in GATES:
            require(record.get(k) is True and index.get(k) is True, "Closed gate " + k)
    return "Local integrity verified. No publication action."


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("--approval", type=Path)
    p.add_argument("--approval-sha256")
    args = p.parse_args()
    print(inspect(args.root, args.approval, args.approval_sha256))
