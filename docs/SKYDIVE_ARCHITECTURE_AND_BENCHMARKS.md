# Windows-MCP Skydive Edition · Architecture, 20-Round Changelog & Formal Invariant Audit

## 1. System Architecture

```mermaid
flowchart TD
    subgraph Perception["Perception Layer (Sub-ms to 33ms)"]
        DX["DXGI dxcam Backend<br/>Single-monitor auto · 180s warm lease"]
        DF["DeltaFrame Engine<br/>12x Pillow NEAREST + C memcmp (0.032ms)"]
        OCR["Offline WinRT OCR<br/>zh-Hans-CN + en-US + memcmp Cache"]
        UIA["Thread-Local CUIAutomation8<br/>TransactionTimeout=2000ms · FindAllBuildCache"]
    end

    subgraph Actuation["Actuation & Orchestration Layer"]
        FI["FastInvoke<br/>windows / list(+type) / invoke / toggle"]
        CT["ClickText<br/>near / occurrence / scroll_search + early stop"]
        SA["SmartAct<br/>UIA -> OCR -> verify_change + 1x Self-Heal"]
        BA["BatchActions<br/>Single-RTT + wait_element / wait_text / ROI"]
    end

    subgraph Control["Human-Centric Control Plane"]
        CC["ControlCoordinator<br/>1.5s user-idle · 3.0s AI auto-release"]
        OV["60 FPS Chinese Control Overlay<br/>Ease-out cursor glide + 12-frame double-ring ripple"]
        IME["IME-Safe Clipboard Fast-Path<br/>Zero-garble CJK text entry"]
    end

    DX --> DF
    DX --> OCR
    UIA --> FI
    OCR --> CT
    FI --> SA
    CT --> SA
    SA --> BA
    FI --> BA
    BA --> CC
    CC --> OV
    BA --> IME
```

---

## 2. 20-Round Engineering Evolution Summary

| Rounds | Theme | Key Changes | Measured Impact |
| :--- | :--- | :--- | :--- |
| **R1–R2** | Low-Latency Core | Enabled DXGI `dxcam` for `capture(None)`, cut `OPERATION_WAIT_TIME` `500ms → 40ms` (unified in `enums.py`), cut `desktop.service` blind sleeps `0.5s → 0.05s`, switched resize `LANCZOS → BILINEAR`, added `JPEG 85` encoding. | Capture+encode `3.09×` faster, payload `4.03×` smaller, action wait `12.5×` faster. |
| **R3–R4** | Skydive UX & Delta | Added Chinese localization (`zh-CN`), 60 FPS overlay refresh, 12-frame double-ring click ripple, ease-out cubic cursor glide, `delta_frame.py` ROI cropping, `WorkerW` desktop icon skip under Win11 + Wallpaper Engine. | Eliminated icon crawl lag; clean Chinese banner & responsive visual feedback. |
| **R5–R9** | Universal 4-Tool Stack | Introduced `FastInvoke`, `ClickText` (offline WinRT OCR), `SmartAct` (closed-loop UIA→OCR→verify), and `BatchActions` (single-RTT chaining). | Background zero-focus-steal UIA + universal OCR support across Canvas/games/browsers. |
| **R10 (4 Pillars)** | 100× Speed & -50% Code | Replaced `6.9 MB` NumPy frame copy with 12× Pillow C `NEAREST` + C `memcmp` fast-path; consolidated `quick.py` + `delta_frame.py` by `-49.5%`; built property & bug-regression test suite; documented formal invariants & counterexamples. | Unchanged frame diff: `31.4ms → 0.032ms` (**981×**). |
| **R11–R13** | Reliability & CJK | Added `IsIconic` minimized detection + `SW_RESTORE`, `SmartAct` 1× layout-shift self-heal retry, interactive 8-type OR-condition (`2.1×` faster UIA miss), auto-foregrounding occluded windows, IME-safe CJK paste fast-path, `FastInvoke(list)` `1.5s` TTL cache. | UIA list hot cache: `334.7ms → 1.4ms` (**239×**). |
| **R14–R16** | Discovery & Disambiguation | Added `FastInvoke(action="windows")` (`1.5ms`), write-through cache invalidation on mutating ops, `DWMWA_CLOAKED` + `Program Manager` ghost filtering, `window="active"`, and `near=[x, y]` Euclidean disambiguation. | Zero ghost windows; mathematically exact nearest-neighbor targeting. |
| **R17–R19** | Scroll & Visual Waits | Added bidirectional `scroll_search` with `memcmp` `scroll_exhausted` early stop, second 4-pillar code consolidation, and `BatchActions` `op: "wait_text"` (C `memcmp`-gated OCR polling for appear/disappear). | Eliminates redundant OCR on static frames and wasted scroll loops. |
| **R20** | Auto-Release & Background Waits | Added `ControlCoordinator.ai_idle_release_seconds = 3.0s` automatic AI control release, cached `type` labels in `FastInvoke(list, interactive)`, and `BatchActions` `op: "wait_element"` (background-safe UIA element wait). | Zero lingering AI-control banner; multi-page background flows in 1 RTT; **30/30 portable tests OK (`~1.7s`)**. |

