from io import BytesIO
from pathlib import Path

import pytest

from reefvision.domain.errors import ValidationError
from reefvision.storage.models import stage_model_upload


def test_staging_stops_reading_at_the_model_limit(tmp_path: Path) -> None:
    class ChunkReader(BytesIO):
        def read(self, size: int = -1) -> bytes:
            return super().read(8)

    stream = ChunkReader(bytes(80))
    destination = tmp_path / "candidate.partial"
    with pytest.raises(ValidationError):
        stage_model_upload(stream, destination, 10)
    assert stream.tell() == 16
    assert not destination.exists()
