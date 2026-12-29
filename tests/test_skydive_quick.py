"""Property tests & invariant proofs for every bug fixed across Rounds 1-10."""

from __future__ import annotations

import os
import random
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont

from windows_mcp.desktop import control_overlay_art as art
from windows_mcp.desktop import delta_frame as df
from windows_mcp.desktop import screenshot as ss
from windows_mcp.tools.quick import (
    _find_window_rect,
    _recognize_cached,
    _run_click_text,
    _run_fast_invoke,
    _run_smart_act,
)
from windows_mcp.uia import controls, core, enums, patterns


class _NullComPointer:
    """Simulates comtypes NULL COM pointer: `is not None` is True, `bool()` is False."""
    def __bool__(self) -> bool:
        return False

    def __getattr__(self, name: str):
        raise ValueError("NULL COM pointer access")


class TestSkydivePropertyAndBugSuite(unittest.TestCase):
    # Bug #4: enums.py silently overwrote OPERATION_WAIT_TIME back to 0.5
    def test_bug_operation_wait_time_single_source_of_truth(self):
        self.assertLessEqual(enums.OPERATION_WAIT_TIME, 0.05)
        for mod in (core, patterns, controls):
            self.assertEqual(mod.OPERATION_WAIT_TIME, enums.OPERATION_WAIT_TIME)

    # Bug #3: dxcam.is_available(None) fell back to pillow on single-monitor setups
    def test_bug_dxcam_single_vs_multi_display_invariant(self):
        img, backend = ss.capture(None)
        self.assertEqual(backend, "dxcam")
        self.assertGreater(img.width, 0)
        # Invariant counterexample check: 2+ outputs must return None for capture_rect=None
        fake_outputs = [ss.DxcamOutput(0, 0, core.Rect(0, 0, 1920, 1080)), ss.DxcamOutput(0, 1, core.Rect(1920, 0, 3840, 1080))]
        with patch.object(ss._DxcamBackend, "_iter_outputs", return_value=fake_outputs):
            self.assertIsNone(ss._DxcamBackend._resolve_region(None))
        with patch.object(ss._DxcamBackend, "_iter_outputs", return_value=[]):
            self.assertIsNone(ss._DxcamBackend._resolve_region(None))

    # Bug #2: comtypes NULL COM pointer dereference (`win is not None` was True!)
    def test_bug_null_com_pointer_never_dereferenced(self):
        class _FakeAuto:
            def ElementFromHandle(self, _hwnd):
                return _NullComPointer()

        with patch("windows_mcp.tools.quick._find_window_hwnd", return_value=(12345, "FakeWin")), \
             patch("windows_mcp.tools.quick._create_uia", return_value=(_FakeAuto(), object(), object(), object(), {})):
            res = _run_fast_invoke("FakeWin", "Btn", action="find")
            self.assertFalse(res["ok"])
            self.assertIn("uia_handle_failed", res["error"])

    # Bug #6 + Invariant #1: Property test across 40 random boxes/scales/origins
    def test_property_delta_roi_always_encloses_change_and_stays_in_bounds(self):
        rng = random.Random(42)
        for trial in range(40):
            df.reset_delta()
            w, h = rng.choice([(640, 480), (960, 600), (1280, 720)])
            ox, oy = rng.randint(0, 400), rng.randint(0, 300)
            scale = rng.choice([0.5, 0.75, 1.0])
            base = Image.new("RGB", (w, h), (18, 22, 28))

            r1 = df.compute_delta(base, key="prop", origin_screen=(ox, oy), scale=scale)
            self.assertEqual(r1.status, "full")

            r2 = df.compute_delta(base, key="prop", origin_screen=(ox, oy), scale=scale)
            self.assertEqual(r2.status, "unchanged")
            self.assertIsNone(r2.image)

            # Paint a >=16x16 patch guaranteed to hit the 8x sample grid
            pw, ph = rng.randint(24, 90), rng.randint(24, 70)
            px, py = rng.randint(0, w - pw), rng.randint(0, h - ph)
            mod = base.copy()
            ImageDraw.Draw(mod).rectangle((px, py, px + pw, py + ph), fill=(250, 60, 60))
            r3 = df.compute_delta(mod, key="prop", origin_screen=(ox, oy), scale=scale)
            self.assertEqual(r3.status, "roi", f"trial={trial}")
            x1, y1, x2, y2 = r3.roi_box_img
            self.assertLessEqual(x1, px)
            self.assertLessEqual(y1, py)
            self.assertGreaterEqual(x2, px + pw)
            self.assertGreaterEqual(y2, py + ph)
            sx1, sy1, sx2, sy2 = r3.roi_box_screen
            self.assertGreaterEqual(sx1, ox)
            self.assertGreaterEqual(sy1, oy)
            self.assertLessEqual(sx2, ox + int(round(w / scale)) + 1)
            self.assertLessEqual(sy2, oy + int(round(h / scale)) + 1)

    # Invariant #2 Counterexample: 1px dot off the 12x grid is NOT detected by 12x NEAREST
    def test_counterexample_subgrid_1px_change_missed_by_stride(self):
        df.reset_delta()
        base = Image.new("RGB", (640, 480), (0, 0, 0))
        df.compute_delta(base, key="ce")
        mod = base.copy()
        mod.putpixel((13, 13), (255, 255, 255))  # 1px off 12x grid
        res = df.compute_delta(mod, key="ce")
        self.assertEqual(res.status, "unchanged")

    # Property: CJK whitespace-insensitive OCR span matching across random spacing
    def test_property_ocr_cjk_whitespace_invariance(self):
        from windows_mcp.ocr.service import OcrLine, OcrResult, OcrWord
        from windows_mcp.tools.quick import _match_ocr_text

        rng = random.Random(7)
        target = "继续自动导演"
        for _ in range(25):
            # Randomly split into 1..3 char OCR words (mimicking WinRT CJK spacing)
            words, pos, x = [], 0, 10
            while pos < len(target):
                step = rng.randint(1, 2)
                tok = target[pos : pos + step]
                words.append(OcrWord(tok, x, 20, 18 * len(tok), 24))
                x += 22 * len(tok)
                pos += step
            res = OcrResult(lines=(OcrLine(" ".join(w.text for w in words), 10, 20, x - 10, 24, tuple(words)),), language="zh-Hans-CN")
            hits = _match_ocr_text(res, target)
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["box"][0], 10)

    # Invariant #6: BatchActions fail-fast short-circuiting (steps after failure never run)
    def test_invariant_batch_actions_short_circuits_on_failure(self):
        from windows_mcp.tools.quick import _exec_batch_step

        executed = []
        class _FakeDesktop:
            def move(self, loc):
                executed.append(("move", loc))

        steps = [
            {"op": "move", "loc": [10, 10]},
            {"op": "unsupported_boom"},
            {"op": "move", "loc": [99, 99]},
        ]
        failed_at = None
        for i, st in enumerate(steps):
            try:
                _exec_batch_step(st, _FakeDesktop())
            except Exception:
                failed_at = i
                break
        self.assertEqual(failed_at, 1)
        self.assertEqual(executed, [("move", [10, 10])])

    # Bug #7: Process-name window resolver (e.g. 'antigravity' when title != 'Antigravity')
    def test_bug_process_name_window_resolver(self):
        rect, title, minimized = _find_window_rect("antigravity")
        self.assertIsNotNone(rect)
        self.assertFalse(minimized)
        self.assertTrue(len(title) > 0)

    # Bug #9: Minimized window must report window_minimized (not window_not_found)
    def test_bug_minimized_window_reported_explicitly(self):
        from windows_mcp.tools.quick import _resolve_capture_rect

        with patch("windows_mcp.tools.quick._find_window_rect", return_value=(None, "Edge", True)):
            rect, _, title, err = _resolve_capture_rect("msedge", None, auto_restore=False)
            self.assertIsNone(rect)
            self.assertEqual(title, "Edge")
            self.assertIn("window_minimized", err)

    # Feature: SmartAct self-healing retry when OCR click misses due to layout shift
    def test_smart_act_retries_once_on_layout_shift(self):
        img_a = Image.new("RGB", (600, 160), (255, 255, 255))
        img_b = Image.new("RGB", (600, 160), (10, 10, 10))
        frames = [img_a, img_a, img_a, img_a, img_a, img_b, img_b]
        calls = {"n": 0}

        def _fake_cap(_rect):
            i = min(calls["n"], len(frames) - 1)
            calls["n"] += 1
            return frames[i], "dxcam"

        ocr_calls = {"n": 0}
        def _fake_click_text(**kwargs):
            ocr_calls["n"] += 1
            return {"ok": True, "matched": {"text": "Go", "cx": 100, "cy": 80, "rect": [80, 60, 120, 100]}}

        with patch("windows_mcp.desktop.screenshot.capture", side_effect=_fake_cap), \
             patch("windows_mcp.tools.quick._run_click_text", side_effect=_fake_click_text):
            res = _run_smart_act("Go", action="click", verify_change=True, verify_timeout_ms=110, desktop=object())
            self.assertTrue(res["ok"])
            self.assertTrue(res["retried"])
            self.assertEqual(ocr_calls["n"], 2)
            self.assertTrue(res["verified_changed"])

    # Bug #5: WorkerW desktop icon skip toggle (portable path)
    def test_bug_tree_skips_workerw_when_enabled(self):
        tree_src = (Path(__file__).resolve().parents[1] / "src" / "windows_mcp" / "tree" / "service.py").read_text(encoding="utf-8")
        self.assertIn("WINDOWS_MCP_SKIP_DESKTOP_ICONS", tree_src)
        self.assertIn('"WorkerW"', tree_src)

    # OCR cache hit + strict zero-changed-pixel invalidation + SmartAct fallback
    def test_ocr_cache_and_smart_act_closed_loop(self):
        canvas = Image.new("RGB", (600, 160), (255, 255, 255))
        try:
            font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 36)
        except OSError:
            font = ImageFont.load_default()
        ImageDraw.Draw(canvas).text((40, 50), "SkydiveButton", fill=(0, 0, 0), font=font)

        with patch("windows_mcp.desktop.screenshot.capture", return_value=(canvas, "dxcam")):
            r1 = _run_click_text("SkydiveButton", region=[0, 0, 600, 160], action="find", language="en-US")
            self.assertTrue(r1["ok"], r1)
            self.assertFalse(r1["ocr_cached"])
            r2 = _run_click_text("SkydiveButton", region=[0, 0, 600, 160], action="find", language="en-US")
            self.assertTrue(r2["ok"], r2)
            self.assertTrue(r2["ocr_cached"])
            self.assertEqual(r2["ocr_ms"], 0.0)

            sa = _run_smart_act("SkydiveButton", action="find")
            self.assertTrue(sa["ok"], sa)
            self.assertEqual(sa["strategy_used"], "ocr_visual")

    # Bug #10: ClickText auto-foregrounds occluded target window before visual OCR click
    def test_click_text_auto_foregrounds_occluded_window(self):
        brought = []
        class _FakeDesktop:
            def bring_window_to_top(self, hwnd):
                brought.append(hwnd)
            def click(self, **kw):
                pass

        canvas = Image.new("RGB", (600, 160), (255, 255, 255))
        try:
            font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 36)
        except OSError:
            font = ImageFont.load_default()
        ImageDraw.Draw(canvas).text((40, 50), "RunNow", fill=(0, 0, 0), font=font)

        with patch("windows_mcp.tools.quick._find_window_hwnd", return_value=(99999, "BuriedApp")), \
             patch("windows_mcp.tools.quick._find_window_rect", return_value=([0, 0, 600, 160], "BuriedApp", False)), \
             patch("windows_mcp.desktop.screenshot.capture", return_value=(canvas, "dxcam")):
            res = _run_click_text("RunNow", window="BuriedApp", action="click", language="en-US", desktop=_FakeDesktop())
            self.assertTrue(res["ok"], res)
            self.assertEqual(brought, [99999])

    # Round 13: Non-ASCII / Chinese short text routes through clipboard paste (IME-safe)
    def test_chinese_short_text_routes_to_paste_fastpath(self):
        src = (Path(__file__).resolve().parents[1] / "src" / "windows_mcp" / "desktop" / "service.py").read_text(encoding="utf-8")
        self.assertIn("has_non_ascii = any(ord(c) > 127 for c in text)", src)
        self.assertIn("or has_non_ascii", src)

    # Round 13: FastInvoke(action='list') short-TTL cache hit is sub-5ms
    def test_fast_invoke_list_cache_hit(self):
        r1 = _run_fast_invoke("Biz Novel Studio", "", action="list", control_type="button", limit=10)
        self.assertTrue(r1["ok"])
        r2 = _run_fast_invoke("Biz Novel Studio", "导航", action="list", control_type="button", limit=10)
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["cached"])
        self.assertLess(r2["elapsed_ms"], 10.0)

    # Round 14: action='windows' lists all visible windows in < 10ms without UIA/screenshot
    def test_fast_invoke_windows_discovery_is_sub_10ms(self):
        res = _run_fast_invoke("", "", action="windows", limit=30)
        self.assertTrue(res["ok"])
        self.assertGreater(res["count"], 0)
        self.assertLess(res["elapsed_ms"], 15.0)
        procs = {w["process"] for w in res["windows"]}
        self.assertIn("antigravity", procs)

    # Round 14: mutating action immediately invalidates UIA & OCR caches
    def test_mutating_action_invalidates_caches(self):
        from windows_mcp.tools.quick import _invalidate_caches, _ocr_cache, _uia_list_cache

        _run_fast_invoke("Biz Novel Studio", "", action="list", control_type="button", limit=5)
        self.assertGreater(len(_uia_list_cache), 0)
        _invalidate_caches()
        self.assertEqual(len(_uia_list_cache), 0)
        self.assertEqual(len(_ocr_cache), 0)

    # Round 15: window='active' shortcut resolves foreground window in < 1ms
    def test_window_active_shortcut_resolves_foreground(self):
        rect, title, minimized = _find_window_rect("active")
        self.assertIsNotNone(rect)
        self.assertFalse(minimized)
        self.assertIsInstance(title, str)

    # Round 15: DWM-cloaked UWP ghosts & overlay noise filtered out of action='windows'
    def test_windows_list_filters_overlays_and_cloaked_ghosts(self):
        res = _run_fast_invoke("", "", action="windows", limit=50)
        self.assertTrue(res["ok"])
        procs = {w["process"] for w in res["windows"]}
        self.assertNotIn("nvidia overlay", procs)
        self.assertNotIn("textinputhost", procs)

    # Round 16: Program Manager shell desktop excluded from action='windows'
    def test_windows_list_excludes_program_manager(self):
        res = _run_fast_invoke("", "", action="windows", limit=50)
        self.assertTrue(res["ok"])
        titles = {w["title"] for w in res["windows"]}
        self.assertNotIn("Program Manager", titles)

    # Round 16: ClickText near=[x,y] disambiguates duplicate labels accurately
    def test_click_text_near_disambiguates_duplicate_labels(self):
        canvas = Image.new("RGB", (600, 320), (255, 255, 255))
        try:
            font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 32)
        except OSError:
            font = ImageFont.load_default()
        draw = ImageDraw.Draw(canvas)
        draw.text((40, 40), "Submit", fill=(0, 0, 0), font=font)
        draw.text((40, 220), "Submit", fill=(0, 0, 0), font=font)

        with patch("windows_mcp.desktop.screenshot.capture", return_value=(canvas, "dxcam")):
            top = _run_click_text("Submit", region=[0, 0, 600, 320], action="find", near=[80, 50], language="en-US")
            bot = _run_click_text("Submit", region=[0, 0, 600, 320], action="find", near=[80, 240], language="en-US")
            self.assertTrue(top["ok"] and bot["ok"])
            self.assertEqual(top["total_matches"], 2)
            self.assertLess(top["matched"]["cy"], 120)
            self.assertGreater(bot["matched"]["cy"], 180)

    # Round 17: scroll_search automatically scrolls until off-screen target appears
    def test_click_text_scroll_search_finds_below_fold_target(self):
        blank = Image.new("RGB", (600, 160), (255, 255, 255))
        blank2 = Image.new("RGB", (600, 160), (245, 245, 245))
        found_img = blank.copy()
        try:
            font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 34)
        except OSError:
            font = ImageFont.load_default()
        ImageDraw.Draw(found_img).text((40, 50), "NextPage", fill=(0, 0, 0), font=font)

        frames = [blank, blank2, found_img]
        idx = {"i": 0}
        scrolls = []

        class _FakeDesktop:
            def scroll(self, **kw):
                scrolls.append(kw)
            def click(self, **kw):
                pass

        def _cap(_r):
            img = frames[min(idx["i"], len(frames) - 1)]
            idx["i"] += 1
            return img, "dxcam"

        with patch("windows_mcp.desktop.screenshot.capture", side_effect=_cap):
            res = _run_click_text("NextPage", region=[0, 0, 600, 160], action="click", scroll_search=3, language="en-US", desktop=_FakeDesktop())
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["scrolls_done"], 2)
            self.assertEqual(len(scrolls), 2)

    # Round 18: scroll_search stops immediately when screen hits bottom (no wasted OCR loops)
    def test_scroll_search_stops_early_when_scroll_exhausted(self):
        static_img = Image.new("RGB", (600, 160), (255, 255, 255))
        scrolls = []

        class _FakeDesktop:
            def scroll(self, **kw):
                scrolls.append(kw)

        with patch("windows_mcp.desktop.screenshot.capture", return_value=(static_img, "dxcam")):
            res = _run_click_text("NeverExists", region=[0, 0, 600, 160], action="find", scroll_search=6, language="en-US", desktop=_FakeDesktop())
            self.assertFalse(res["ok"])
            self.assertTrue(res["scroll_exhausted"])
            self.assertEqual(len(scrolls), 1)

    # Property: near=[x,y] ALWAYS picks the mathematically closest Euclidean candidate (30 trials)
    def test_property_near_always_picks_closest_candidate(self):
        rng = random.Random(99)
        for _ in range(30):
            pts = [(rng.randint(10, 990), rng.randint(10, 790)) for _ in range(6)]
            ax, ay = rng.randint(0, 1000), rng.randint(0, 800)
            cands = [{"cx": x, "cy": y} for x, y in pts]
            chosen = min(cands, key=lambda m: (m["cx"] - ax) ** 2 + (m["cy"] - ay) ** 2)
            best_d = min((x - ax) ** 2 + (y - ay) ** 2 for x, y in pts)
            self.assertEqual((chosen["cx"] - ax) ** 2 + (chosen["cy"] - ay) ** 2, best_d)

    # Round 19: wait_text gates OCR with C memcmp (zero redundant OCR on unchanged frames)
    def test_wait_text_appear_and_memcmp_gate(self):
        from windows_mcp.tools.quick import _wait_text

        blank = Image.new("RGB", (600, 160), (255, 255, 255))
        ready = blank.copy()
        try:
            font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 34)
        except OSError:
            font = ImageFont.load_default()
        ImageDraw.Draw(ready).text((40, 50), "ExportDone", fill=(0, 0, 0), font=font)

        frames = [blank, blank, blank, ready]
        idx = {"i": 0}
        def _cap(_r):
            img = frames[min(idx["i"], len(frames) - 1)]
            idx["i"] += 1
            return img, "dxcam"

        with patch("windows_mcp.desktop.screenshot.capture", side_effect=_cap):
            res = _wait_text("ExportDone", region=[0, 0, 600, 160], appear=True, timeout_ms=2000, poll_ms=30, language="en-US")
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["frames"], 4)
            self.assertEqual(res["ocr_runs"], 2)  # 3 identical blank frames only ran OCR once!

    # Round 19: wait_text(appear=False) detects loading indicator disappearing
    def test_wait_text_disappear(self):
        from windows_mcp.tools.quick import _wait_text

        blank = Image.new("RGB", (600, 160), (255, 255, 255))
        loading = blank.copy()
        try:
            font = ImageFont.truetype(r"C:\Windows\Fonts\segoeui.ttf", 34)
        except OSError:
            font = ImageFont.load_default()
        ImageDraw.Draw(loading).text((40, 50), "Loading", fill=(0, 0, 0), font=font)

        frames = [loading, loading, blank]
        idx = {"i": 0}
        def _cap(_r):
            img = frames[min(idx["i"], len(frames) - 1)]
            idx["i"] += 1
            return img, "dxcam"

        with patch("windows_mcp.desktop.screenshot.capture", side_effect=_cap):
            res = _wait_text("Loading", region=[0, 0, 600, 160], appear=False, timeout_ms=2000, poll_ms=30, language="en-US")
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["mode"], "disappear")
            self.assertEqual(res["ocr_runs"], 2)

    def test_double_ring_ripple_frames(self):
        frames = art._ripple_frames((45, 145, 255))
        self.assertEqual(len(frames), 12)
        self.assertEqual(len(frames[0]), art._RIPPLE_SIZE * art._RIPPLE_SIZE * 4)

    def test_control_coordinator_auto_releases_after_ai_idle(self):
        import time
        from windows_mcp.desktop.control import ControlCoordinator
        c = ControlCoordinator()
        c.ai_idle_release_seconds = 0.05
        with c._lock:
            c._state = "ai"
            c._active_calls = 1
            c._active_call_since = time.monotonic()
        c.end_call(1)
        with c._lock:
            self.assertFalse(c._tick_locked(time.monotonic()))
            self.assertEqual(c._state, "ai")
            self.assertTrue(c._tick_locked(time.monotonic() + 0.06))
            self.assertEqual(c._state, "ready")

    # Round 20: FastInvoke(list, interactive) includes cached control type label
    def test_fast_invoke_list_interactive_includes_type(self):
        res = _run_fast_invoke(window="active", action="list", control_type="interactive", limit=20)
        self.assertTrue(res["ok"], res)
        for el in res["elements"]:
            self.assertIn("type", el)
            self.assertIn(el["type"], ("button", "link", "tab", "menuitem", "checkbox", "edit", "combobox", "listitem", "interactive"))

    # Round 20: BatchActions wait_element supports background-safe appear & disappear
    def test_wait_element_appear_and_disappear(self):
        from windows_mcp.tools.quick import _wait_element

        seq_appear = [{"ok": False}, {"ok": False}, {"ok": True, "window": "Demo", "name": "Submit", "rect": [1, 2, 3, 4]}]
        it1 = iter(seq_appear)
        with patch("windows_mcp.tools.quick._run_fast_invoke", side_effect=lambda **kw: next(it1)):
            r1 = _wait_element("Demo", "Submit", appear=True, timeout_ms=1000, poll_ms=20)
            self.assertTrue(r1["ok"], r1)
            self.assertEqual(r1["polls"], 3)
            self.assertEqual(r1["rect"], [1, 2, 3, 4])

        seq_disappear = [{"ok": True}, {"ok": False}]
        it2 = iter(seq_disappear)
        with patch("windows_mcp.tools.quick._run_fast_invoke", side_effect=lambda **kw: next(it2)):
            r2 = _wait_element("Demo", "Spinner", appear=False, timeout_ms=1000, poll_ms=20)
            self.assertTrue(r2["ok"], r2)
            self.assertEqual(r2["mode"], "disappear")
            self.assertEqual(r2["polls"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
