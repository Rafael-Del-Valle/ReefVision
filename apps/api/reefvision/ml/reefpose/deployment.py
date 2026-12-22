"""Full-frame, single-animal deployment using the original ReefPose-S heads."""

from pathlib import Path

import torch
from torch import nn

from reefvision.domain.errors import ValidationError
from reefvision.ml.reefpose.checkpoints import load_checkpoint
from reefvision.ml.reefpose.errors import ReefPoseError
from reefvision.ml.reefpose.model import ReefPoseS
from reefvision.storage.ecosystem import JsonObject, require


class _Heads(nn.Module):
    """Name and order the original tensors without adding a second decoder."""

    def __init__(self, network: ReefPoseS):
        super().__init__()
        self.network = network

    def forward(self, images: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        outputs = self.network(images)
        return outputs.heatmaps, outputs.visibility_logits


def export_heads(
    checkpoint: Path, graph: Path, anatomy: JsonObject, labels: list[str]
) -> JsonObject:
    try:
        import onnx
    except ImportError as exc:
        raise ValidationError("ReefPose deployment requires the local ONNX runtime tools") from exc
    try:
        state = load_checkpoint(checkpoint, device="cpu", deployment=True)
    except ReefPoseError as exc:
        raise ValidationError(str(exc)) from exc
    require(
        anatomy == state.schema.to_dict(),
        "Checkpoint anatomy mismatch. Check the original landmark IDs, order and skeleton.",
    )
    label = str(state.training_config.get("class_label") or "animal").strip()
    require(labels == [label], "ReefPose class mapping differs from the registered checkpoint")
    config = state.model.config
    sample = torch.zeros((1, 3, config.input_height, config.input_width), dtype=torch.float32)
    try:
        with torch.inference_mode():
            torch.onnx.export(
                _Heads(state.model).eval(),
                (sample,),
                str(graph),
                input_names=["images"],
                output_names=["heatmaps", "visibility_logits"],
                opset_version=17,
                external_data=False,
                dynamo=False,
            )
        onnx.checker.check_model(str(graph), full_check=True)
    except Exception as exc:
        raise ValidationError(
            "The local ONNX exporter could not produce a valid ReefPose-S graph."
        ) from exc
    return {
        "task": "pose",
        "format": "reefpose_s_v1",
        "input_dtype": "float32",
        "input_width": config.input_width,
        "input_height": config.input_height,
        "classes": {"0": label},
        "preprocessing": {
            "color_order": "rgb",
            "scale": "0_1",
            "letterbox": "centered",
            "padding_value": 0,
            "resize": "bilinear_half_pixel",
        },
        "output": {
            "heatmaps": "heatmaps",
            "visibility": "visibility_logits",
            "stride": config.heatmap_stride,
            "decoder": "sigmoid_argmax",
            "visibility_threshold": 0.5,
        },
        "supported_profiles": ["full_frame"],
        "anatomy": state.schema.to_dict(),
    }
