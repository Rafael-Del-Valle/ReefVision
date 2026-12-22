from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator


class Deployment(BaseModel):
    input_size: int = Field(default=640, ge=32, le=4096, multiple_of=32)
    confidence: float = Field(default=0.25, ge=0, le=1)
    iou: float = Field(default=0.45, gt=0, le=1)
    profile: Literal["full_frame", "thesis_tiling", "custom_tiling"] = "full_frame"
    tile_width: int = Field(default=1920, ge=32, le=8192)
    tile_height: int = Field(default=1344, ge=32, le=8192)
    overlap: float = Field(default=0.4, ge=0, le=0.9)
    license: str = Field(default="Private research use", min_length=1, max_length=1000)

    @model_validator(mode="after")
    def thesis_geometry(self) -> Self:
        if self.profile == "thesis_tiling" and (
            self.tile_width,
            self.tile_height,
            self.overlap,
        ) != (1920, 1344, 0.4):
            raise ValueError("Thesis tiling uses 1920 x 1344 source windows at 40% overlap")
        return self
