<div align="center">

<img src="./docs/media/skydive_hero.png" alt="Windows-MCP Skydive Edition" width="100%" />

# 🪟 Windows-MCP · Skydive Edition

**20 Rounds of Low-Latency Desktop Automation Engineering for AI Agents on Windows**

English | [简体中文](./README_SKYDIVE_ZH.md) | [Architecture & 20-Round Benchmarks](./docs/SKYDIVE_ARCHITECTURE_AND_BENCHMARKS.md) | [Original Upstream README](./README_UPSTREAM.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE.md)
[![Python 3.14+](https://img.shields.io/badge/Python-3.14%2B-blue.svg)](https://www.python.org/)
[![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%20%7C%2011-0078D6.svg)](#)
[![Upstream: CursorTouch/Windows-MCP](https://img.shields.io/badge/Based%20on-CursorTouch%2FWindows--MCP-38bdf8.svg)](https://github.com/CursorTouch/Windows-MCP)
[![Tests: 30/30 Passing](https://img.shields.io/badge/Skydive%20Tests-30%2F30%20Passing-22c55e.svg)](./tests/test_skydive_quick.py)

</div>

---

> ### 🙏 Upstream Attribution & Credits / 原作者声明
>
> This repository is an independently engineered, performance-focused fork (**Skydive Edition**) built on top of **[CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP)**, originally created and maintained by **Jeomon George** and the **CursorTouch** team.
>
> - **Original Project**: [https://github.com/CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP)
> - **Original Author**: **Jeomon George** ([CursorTouch](https://github.com/CursorTouch))
> - **License**: [MIT License](./LICENSE.md) — original copyright notice (`Copyright (c) 2025 JEOMON GEORGE`) and complete upstream git history are preserved intact.
>
> 本仓库基于原作者 **Jeomon George** 与 **CursorTouch** 团队开源的 **[CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP)**（MIT 协议）进行二次性能与交互深度优化，完整保留原始 MIT 许可证及上游提交历史。

---

## 📊 Live Measured Performance (Stock vs Skydive R20)

<p align="center">
  <img src="./docs/media/skydive_benchmarks.png" alt="Stock vs Skydive R20 Benchmarks" width="100%" />
</p>

| Metric (`1920×1080 → 1440×900`, live measured) | Stock Windows-MCP | Skydive Edition (R20) | Improvement |
| :--- | ---: | ---: | ---: |
| **Screen Capture + Resize + Encode** | `103.1 ms` / `700.5 KB` (Pillow PNG) | **`33.4 ms` / `173.7 KB`** (DXGI JPEG85) | **3.09× faster · 4.03× smaller** |
| **Unchanged Frame-Delta (`C memcmp`)** | N/A (R3 NumPy: `31.4 ms`) | **`0.032 ms`** (32 µs) | **981× faster** |
| **Dirty-ROI Incremental Crop** | Full-screen resend | **`0.85 ms`** | **Sub-millisecond** |
| **Visible Window Discovery** | Full `Snapshot` (`3–11 s`) | **`1.5 ms`** (Win32 + `DWMWA_CLOAKED`) | **>2,000× faster** |
| **Interactive Element Discovery (`list`)** | Full `Snapshot` (`3–11 s`) | **`334.7 ms` cold · `1.4 ms` cached** | **239× cache speedup** |
| **Offline WinRT OCR (`ClickText`)** | Blind coordinate guess | **`96.0 ms` cold · `5.0 ms` cached** | Works on Canvas / Games / Web |
| **Per-Action Default Sleep** | `500 ms` (4 hardcoded copies) | **`40 ms`** (single source of truth) | **12.5× faster** |
| **AI Control Auto-Release** | Never (banner stays stuck) | **`3.0 s`** idle handover | Zero lingering banner |
| **Property & Bug-Regression Suite** | 0 Skydive tests | **30 / 30 passing (`~1.7 s`)** | All fixed bugs permanently locked |

---

## 🛠️ Four Skydive Fast-Path MCP Tools (25 Tools Total)

<p align="center">
  <img src="./docs/media/skydive_tools.png" alt="Skydive 4-Tool Matrix" width="100%" />
</p>

1. **`FastInvoke`** — Pure Win32 `EnumWindows` + thread-local `CUIAutomation8` (`TransactionTimeout=2000ms`):
   - `action="windows"` (`1.5ms`): Lists real visible windows with `DWMWA_CLOAKED` ghost & overlay filtering.
   - `action="list"` (`control_type="interactive"`): Single `FindAllBuildCache` returning cached element `type` (`button`, `link`, `edit`, `tab`, ...) + `1.5s` write-through invalidation cache (`1.4ms` hit).
   - `action="invoke" | "toggle" | "focus"`: Operates on background Electron/Win32 windows without stealing focus or moving the mouse. Supports `window="active"` and process-stem matching (`msedge`, `code`, etc.).
2. **`ClickText`** — Universal visual text clicker for non-UIA surfaces (Canvas, games, browsers, Wallpaper Engine, PDFs):
   - DXGI GPU capture + offline Windows WinRT OCR (`zh-Hans-CN` + `en-US`) + pixel-exact C `memcmp` cache.
   - Supports `near=[x, y]` Euclidean disambiguation, `occurrence=N`, minimized `SW_RESTORE`, occluded auto-foregrounding, and bidirectional `scroll_search` with `scroll_exhausted` early stop.
3. **`SmartAct`** — 3-tier closed-loop semantic actuator in a single call:
   - Tier 1 UIA exact/fuzzy (`interactive` OR-condition) → Tier 2 OCR visual/IME-safe CJK paste fallback → Tier 3 optional `verify_change=True` + 1× self-healing layout-shift retry.
4. **`BatchActions`** — Single-round-trip chained workflow engine:
   - Chains `click`, `move`, `type`, `shortcut`, `scroll`, `switch_window`, `wait_ms`, `wait_change`, `wait_stable`, `wait_text` (`memcmp`-gated OCR), `wait_element` (background-safe UIA wait), `click_text`, `smart_act`, `fast_invoke`, with optional `return_screenshot=True` (incremental ROI crop).

---

## ⚡ Quick Start & MCP Configuration

### 1. Install Dependencies (Python 3.14+ on Windows 10/11)

```powershell
git clone https://github.com/26754369ww-lgtm/Windows-MCP-Skydive.git
cd Windows-MCP-Skydive
uv sync
```

*(Optional for offline WinRT OCR in `ClickText`)*:
```powershell
uv pip install winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Globalization
```

### 2. Add to Your MCP Client (`mcp_config.json`)

```json
{
  "mcpServers": {
    "windows_mcp": {
      "command": "<path-to-repo>\\.venv\\Scripts\\windows-mcp.exe",
      "args": ["serve", "--transport", "stdio", "--control-idle-timeout", "1.5", "--language", "zh-CN"],
      "env": {
        "WINDOWS_MCP_SCREENSHOT_BACKEND": "auto",
        "WINDOWS_MCP_DXCAM_IDLE_SECONDS": "180",
        "WINDOWS_MCP_IMAGE_FORMAT": "jpeg",
        "WINDOWS_MCP_IMAGE_QUALITY": "85",
        "WINDOWS_MCP_SKIP_DESKTOP_ICONS": "1",
        "WINDOWS_MCP_DISABLE_FLASH": "1",
        "WINDOWS_MCP_AI_AUTO_RELEASE_SECONDS": "3.0"
      }
    }
  }
}
```

### 3. Reproduce Benchmarks & Regression Tests

```powershell
.venv\Scripts\python.exe scripts/benchmark_skydive.py
.venv\Scripts\python.exe -m unittest tests/test_skydive_quick.py -v
```

---

## 📚 Documentation

- [中文详细说明 (README_SKYDIVE_ZH.md)](./README_SKYDIVE_ZH.md)
- [Architecture, 20-Round Changelog & Formal Invariant Proofs](./docs/SKYDIVE_ARCHITECTURE_AND_BENCHMARKS.md)
- [Original Upstream Windows-MCP README](./README_UPSTREAM.md)
- [MIT License](./LICENSE.md)
