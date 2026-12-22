"""Known source-pixel targets for the controlled promotion experiment."""

import subprocess
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw

from reefvision.tests.test_pose_training_frame_leakage_workers import FRAME_COUNT, HEIGHT, WIDTH


def target_video(tmp: Path, variant: int) -> bytes:
    """Independent artificial recordings with identical anatomy and distinct pixel content."""
    out = tmp / f"target-{variant}.mp4"
    frames = []
    for frame in range(FRAME_COUNT):
        image = Image.new(
            "RGB", (WIDTH, HEIGHT), (16 + frame, 15 + variant // 4, 18 + variant // 6)
        )
        draw = ImageDraw.Draw(image)
        draw.ellipse((23, 21, 29, 27), fill=(245, 20, 20))
        draw.rectangle((40, 21, 46, 27), fill=(20, 245, 20))
        draw.point((variant % WIDTH, frame + 5), fill=(55, 56, 58))
        frames.append(image.tobytes())
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{WIDTH}x{HEIGHT}",
            "-r",
            "10",
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            "libx264rgb",
            "-crf",
            "0",
            "-threads",
            "1",
            str(out),
        ],
        input=b"".join(frames),
        check=True,
        timeout=20,
    )
    return out.read_bytes()
