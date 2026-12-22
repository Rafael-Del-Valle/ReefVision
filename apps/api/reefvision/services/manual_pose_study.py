"""Freeze a researcher's first hand-labelled pose recording through the native review ledger."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from reefvision.db.models import (
    PoseActiveLearningCandidate,
    PoseActiveLearningRound,
    PoseTrainingDataset,
    Project,
    VideoAsset,
    VideoTrack,
)
from reefvision.domain.errors import ConflictError, NotFoundError, ValidationError
from reefvision.schemas.pose_active_learning import PoseActiveLearningReviewRequest
from reefvision.schemas.pose_training_datasets import (
    PoseTrainingDatasetCreateRequest,
    PoseTrainingDatasetResponse,
)
from reefvision.schemas.temporal_reefpose import ReefPoseSourceGrouping
from reefvision.services.pose_active_learning import PoseActiveLearningService
from reefvision.services.pose_training_datasets import PoseTrainingDatasetService
from reefvision.storage.datasets import canonical_json_sha256


class ManualPoseTrack(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    track_id: str = Field(min_length=1, max_length=36)
    revision: int = Field(ge=1)
    animal_id: str = Field(min_length=1, max_length=200)


class ManualPoseDatasetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    role: Literal["training", "validation", "evaluation"]
    recording_id: str = Field(min_length=1, max_length=200)
    tracks: list[ManualPoseTrack] = Field(min_length=1, max_length=500)
    reviewed_by: str = Field(min_length=1, max_length=100)
    confirmed: Literal[True]


def freeze_manual_pose_dataset(
    session: Session, project_id: str, video_id: str, request: ManualPoseDatasetRequest
) -> PoseTrainingDatasetResponse:
    # Acquire the project write lock before inspecting existing reservations or track revisions.
    session.execute(update(Project).where(Project.id == project_id).values(id=project_id))
    video = session.get(VideoAsset, video_id)
    if video is None or video.project_id != project_id:
        raise NotFoundError("Source recording does not belong to this project")
    items: list[dict[str, Any]] = []
    schema = None
    all_groups: set[str] = set()
    source_tracks = set()
    for requested in sorted(request.tracks, key=lambda t: t.track_id):
        track = session.get(VideoTrack, requested.track_id)
        if (
            track is None
            or track.video_id != video.id
            or track.deleted_at is not None
            or track.id in source_tracks
        ):
            raise ValidationError("Choose distinct active tracks from the selected recording")
        source_tracks.add(track.id)
        if (
            track.revision != requested.revision
            or track.status != "verified"
            or track.source_model_id
            or track.source_job_id
        ):
            raise ConflictError("Freeze the current verified manual track revision")
        meta = track.metadata_json or {}
        binding = meta.get("pose_landmark_schema") or {}
        if (
            meta.get("source") != "human"
            or not binding.get("schema_id")
            or not binding.get("content_hash")
        ):
            raise ValidationError("A saved anatomy revision and a manual pose track are required")
        if schema and schema != binding:
            raise ValidationError("Use the same anatomy revision for all selected animals")
        schema = binding
        grouping = ReefPoseSourceGrouping(
            recording_id=request.recording_id, animal_id=requested.animal_id
        )
        all_groups.update(grouping.split_tokens())
        previous_count = len(items)
        for frame in track.keyframes_json:
            observations = frame.get("pose_observations") or []
            if not observations:
                continue
            if any(o.get("source") != "manual" for o in observations):
                raise ValidationError(
                    "Manual bootstrap requires hand-labelled landmark observations"
                )
            if not any(o.get("status") in {"visible", "occluded"} for o in observations):
                raise ValidationError("Each reviewed pose frame must locate an animal landmark")
            items.append(
                {
                    "video_track_id": track.id,
                    "track_revision": track.revision,
                    "focus_frame": int(frame["frame"]),
                    "source_grouping": grouping.model_dump(),
                }
            )
        if len(items) == previous_count:
            raise ValidationError("Each selected animal must have a hand-labelled source frame")
    if not items or not schema:
        raise ValidationError("Label and verify at least one source frame before freezing a cohort")
    still = (video.metadata_json or {}).get("pose_still_source") or {}
    if still.get("group_key"):
        all_groups.add("gallery:" + str(still["group_key"]).strip().casefold())
    tokens = sorted(all_groups)
    manifest = {
        "schema_version": "first-manual-pose-review-0001",
        "project_id": project_id,
        "video_id": video_id,
        "video_sha256": video.sha256,
        "still_rgb_sha256": still.get("rgb_sha256"),
        "schema_id": schema["schema_id"],
        "schema_revision": schema["schema_revision"],
        "content_hash": schema["content_hash"],
        "role": request.role,
        "groups": tokens,
        "items": items,
    }
    digest = canonical_json_sha256(manifest)
    rounds = session.scalars(
        select(PoseActiveLearningRound).where(PoseActiveLearningRound.project_id == project_id)
    )
    round_record = None
    for old in rounds:
        old_manifest = old.selection_manifest_json or {}
        if old_manifest.get("schema_version") != manifest["schema_version"]:
            continue
        if old.selection_sha256 == digest:
            round_record = old
        if old_manifest.get("role") != request.role and (
            old.video_id == video_id
            or old_manifest.get("video_sha256") == video.sha256
            or (
                still.get("rgb_sha256")
                and old_manifest.get("still_rgb_sha256") == still["rgb_sha256"]
            )
            or all_groups.intersection(old_manifest.get("groups", []))
        ):
            raise ConflictError(
                "This recording, individual or acquisition group is reserved for another split"
            )
    if round_record is None:
        name = f"{request.role.title()} · {video.original_filename}"[:200]
        round_record = PoseActiveLearningRound(
            project_id=project_id,
            video_id=video.id,
            name=name,
            status="open",
            selection_unit="frame",
            requested_size=len(items),
            selected_count=len(items),
            clip_radius_frames=0,
            minimum_frame_spacing=0,
            model_ids_json=[],
            scoring_config_json={"algorithm": "human_manual_bootstrap", "algorithm_version": "1"},
            selection_manifest_json=manifest,
            selection_sha256=digest,
            created_by=request.reviewed_by,
        )
        session.add(round_record)
        session.flush()
        for item in items:
            provenance = {
                "source": "human_manual_bootstrap",
                "video_sha256": video.sha256,
                "source_grouping": item["source_grouping"],
                "recorded_group_tokens": tokens,
                "split_role": request.role,
            }
            session.add(
                PoseActiveLearningCandidate(
                    round_id=round_record.id,
                    video_track_id=item["video_track_id"],
                    focus_frame=item["focus_frame"],
                    frame_start=item["focus_frame"],
                    frame_end=item["focus_frame"],
                    acquisition_score=0.0,
                    score_components_json={},
                    reason_codes_json=["human_manual_bootstrap"],
                    pose_schema_id=schema["schema_id"],
                    pose_schema_revision=schema["schema_revision"],
                    source_track_revision=item["track_revision"],
                    source_model_ids_json=[],
                    source_job_ids_json=[],
                    provenance_json=provenance,
                    provenance_sha256=canonical_json_sha256(provenance),
                    review_status="pending",
                )
            )
        session.flush()
    reviewer = PoseActiveLearningService(session)
    for candidate in list(
        session.scalars(
            select(PoseActiveLearningCandidate).where(
                PoseActiveLearningCandidate.round_id == round_record.id
            )
        )
    ):
        if candidate.review_status != "verified":
            reviewer.review_candidate(
                candidate.id,
                PoseActiveLearningReviewRequest(
                    action="verify",
                    reviewed_by=request.reviewed_by,
                    verified_track_revision=candidate.source_track_revision,
                    note="Explicit source-frame review for a manual first-study cohort",
                ),
                commit=False,
            )
    return PoseTrainingDatasetService(session).create_from_round(
        round_record.id,
        PoseTrainingDatasetCreateRequest(name=round_record.name, created_by=request.reviewed_by),
    )


class ManualPoseCohort(BaseModel):
    role: Literal["training", "validation", "evaluation"]
    dataset: PoseTrainingDatasetResponse


def manual_pose_cohorts(session: Session, project_id: str) -> list[ManualPoseCohort]:
    if not session.get(Project, project_id):
        raise NotFoundError("Project not found")
    rows = session.execute(
        select(PoseTrainingDataset, PoseActiveLearningRound)
        .join(
            PoseActiveLearningRound,
            PoseTrainingDataset.source_round_id == PoseActiveLearningRound.id,
        )
        .where(
            PoseTrainingDataset.project_id == project_id, PoseTrainingDataset.status == "complete"
        )
        .order_by(PoseTrainingDataset.created_at.desc(), PoseTrainingDataset.id)
    )
    return [
        ManualPoseCohort(
            role=origin.selection_manifest_json["role"],
            dataset=PoseTrainingDatasetResponse.model_validate(dataset),
        )
        for dataset, origin in rows
        if origin.selection_manifest_json.get("schema_version") == "first-manual-pose-review-0001"
    ]
