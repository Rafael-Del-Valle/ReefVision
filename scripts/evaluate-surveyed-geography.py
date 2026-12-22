"""Score independently surveyed targets using frozen ReefVision geographic estimates."""

import argparse
import hashlib
import json
from pathlib import Path

from reefvision.geospatial.independent_reference import (
    EstimateSet,
    Survey,
    evaluate_independent_reference,
)


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", choices=["survey", "estimates"])
    for name in ("survey", "estimates", "reference-source", "calibration", "output"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    if args.schema:
        schema = Survey if args.schema == "survey" else EstimateSet
        print(json.dumps(schema.model_json_schema(), indent=2))
        return
    if not all((args.survey, args.estimates, args.reference_source, args.calibration, args.output)):
        parser.error("Scoring requires survey, estimates, reference-source, calibration and output.")
    survey = Survey.model_validate_json(args.survey.read_bytes())
    estimates = EstimateSet.model_validate_json(args.estimates.read_bytes())
    if (
        sha(args.reference_source) != survey.reference_source_sha256
        or sha(args.calibration) != estimates.calibration_sha256
    ):
        parser.error(
            "Reference-source or camera-calibration bytes differ from their recorded digest."
        )
    report = evaluate_independent_reference(survey, estimates)
    result = {
        "survey_metadata": survey.model_dump(mode="json", exclude={"points"}),
        "projection_metadata": estimates.model_dump(mode="json", exclude={"estimates"}),
        "survey_file_sha256": sha(args.survey),
        "estimate_file_sha256": sha(args.estimates),
        "results": report.model_dump(mode="json"),
    }
    # A report is a new artifact. Preserve both input and earlier output files.
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
