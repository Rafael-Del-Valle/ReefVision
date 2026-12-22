"""Score one frozen detection split with the approved local ReefVision model and tiled worker."""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
import time
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from zipfile import ZipFile

import httpx
import numpy as np
import torch
from ultralytics.models.yolo.detect import DetectionValidator
from ultralytics.utils.metrics import ap_per_class

from reefvision.schemas.models import DetectionTiling, InferenceJobCreateRequest
from reefvision.storage.datasets import canonical_json_bytes

SCORER_VERSION = "8.3.228"
BOX = ("x_min", "y_min", "x_max", "y_max")


def metrics(truth, detections, names, workdir, operating_confidence=0.25):
    if version("ultralytics") != SCORER_VERSION:
        raise ValueError(f"Use the qualified Ultralytics {SCORER_VERSION} scorer")
    if truth.keys() != detections.keys():
        raise ValueError("Every frozen image needs an inference result, including empty images")
    target = []
    predicted = []
    confidence = []
    matches = []
    count_errors = []
    validator = DetectionValidator(save_dir=workdir)
    for image_id, references in truth.items():
        rows = detections[image_id]
        classes = [cls for cls, _ in references]
        labels = [cls for cls, _, _ in rows]
        target.extend(classes)
        predicted.extend(labels)
        confidence.extend(score for _, score, _ in rows)
        count_errors.append(
            sum(score >= operating_confidence for _, score, _ in rows) - len(references)
        )
        pred = {
            "cls": torch.tensor(labels),
            "bboxes": torch.tensor([box for _, _, box in rows], dtype=torch.float32).reshape(-1, 4),
        }
        gt = {
            "cls": torch.tensor(classes),
            "bboxes": torch.tensor([box for _, box in references], dtype=torch.float32).reshape(
                -1, 4
            ),
        }
        matches.append(validator._process_batch(pred, gt)["tp"])
    if not target:
        raise ValueError("The split contains no reference boxes for computing mAP")
    result = ap_per_class(
        np.concatenate(matches),
        np.asarray(confidence),
        np.asarray(predicted),
        np.asarray(target),
        names=names,
    )
    aps, ids = result[5:7]
    by_class = {int(cls): values.tolist() for cls, values in zip(ids, aps, strict=True)}
    support, counts = Counter(target), Counter(predicted)
    return {
        "scorer": f"Ultralytics {SCORER_VERSION} DetectionValidator matching and ap_per_class",
        "iou_thresholds": [round(float(iou), 2) for iou in validator.iouv],
        "map50": float(aps[:, 0].mean()),
        "map50_95": float(aps.mean()),
        "count_at_operating_confidence": {
            "confidence": operating_confidence,
            "mean_absolute_error_per_image": float(np.mean(np.abs(count_errors))),
            "mean_bias_per_image": float(np.mean(count_errors)),
        },
        "per_class": [
            {
                "index": i,
                "name": name,
                "ground_truth_count": support[i],
                "prediction_count": counts[i],
                "ap_by_iou": by_class.get(i),
            }
            for i, name in sorted(names.items())
        ],
    }


def frozen_cohort(manifest, split):
    ids, digests, groups = set(), set(), {}
    selected = []
    for item in manifest["items"]:
        ident, digest = item["image_id"], item["image_sha256"]
        if ident in ids or digest in digests:
            raise ValueError("Repeated image identity or checksum in the frozen dataset")
        ids.add(ident)
        digests.add(digest)
        group = item["group_key"]
        if group is not None and groups.setdefault(group, item["split"]) != item["split"]:
            raise ValueError("A sampling group crosses frozen split assignments")
        if item["split"] == split:
            if item["annotation_status"] != "reviewed":
                raise ValueError(f"Reference image {ident} has not been reviewed")
            selected.append(item)
    if not any(item["annotations"] for item in selected):
        raise ValueError(f"No reviewed reference boxes in frozen split {split}")
    return selected


def verify_export(path: Path, expected: bytes) -> None:
    name = "dataset-version-manifest.json"
    with ZipFile(path) as archive:
        matches = [member for member in archive.infolist() if member.filename == name]
        if len(matches) != 1:
            raise ValueError("Expected exactly one dataset-version-manifest.json in the export")
        member = matches[0]
        if member.file_size != len(expected):
            raise ValueError("Exported manifest size differs from the verified frozen dataset")
        with archive.open(member) as stream:
            for pos in range(0, len(expected), 65536):
                chunk = expected[pos : pos + 65536]
                if stream.read(len(chunk)) != chunk:
                    raise ValueError(
                        "Exported manifest bytes differ from the verified frozen dataset"
                    )


