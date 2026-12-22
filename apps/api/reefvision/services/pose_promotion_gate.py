"""Assess localization evidence against criteria pinned before native training."""

from math import isfinite
from typing import Any

from reefvision.schemas.guided_reefpose import PosePromotionCriteria


def pose_promotion_gate(
    report: dict[str, Any],
    candidate_id: str,
    incumbent_id: str | None,
    criteria: PosePromotionCriteria,
) -> dict[str, Any]:
    rows = {row["model_id"]: row["metrics"] for row in report["models"]}
    blockers: list[str] = []

    def number(value: object) -> float | None:
        return (
            float(value)
            if isinstance(value, (float, int)) and not isinstance(value, bool) and isfinite(value)
            else None
        )

    def measures(row: dict[str, Any]) -> tuple[float | None, float | None]:
        return number(row.get("localization_coverage")), number((row.get("pck") or {}).get("0.1"))

    candidate = rows.get(candidate_id, {})
    coverage, pck = measures(candidate)
    references = number(candidate.get("visible_reference_count"))
    if report.get("exclusions") or candidate_id not in rows:
        blockers.append("Every requested model must complete evaluation")
    if report.get("configuration", {}).get("instance_mode") == "reviewed_box":
        blockers.append(
            "Reviewed-box localization cannot establish full-frame discovery for activation"
        )
    if references is None or references < criteria.minimum_visible_references:
        blockers.append("Insufficient visible reference landmarks")
    if coverage is None or coverage < criteria.minimum_localization_coverage:
        blockers.append("Matched-visible coverage is below the preregistered minimum")
    if pck is None or pck < criteria.minimum_pck_at_point_one:
        blockers.append("PCK at 0.1 is below the preregistered minimum")
    if incumbent_id:
        prior_coverage, prior_pck = measures(rows.get(incumbent_id, {}))
        if prior_coverage is None or prior_pck is None:
            blockers.append("Active checkpoint lacks comparable held-out localization evidence")
        elif (
            coverage is not None
            and pck is not None
            and (coverage < prior_coverage or pck < prior_pck)
        ):
            blockers.append("Candidate coverage or PCK regressed against the active checkpoint")
    return {
        "policy": "reefpose-heldout-localization-v1",
        "criteria": criteria.model_dump(mode="json"),
        "eligible": not blockers,
        "blockers": blockers,
        "visible_references": references,
        "localization_coverage": coverage,
        "pck_at_point_one": pck,
        "compared_active_model_id": incumbent_id,
    }
