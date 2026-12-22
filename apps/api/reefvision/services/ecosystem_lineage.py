"""Resolve protected scientific identities against this project's frozen memberships."""

from collections import defaultdict
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from reefvision.db.models import DatasetVersionItem, ImageAsset
from reefvision.storage.ecosystem import HEX, JsonObject, require

SOURCE_IDENTITIES = (
    "source_group",
    "source_image_id",
    "specimen_id",
    "parent_colony_id",
    "fragment_id",
    "organism_id",
    "individual_id",
    "sequence_id",
    "imaging_session_id",
    "acquisition_session_id",
    "experimental_tank_id",
    "tank_id",
)

if TYPE_CHECKING:
    from reefvision.services.dataset_versions import CandidateImage


def check_supplement(origin: JsonObject, metadata: JsonObject, allow_experimental: bool) -> str:
    """Never infer human review from a legacy approval string or an operator opt-in."""
    quality = origin.get("quality", {})
    require(
        isinstance(quality, dict)
        and not quality.get("stale")
        and not origin.get("stale")
        and origin.get("technical_valid", True) is True
        and origin.get("synthetic") is True
        and origin.get("split") == "train",
        "Only current, technically valid synthetic training records can return.",
    )
    mode = metadata.get("qualification", "legacy")
    require(mode in ("experimental", "human_reviewed", "legacy"), "Unknown dataset review format.")
    require(origin.get("qualification", mode) == mode, "Mixed qualification states in dataset.")
    if mode == "experimental":
        require(
            allow_experimental,
            "Select experimental import and confirm pending biological review.",
        )
        require(
            metadata.get("application") == "ReefVision Synthesis"
            and metadata.get("purpose") == "experimental"
            and origin.get("review_status") == "pending"
            and origin.get("qualification") == mode
            and origin.get("review_basis") == "technical"
            and origin.get("technical_valid") is True
            and origin.get("stale") is False
            and type(origin.get("annotation_revision")) is int
            and origin["annotation_revision"] >= 1
            and isinstance(origin.get("generation"), dict)
            and bool(origin["generation"]),
            "Experimental data lack current technical or generation evidence.",
        )
    else:
        require(
            origin.get("review_status") == "approved",
            "Only approved synthetic training images may return",
        )
        require(
            metadata.get("purpose") != "experimental" and origin.get("review_basis") != "technical",
            "Experimental supplements require explicit, versioned review metadata.",
        )
        if mode == "human_reviewed":
            require(
                origin.get("review_basis") == "human"
                and origin.get("technical_valid") is True
                and origin.get("stale") is False,
                "Missing human-review or technical evidence.",
            )
    return str(mode)


def image_lineage(image: ImageAsset) -> JsonObject:
    metadata = image.metadata_json or {}
    origin = {**metadata, **metadata.get("ecosystem", {})}
    return {
        **origin,
        "source_sha256": image.sha256,
        "source_group": image.group_key or origin.get("source_group"),
    }


def identity_keys(row: JsonObject) -> set[tuple[str, str]]:
    return {
        (field, str(row[field]).strip().casefold())
        for field in ("source_sha256", *SOURCE_IDENTITIES)
        if row.get(field) is not None and str(row[field]).strip()
    }


class ProjectLineage:
    def __init__(self, db: Session, project_id: str):
        rows = db.execute(
            select(ImageAsset, DatasetVersionItem)
            .outerjoin(DatasetVersionItem, DatasetVersionItem.image_id == ImageAsset.id)
            .where(ImageAsset.project_id == project_id)
        )
        self.known: dict[str, JsonObject] = {}
        self.splits: dict[str, set[str]] = defaultdict(set)
        self.protected: set[tuple[str, str]] = set()
        related: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
        for image, frozen in rows:
            row = image_lineage(image)
            keys = identity_keys(row)
            if frozen and frozen.group_key:
                keys.update(identity_keys({"source_group": frozen.group_key}))
            for ancestor in row.get("ancestor_records", []):
                keys.update(identity_keys(ancestor))
            anchor = ("source_sha256", image.sha256)
            related[anchor].update(keys)
            for key in keys:
                related[key].add(anchor)
            self.known[image.sha256] = row
            if frozen:
                self.splits[image.sha256].add(frozen.split)
            if (frozen and frozen.split in ("validation", "val", "test")) or row.get("split") in (
                "validation",
                "val",
                "test",
            ):
                self.protected.update(identity_keys(row))
                if frozen and frozen.group_key:
                    self.protected.update(identity_keys({"source_group": frozen.group_key}))
                for ancestor in row.get("ancestor_records", []):
                    self.protected.update(identity_keys(ancestor))
        pending = list(self.protected)
        while pending:
            newly_protected = related[pending.pop()] - self.protected
            self.protected.update(newly_protected)
            pending.extend(newly_protected)

    def eligible(self, row: JsonObject, *, verify_origins: bool = True) -> bool:
        if identity_keys(row) & self.protected:
            return False
        history = row.get("ancestor_records", [])
        hashes = row.get("ancestors", [])
        if not isinstance(history, list) or not isinstance(hashes, list):
            return False
        if not all(isinstance(x, str) and HEX.fullmatch(x) for x in hashes):
            return False
        if not all(
            isinstance(a, dict) and isinstance(a.get("source_sha256"), str) for a in history
        ):
            return False
        origins = {entry["source_sha256"]: entry for entry in history}
        if set(origins) != set(hashes) or len(origins) != len(history):
            return False
        if row.get("synthetic") is True and not hashes:
            return False
        for sha, entry in origins.items():
            if sha == row["source_sha256"] or entry.get("split") != "train":
                return False
            if identity_keys(entry) & self.protected:
                return False
            if verify_origins:
                local = self.known.get(sha)
                if local is None or (self.splits[sha] | {local.get("split")}).isdisjoint({"train"}):
                    return False
                if identity_keys(local) & self.protected:
                    return False
                if not identity_keys(local).issubset(identity_keys(entry)):
                    return False
                if not set(local.get("ancestors", [])).issubset(origins):
                    return False
        return True


def train_pins(candidates: list["CandidateImage"]) -> set[str]:
    """Keep reviewed derivatives and all linked biological/source groups in training."""
    linked = set()
    for candidate in candidates:
        row = image_lineage(candidate.image)
        if row.get("synthetic") is True:
            require(
                row.get("split") == "train"
                and (
                    row.get("review_status") == "approved"
                    or (
                        row.get("qualification") == "experimental"
                        and row.get("review_status") == "pending"
                        and row.get("review_basis") == "technical"
                        and row.get("technical_valid") is True
                        and row.get("stale") is False
                    )
                ),
                "Synthetic images require reviewed training provenance",
            )
            linked.update(identity_keys(row))
            for origin in row.get("ancestor_records", []):
                linked.update(identity_keys(origin))
    if not linked:
        return set()
    pinned = set()
    changed = True
    while changed:
        changed = False
        for candidate in candidates:
            if candidate.image.id in pinned:
                continue
            keys = identity_keys(image_lineage(candidate.image))
            if keys & linked:
                pinned.add(candidate.image.id)
                linked.update(keys)
                changed = True
    return pinned
