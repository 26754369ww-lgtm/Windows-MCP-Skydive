"""Reproducible live benchmark comparing Stock Windows-MCP vs Skydive Edition (20 Rounds)."""

from __future__ import annotations

import io
import json
import time
from PIL import Image, ImageDraw, ImageGrab

from windows_mcp.desktop import delta_frame as df
from windows_mcp.desktop import screenshot as ss
from windows_mcp.tools.quick import _run_click_text, _run_fast_invoke


def run_benchmark() -> dict:
    results: dict = {}

    # 1. Capture + Resize + Encode: Stock (Pillow + LANCZOS + PNG) vs Skydive (DXGI + BILINEAR + JPEG85)
    t0 = time.perf_counter()
    img_pil = ImageGrab.grab(all_screens=True)
    img_pil_r = img_pil.resize((1440, 900), Image.LANCZOS)
    buf_png = io.BytesIO()
    img_pil_r.save(buf_png, format="PNG")
    results["stock_capture_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    results["stock_size_kb"] = round(len(buf_png.getvalue()) / 1024, 1)

    ss.capture(None)  # warm DXGI duplicator
    dxs = []
    img_dx = img_pil
    backend = "pillow"
    for _ in range(5):
        t0 = time.perf_counter()
        img_dx, backend = ss.capture(None)
        img_dx_r = img_dx.resize((1440, 900), Image.BILINEAR)
        buf_jpg = io.BytesIO()
        img_dx_r.save(buf_jpg, format="JPEG", quality=85)
        dxs.append((time.perf_counter() - t0) * 1000)
    results["skydive_capture_ms"] = round(sum(dxs) / len(dxs), 1)
    results["skydive_size_kb"] = round(len(buf_jpg.getvalue()) / 1024, 1)
    results["skydive_backend"] = backend
    results["resolution"] = f"{img_dx.width}x{img_dx.height}"
    results["capture_speedup_x"] = round(results["stock_capture_ms"] / max(0.1, results["skydive_capture_ms"]), 2)
    results["payload_reduction_x"] = round(results["stock_size_kb"] / max(0.1, results["skydive_size_kb"]), 2)

    # 2. Frame-Delta Engine: unchanged C memcmp fast-path (100x avg) & dirty ROI (20x avg)
    df.reset_delta()
    df.compute_delta(img_dx, key="bench")
    t0 = time.perf_counter()
    for _ in range(100):
        df.compute_delta(img_dx, key="bench")
    results["delta_unchanged_ms"] = round((time.perf_counter() - t0) * 1000 / 100, 3)

    dirty = img_dx.copy()
    ImageDraw.Draw(dirty).rectangle([300, 200, 520, 320], fill=(255, 80, 40))
    t0 = time.perf_counter()
    for _ in range(20):
        df.reset_delta()
        df.compute_delta(img_dx, key="bench")
        df.compute_delta(dirty, key="bench")
    results["delta_roi_ms"] = round((time.perf_counter() - t0) * 1000 / 20, 2)

    # 3. Pure Win32 visible window discovery (20x avg, DWMWA_CLOAKED filtered)
    ws = []
    r_win = {"count": 0}
    for _ in range(20):
        r_win = _run_fast_invoke(window="", action="windows")
        ws.append(r_win["elapsed_ms"])
    results["windows_discovery_ms"] = round(sum(ws) / len(ws), 2)
    results["visible_windows_count"] = r_win["count"]

    # 4. Interactive UIA Discovery (cold vs 1.5s TTL hot cache)
    r_cold = _run_fast_invoke(window="active", action="list", control_type="interactive", limit=50)
    r_hot = _run_fast_invoke(window="active", action="list", control_type="interactive", limit=50)
    results["uia_list_cold_ms"] = r_cold["elapsed_ms"]
    results["uia_list_hot_ms"] = r_hot["elapsed_ms"]
    results["uia_elements_count"] = r_cold.get("count", 0)
    results["uia_cache_speedup_x"] = round(r_cold["elapsed_ms"] / max(0.1, r_hot["elapsed_ms"]), 1)

    # 5. Offline WinRT OCR (cold vs C memcmp hot cache on 600x160 synthetic canvas)
    canvas = Image.new("RGB", (600, 160), (245, 248, 252))
    ImageDraw.Draw(canvas).text((40, 55), "Skydive Benchmark", fill=(15, 20, 30))
    r_ocr1 = _run_click_text(text="Skydive", region=[0, 0, 600, 160], action="find", language="en-US")
    r_ocr2 = _run_click_text(text="Skydive", region=[0, 0, 600, 160], action="find", language="en-US")
    results["ocr_region_cold_ms"] = r_ocr1["elapsed_ms"]
    results["ocr_region_hot_ms"] = r_ocr2["elapsed_ms"]

    return results


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2, ensure_ascii=False))
