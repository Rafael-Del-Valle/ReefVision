"""Bounded fallback for read-only CPU prediction and deployment export."""

import logging
import threading
from collections.abc import Callable
from typing import TypeVar

_T = TypeVar("_T")
_cpu_inference = threading.Lock()


def with_cpu_inference_fallback(operation: Callable[[], _T], label: str) -> _T:
    """Retry only an exact primitive refusal, before the caller persists results."""
    # The backend flag is process-wide. Coordinate predictions and both export routes.
    with _cpu_inference:
        try:
            return operation()
        except RuntimeError as exc:
            if str(exc) != "could not create a primitive":
                raise
            import torch

            backend = torch.backends.mkldnn
            previous = backend.enabled
            if not previous:
                raise
        logging.getLogger(__name__).warning(
            "CPU %s convolution unavailable, retrying once without oneDNN", label
        )
        try:
            backend.enabled = False  # type: ignore[assignment]  # Writable PyTorch descriptor
            return operation()
        finally:
            backend.enabled = previous