---

## 3. Formal Invariants & Proven Counterexamples

| Implicit Assumption | Verdict | Proof or Concrete Counterexample |
| :--- | :--- | :--- |
| **Dirty ROI bounding box encloses all detected changes and stays within screen bounds** | **Proven** (+ 40-trial randomized property test) | `x1 = max(0, xs.min()*stride - pad)`, `x2 = min(w, (xs.max()+1)*stride + pad)` guarantees containment for every sampled delta pixel and clamps to `[0, w] × [0, h]`. |
| **12× stride delta catches every possible 1-pixel change** | **Counterexample (tested)** | A 1px edit at `(13, 13)` falls between stride-12 sample points and reports `unchanged`. Intentional trade-off: ideal for UI buttons/modals/pages, not 1px blinking carets. |
| **`dxcam` handles `capture(None)` on every monitor setup** | **Counterexample (tested)** | On multi-monitor rigs (`len(outputs) >= 2`), `_resolve_region(None)` returns `None` and safely falls back to Pillow unless scoped via `display=[0]` or `window="..."`. |
| **`FastInvoke` `InvokePattern` works on every window** | **Counterexample** | Canvas / WebGL / DirectX / Wallpaper Engine render custom pixels without UIA trees; handled cleanly by `SmartAct` falling back to Tier 2 `ClickText` (WinRT OCR). |
| **`BatchActions` provides transactional rollback on error** | **Counterexample (tested)** | OS GUI inputs have irreversible external side effects. Guaranteed invariant is **fail-fast short-circuiting** (steps `k+1..n` never run after step `k` fails). |
| **`scroll_search` `scroll_exhausted` always fires immediately at page bottom** | **Counterexample** | If an animated video/GIF loops in the viewport at the bottom of a page, consecutive thumbnails differ; bounded by hard cap `max_scrolls <= 6`. |
| **IME-safe `_paste_text` preserves arbitrary non-text clipboard formats** | **Counterexample** | Restores Unicode text (`CF_UNICODETEXT`), not binary image/file objects (`CF_DIB` / `CF_HDROP`). |
| **`SmartAct(verify_change=True)` confirms all successful side-effect actions** | **Counterexample** | Pixel-invariant actions (`Ctrl+C`, mute toggle, occluded background click) produce 0 foreground delta (`verified_changed=False`) even when succeeded. |

---

## 4. Reproducible Verification Suite (`tests/test_skydive_quick.py`)

All **30** portable unit, property, and regression tests run in **`~1.7s`**:
- Single-source-of-truth `OPERATION_WAIT_TIME` (regression against `enums.py` wildcard overwrite)
- `dxcam(None)` single-display hit & multi/zero-display fallback
- `comtypes` NULL COM pointer (`is not None` is `True`, `bool()` is `False`) safe guard
- 40-trial randomized ROI containment property test + sub-stride counterexample test
- 25-trial randomized CJK spacing invariance OCR matcher test
- 30-trial randomized Euclidean nearest-neighbor (`near=[x, y]`) property test
- `BatchActions` fail-fast short-circuit, `wait_text` memcmp gate (appear & disappear), `wait_element` (appear & disappear)
- `ControlCoordinator` 3s AI-idle auto-release state transition test
- Minimized window `window_minimized` reporting, occluded auto-foregrounding, `DWMWA_CLOAKED` & `Program Manager` ghost filtering, `scroll_search` & `scroll_exhausted` early stop, and write-through cache invalidation.