def score(api, args):
    if not args.confidence_floor <= args.operating_confidence <= 1:
        raise ValueError(
            "Operating confidence must be between the inference confidence floor and one"
        )

    def get(path, **kwargs):
        return api.get(path, **kwargs).raise_for_status().json()

    installed = get(f"dataset-versions/{args.dataset_version_id}/manifest")
    manifest = installed["manifest_json"]
    expected = canonical_json_bytes(manifest)
    if (
        installed["manifest_sha256"] != args.manifest_sha256
        or hashlib.sha256(expected).hexdigest() != args.manifest_sha256
        or manifest["dataset_version"]["id"] != args.dataset_version_id
    ):
        raise ValueError("The open project's frozen dataset differs from the supplied ID or digest")
    verify_export(args.export, expected)
    project = manifest["project"]["id"]
    cohort = frozen_cohort(manifest, args.split)
    model = get(f"models/{args.model_id}")
    if (model["project_id"], model["task"], model["provider_name"], model["sha256"]) != (
        project,
        "detect",
        "ultralytics",
        args.model_sha256,
    ):
        raise ValueError("Select the registered project detector with the pinned checksum")
    classes = {c["id"]: c for c in manifest["class_map"]}
    mapping = model["class_map_json"]["mapping"]
    labels = model["class_map_json"]["labels"]
    if (
        len(labels) != len(classes)
        or set(labels) != set(mapping)
        or len(mapping) != len(classes)
        or set(mapping.values()) != set(classes)
    ):
        raise ValueError("Model labels must map one-to-one onto the frozen class map")
    names = {c["class_index"]: c["name"] for c in classes.values()}
    pins = {row["image_id"]: row["image_sha256"] for row in cohort}
    request = InferenceJobCreateRequest(
        model_id=args.model_id,
        image_ids=list(pins),
        device=args.device,
        confidence_threshold=args.confidence_floor,
        iou_threshold=args.tile_iou,
        tiling=DetectionTiling(input_size=args.input_size, merge_iou=args.merge_iou),
        source_pins={"checkpoint_sha256": args.model_sha256, "images": pins},
    ).model_dump(mode="json", exclude_none=True)
    if args.job_id:
        job = get(f"jobs/{args.job_id}")
    else:
        job = api.post(f"projects/{project}/inference-jobs", json=request).raise_for_status().json()
    print(f"Checking inference job {job['id']}", flush=True)
    actual = InferenceJobCreateRequest.model_validate(job["request_json"])
    if (job["project_id"], job["job_type"]) != (project, "inference") or actual != (
        InferenceJobCreateRequest.model_validate(request)
    ):
        raise ValueError("Inference job settings, model or frozen membership differ")
    deadline = time.monotonic() + args.timeout
    while job["status"] in {"queued", "running"}:
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Check job {job['id']} in Jobs and resume scoring with --job-id")
        time.sleep(1)
        job = get(f"jobs/{job['id']}")
    if job["status"] != "succeeded" or job["result_json"]["processed_images"] != len(pins):
        raise ValueError(f"Incomplete inference job {job['id']}: {job.get('error_message')}")

    truth, detections = {}, {}
    for item in cohort:
        image_id = item["image_id"]
        truth[image_id] = [(a["class_index"], [a[key] for key in BOX]) for a in item["annotations"]]
        rows = get(f"images/{image_id}/prediction-proposals", params={"model_id": args.model_id})
        detections[image_id] = []
        for p in rows["items"]:
            if p["inference_job_id"] != job["id"]:
                continue
            if (
                p["was_edited"]
                or p["geometry_kind"] != "bounding_box"
                or p["model_checksum"] != args.model_sha256
                or p["predicted_index"] is None
                or not 0 <= p["predicted_index"] < len(labels)
                or labels[p["predicted_index"]] != p["predicted_label"]
                or mapping[p["predicted_label"]] != p["label_class_id"]
            ):
                raise ValueError("Edited or inconsistent predictions cannot be scored")
            cls = classes[p["label_class_id"]]["class_index"]
            detections[image_id].append((cls, p["confidence"], [p[key] for key in BOX]))
    if sum(map(len, detections.values())) != job["result_json"]["proposal_count"]:
        raise ValueError("Stored proposal count differs from the completed job")
    with tempfile.TemporaryDirectory() as scratch:
        measures = metrics(truth, detections, names, Path(scratch), args.operating_confidence)
    return {
        "dataset_version_id": args.dataset_version_id,
        "manifest_sha256": args.manifest_sha256,
        "split": args.split,
        "job_id": job["id"],
        "inference_request": request,
        "model_class_mapping": mapping,
        "metrics": measures,
        "merged_predictions_class_confidence_xyxy": detections,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--export", type=Path, required=True, help="Immutable ReefVision YOLO export ZIP"
    )
    parser.add_argument("--manifest-sha256", required=True)
    parser.add_argument("--dataset-version-id", required=True)
    parser.add_argument("--model-id", required=True)
    parser.add_argument("--model-sha256", required=True)
    parser.add_argument(
        "--port", type=int, required=True, help="Qualification profile loopback API port"
    )
    parser.add_argument("--split", choices=("validation", "test"), required=True)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--input-size", type=int, help="Model input long side in pixels")
    parser.add_argument("--confidence-floor", type=float, default=0.001)
    parser.add_argument(
        "--operating-confidence", type=float, default=0.25, help="Threshold for count errors"
    )
    parser.add_argument("--tile-iou", type=float, default=0.5)
    parser.add_argument("--merge-iou", type=float, default=0.45)
    parser.add_argument("--job-id", help="Reuse a matching source-pinned job from this profile")
    parser.add_argument("--timeout", type=float, default=3600, help="Seconds to wait for inference")
    parser.add_argument("--output", type=Path, required=True, help="New JSON results file")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output file")
    with httpx.Client(
        base_url=f"http://127.0.0.1:{args.port}/api/v1/", timeout=120, trust_env=False
    ) as api:
        report = score(api, args)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
