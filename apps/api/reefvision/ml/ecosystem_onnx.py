"""Convert an approved local Ultralytics detector to Edge's fixed-input ONNX graph."""

import tempfile
from pathlib import Path
from typing import Any

from reefvision.domain.errors import ValidationError
from reefvision.storage.ecosystem import require


def export_detector(
    checkpoint: Path, target: Path, size: int, labels: list[str]
) -> tuple[dict[int, str], str]:
    try:
        import onnx
        import torch
        from ultralytics.models.yolo.model import YOLO
        from ultralytics.nn.modules.head import Detect
    except ImportError as exc:
        raise ValidationError(
            "Edge export requires the local PyTorch, Ultralytics and ONNX providers"
        ) from exc
    model: Any = YOLO(str(checkpoint), task="detect")
    names = dict(sorted(model.names.items()))
    require(
        model.task == "detect"
        and list(names) == list(range(len(labels)))
        and list(names.values()) == labels,
        "Registered labels disagree with this detector",
    )
    net = model.model.cpu().float().eval()
    head = net.model[-1]
    require(
        type(head) is Detect and not getattr(head, "end2end", False),
        "Edge requires a standard Ultralytics Detect head",
    )
    head.export = True
    head.format = "onnx"
    head.dynamic = False
    sample = torch.zeros((1, 3, size, size))
    with torch.inference_mode(), tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        graph = Path(tmp) / "model.onnx"
        output = net(sample)
        require(
            isinstance(output, torch.Tensor)
            and output.ndim == 3
            and tuple(output.shape[:2]) == (1, len(names) + 4),
            "Detector does not emit batch x (4+classes) x candidates",
        )
        torch.onnx.export(
            net,
            (sample,),
            str(graph),
            opset_version=17,
            input_names=["images"],
            output_names=["detections"],
            dynamo=False,
            external_data=False,
        )
        onnx.checker.check_model(str(graph))
        graph.replace(target)
    return names, str(getattr(net, "yaml", {}).get("yaml_file") or type(net).__name__)
