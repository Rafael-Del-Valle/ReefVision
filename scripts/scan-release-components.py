"""Query public OSV metadata for package names and versions in a release SBOM."""

import argparse
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import requests

ECOSYSTEMS = {"pypi": "PyPI", "npm": "npm", "cargo": "crates.io"}
API = "https://api.osv.dev/v1"


def fetch(path, payload=None):
    for attempt in range(4):
        try:
            response = requests.request(
                "GET" if payload is None else "POST", API + path, json=payload, timeout=(10, 45)
            )
            response.raise_for_status()
            return response.json()
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(2**attempt)


def query_for(component):
    kind = component["purl"].split(":", 1)[1].split("/", 1)[0]
    version = component["version"]
    if kind == "pypi":
        version = version.split("+")[0]
    return {
        "package": {"name": component["name"], "ecosystem": ECOSYSTEMS[kind]},
        "version": version,
    }


def scan(bom):
    packages = [c for c in bom["components"] if "purl" in c]
    rows = []
    for start in range(0, len(packages), 100):
        batch = packages[start : start + 100]
        queries = [query_for(component) for component in batch]
        results = fetch("/querybatch", {"queries": queries})["results"]
        for component, query, result in zip(batch, queries, results, strict=True):
            ids = {v["id"] for v in result.get("vulns", [])}
            while token := result.get("next_page_token"):
                result = fetch("/query", {**query, "page_token": token})
                ids.update(v["id"] for v in result.get("vulns", []))
            if ids:
                rows.append(
                    {
                        "purl": component["purl"],
                        "sources": component["properties"],
                        "queried": query,
                        "ids": sorted(ids),
                    }
                )
    keys = sorted({key for row in rows for key in row["ids"]})
    with ThreadPoolExecutor(max_workers=6) as workers:
        details = dict(
            zip(keys, workers.map(lambda key: fetch("/vulns/" + quote(key)), keys), strict=True)
        )
    return {
        "source": bom["metadata"]["component"]["version"],
        "utc": datetime.now(UTC).isoformat(),
        "query_endpoint": API + "/querybatch",
        "queried_components": len(packages),
        "files_without_package_id": sum(c["type"] == "file" for c in bom["components"]),
        "affected_components": rows,
        "advisories": details,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    raw = args.inventory.read_bytes()
    result = scan(json.loads(raw))
    result["input_sha256"] = hashlib.sha256(raw).hexdigest()
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(
        f"Queried {result['queried_components']} packages. "
        f"{len(result['affected_components'])} returned advisories."
    )


if __name__ == "__main__":
    main()
