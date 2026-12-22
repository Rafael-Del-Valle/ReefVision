"""Full-frame YOLO instance masks for Edge's named ONNX outputs."""

import tempfile
from pathlib import Path
from typing import Any

from reefvision.domain.errors import ValidationError
from reefvision.storage.ecosystem import require


def mask_outputs(detections: Any, prototypes: Any, classes: int, size: int) -> tuple[Any, ...]:
    """Convert xywh, per-class probabilities and mask coefficients at prototype resolution."""
    import torch

    anchors = detections.transpose(1, 2)
    center = anchors[:, :, :2]
    radius = anchors[:, :, 2:4] * 0.5
    low, high = center - radius, center + radius
    boxes = torch.cat((low, high), dim=2)
    scores, ids = torch.max(anchors[:, :, 4 : 4 + classes], dim=2)
    coefficients = anchors[:, :, 4 + classes :]
    side = size // 4
    logits = (coefficients @ prototypes.flatten(2)).reshape(1, -1, side, side)
    axis = torch.arange(side, dtype=logits.dtype, device=logits.device) * 4.0
    x = axis.view(1, 1, 1, side)
    y = axis.view(1, 1, side, 1)
    inside = (
        (x >= low[:, :, 0, None, None])
        & (x < high[:, :, 0, None, None])
        & (y >= low[:, :, 1, None, None])
        & (y < high[:, :, 1, None, None])
    )
    masks = torch.where(inside & (logits > 0), torch.sigmoid(logits), 0.0)
    return boxes, scores, ids, masks


def export_segmenter(
    checkpoint: Path, target: Path, size: int, labels: list[str]
) -> tuple[dict[int, str], str]:
    """Bound the dense mask allocation before loading any weights."""
    require(
        32 <= size <= 320 and size % 32 == 0,
        "Instance masks use a full-frame input side of 32-320 pixels in steps of 32.",
    )
    try:
        import onnx
        import torch
        from ultralytics.models.yolo.model import YOLO
        from ultralytics.nn.modules.head import Segment
    except ImportError as exc:
        raise ValidationError(
            "Edge mask export requires local Ultralytics, PyTorch and ONNX support."
        ) from exc
    model: Any = YOLO(str(checkpoint), task="segment")
    names = dict(sorted(model.names.items()))
    require(
        model.task == "segment" and names == dict(enumerate(labels)),
        "Registered class order differs from this segmenter.",
    )
    net = model.model.cpu().float().eval()
    head = net.model[-1]
    require(
        type(head) is Segment and not getattr(head, "end2end", False),
        "Edge supports a standard Ultralytics Segment head.",
    )
    head.export = True
    head.format = "onnx"
    head.dynamic = False
    sample = torch.zeros((1, 3, size, size))
    with torch.inference_mode(), tempfile.TemporaryDirectory(dir=target.parent) as temp:
        raw = net(sample)
        require(
            isinstance(raw, tuple)
            and len(raw) == 2
            and all(isinstance(t, torch.Tensor) for t in raw)
            and raw[0].ndim == 3
            and raw[1].ndim == 4
            and raw[1].shape[2:] == (size // 4, size // 4)
            and raw[0].shape[1] == 4 + len(labels) + raw[1].shape[1]
            and raw[0].shape[2] <= 2400,
            "Unsupported prototype, class or anchor dimensions for Edge.",
        )

        class Deployment(torch.nn.Module):
            def __init__(self) -> None:
                super().__init__()
                self.network = net

            def forward(self, images: Any) -> tuple[Any, ...]:
                pred, proto = self.network(images)
                return mask_outputs(pred, proto, len(labels), size)

        graph = Path(temp) / "model.onnx"
        torch.onnx.export(
            Deployment().eval(),
            (sample,),
            str(graph),
            opset_version=17,
            input_names=["images"],
            output_names=["boxes", "scores", "classes", "masks"],
            external_data=False,
            dynamo=False,
        )
        onnx.checker.check_model(str(graph))
        graph.replace(target)
    return names, str(getattr(net, "yaml", {}).get("yaml_file") or type(net).__name__)
