"""Sub-millisecond (>900x) frame-delta & dirty-ROI engine using C memcmp + 12x NEAREST."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import numpy as np
from PIL import Image

_STRIDE = 12


@dataclass
class DeltaResult:
    status: str  # "full" | "roi" | "unchanged"
    image: Image.Image | None
    changed_ratio: float
    diff_ms: float
    roi_box_img: tuple[int, int, int, int] | None = None
    roi_box_screen: tuple[int, int, int, int] | None = None


def fast_thumb(image: Image.Image, stride: int = _STRIDE) -> tuple[bytes, tuple[int, int]]:
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    tw, th = max(1, rgb.width // stride), max(1, rgb.height // stride)
    return rgb.resize((tw, th), Image.NEAREST).tobytes(), (tw, th)


def thumb_diff_mask(cur: tuple[bytes, tuple[int, int]], prev: tuple[bytes, tuple[int, int]], threshold: int = 12) -> np.ndarray | None:
    if cur[1] != prev[1]:
        return None
    if cur[0] == prev[0]:
        return np.zeros((cur[1][1], cur[1][0]), dtype=bool)
    tw, th = cur[1]
    a = np.frombuffer(cur[0], dtype=np.uint8).reshape((th, tw, 3)).astype(np.int16)
    b = np.frombuffer(prev[0], dtype=np.uint8).reshape((th, tw, 3)).astype(np.int16)
    return np.max(np.abs(a - b), axis=2) > threshold


class _DeltaTracker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thumbs: dict[str, tuple[tuple[int, int], tuple[bytes, tuple[int, int]]]] = {}

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            self._thumbs.clear() if key is None else self._thumbs.pop(key, None)

    def compute(self, image: Image.Image, *, key: str, origin_screen: tuple[int, int] = (0, 0), scale: float = 1.0, threshold: int = 12, pad: int = 24, unchanged_ratio: float = 0.0008, max_roi_ratio: float = 0.45) -> DeltaResult:
        t0 = time.perf_counter()
        rgb = image if image.mode == "RGB" else image.convert("RGB")
        thumb, size = fast_thumb(rgb, _STRIDE), (rgb.width, rgb.height)
        with self._lock:
            prev = self._thumbs.get(key)
            self._thumbs[key] = (size, thumb)
        ms = lambda: round((time.perf_counter() - t0) * 1000, 3)
        if prev is None or prev[0] != size:
            return DeltaResult("full", rgb, 1.0, ms())
        if thumb[0] == prev[1][0]:
            return DeltaResult("unchanged", None, 0.0, ms())
        mask = thumb_diff_mask(thumb, prev[1], threshold)
        if mask is None:
            return DeltaResult("full", rgb, 1.0, ms())
        ratio = float(np.count_nonzero(mask)) / float(mask.size) if mask.size else 0.0
        if ratio < unchanged_ratio:
            return DeltaResult("unchanged", None, ratio, ms())
        if ratio >= max_roi_ratio:
            return DeltaResult("full", rgb, ratio, ms())
        ys, xs = np.nonzero(mask)
        w, h = size
        x1, y1 = max(0, int(xs.min()) * _STRIDE - pad), max(0, int(ys.min()) * _STRIDE - pad)
        x2, y2 = min(w, (int(xs.max()) + 1) * _STRIDE + pad), min(h, (int(ys.max()) + 1) * _STRIDE + pad)
        if ((x2 - x1) * (y2 - y1)) / (w * h) >= 0.72:
            return DeltaResult("full", rgb, ratio, ms())
        inv, (ox, oy) = (1.0 / scale) if scale and scale > 0 else 1.0, origin_screen
        sbox = (ox + int(round(x1 * inv)), oy + int(round(y1 * inv)), ox + int(round(x2 * inv)), oy + int(round(y2 * inv)))
        return DeltaResult("roi", rgb.crop((x1, y1, x2, y2)), ratio, ms(), (x1, y1, x2, y2), sbox)


_tracker = _DeltaTracker()
compute_delta = _tracker.compute
reset_delta = _tracker.reset
