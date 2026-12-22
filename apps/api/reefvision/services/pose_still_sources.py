"""Present an original gallery still to the native per-animal pose editor."""

import hashlib
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import imageio_ffmpeg  # type: ignore[import-untyped]
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from reefvision.config import Settings
from reefvision.db.models import ImageAsset, VideoAsset
from reefvision.domain.errors import NotFoundError, ValidationError
from reefvision.schemas.videos import VideoAssetResponse
from reefvision.services.video_assets import VideoAssetService
from reefvision.storage.models import hash_model_file
from reefvision.storage.projects import resolve_managed_project_path


def prepare_pose_still(
    session: Session, settings: Settings, project_id: str, image_id: str
) -> VideoAssetResponse:
    image = session.get(ImageAsset, image_id)
    if image is None or image.project_id != project_id:
        raise NotFoundError("Project gallery image not found")
    original = resolve_managed_project_path(settings, image.managed_path)
    if not original.is_file() or hash_model_file(original) != (image.sha256, image.file_size_bytes):
        raise ValidationError("The original gallery image no longer matches its import fingerprint")
    existing = session.scalar(
        select(VideoAsset).where(
            VideoAsset.project_id == project_id,
            VideoAsset.metadata_json["pose_still_source"]["image_id"].as_string() == image.id,
        )
    )
    if existing:
        return VideoAssetResponse.model_validate(existing)
    with Image.open(original) as source:
        if (
            source.mode not in {"RGB", "L"}
            or source.getexif().get(274, 1) != 1
            or getattr(source, "n_frames", 1) != 1
        ):
            raise ValidationError(
                "Still pose currently accepts single 8-bit RGB or grayscale images "
                "in source orientation"
            )
        width, height = source.size
        pixels = source.convert("RGB").tobytes()
    if (width, height) != (image.width_px, image.height_px):
        raise ValidationError("Original image geometry differs from its stored pixel dimensions")
    with TemporaryDirectory() as tmp:
        carrier = Path(tmp) / "still.avi"
        try:
            subprocess.run(
                [
                    imageio_ffmpeg.get_ffmpeg_exe(),
                    "-nostdin",
                    "-loglevel",
                    "error",
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgb24",
                    "-s",
                    f"{width}x{height}",
                    "-r",
                    "1",
                    "-i",
                    "pipe:0",
                    "-an",
                    "-frames:v",
                    "1",
                    "-c:v",
                    "ffv1",
                    "-pix_fmt",
                    "bgr0",
                    "-threads",
                    "1",
                    "-metadata",
                    f"comment=ReefVision gallery {image.id} {image.sha256}",
                    str(carrier),
                ],
                input=pixels,
                capture_output=True,
                check=True,
                timeout=120,
            )
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            raise ValidationError(
                "The bundled encoder could not prepare the lossless pose still"
            ) from exc
        capture = cv2.VideoCapture(str(carrier))
        try:
            ok, frame = capture.read()
            if (
                not ok
                or (frame.shape[1], frame.shape[0]) != (width, height)
                or cv2.cvtColor(frame, cv2.COLOR_BGR2RGB).tobytes() != pixels
                or capture.read()[0]
            ):
                raise ValidationError(
                    "The still carrier did not reproduce the original RGB pixels exactly"
                )
        finally:
            capture.release()
        with carrier.open("rb") as stream:
            saved = VideoAssetService(session, settings).import_video(
                project_id,
                filename=image.original_filename + ".still.avi",
                stream=stream,
                media_type="video/x-msvideo",
            )
    video = session.get(VideoAsset, saved.id)
    assert video is not None
    video.metadata_json = {
        **video.metadata_json,
        "pose_still_source": {
            "image_id": image.id,
            "image_sha256": image.sha256,
            "rgb_sha256": hashlib.sha256(pixels).hexdigest(),
            "original_filename": image.original_filename,
            "group_key": image.group_key,
            "source_time_seconds": None,
            "media_kind": "still_image",
        },
    }
    session.commit()
    return VideoAssetResponse.model_validate(video)
