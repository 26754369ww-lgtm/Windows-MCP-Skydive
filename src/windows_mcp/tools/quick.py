"""Skydive low-latency primitives — FastInvoke, SmartAct, ClickText, BatchActions."""

from __future__ import annotations

import ctypes
import json
import threading
import time
from collections.abc import Callable
from typing import Any, Literal

from mcp.types import ToolAnnotations
from windows_mcp.desktop.delta_frame import fast_thumb, thumb_diff_mask
from windows_mcp.infrastructure import with_analytics

_CT_MAP = {
    "button": "UIA_ButtonControlTypeId", "tab": "UIA_TabItemControlTypeId",
    "menuitem": "UIA_MenuItemControlTypeId", "link": "UIA_HyperlinkControlTypeId",
    "edit": "UIA_EditControlTypeId", "checkbox": "UIA_CheckBoxControlTypeId",
    "combobox": "UIA_ComboBoxControlTypeId", "listitem": "UIA_ListItemControlTypeId",
    "any": None,
}
_GHOST_PROCS = {"textinputhost", "nvidia overlay"}
_GHOST_TITLES = {"Program Manager"}
_user32, _kernel32, _dwmapi = ctypes.windll.user32, ctypes.windll.kernel32, ctypes.windll.dwmapi
_ENUM_PROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
_uia_tls = threading.local()
_ocr_lock, _ocr_cache, _OCR_TTL = threading.Lock(), {}, 2.5
_uia_list_lock, _uia_list_cache, _UIA_LIST_TTL = threading.Lock(), {}, 1.5


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _ms(t0: float) -> float:
    return round((time.perf_counter() - t0) * 1000, 1)


def _invalidate_caches(hwnd: int | None = None) -> None:
    with _uia_list_lock:
        if hwnd is None:
            _uia_list_cache.clear()
        else:
            for k in [k for k in _uia_list_cache if k[0] == hwnd]:
                _uia_list_cache.pop(k, None)
    with _ocr_lock:
        _ocr_cache.clear()


def _is_window_cloaked(hwnd: int) -> bool:
    c = ctypes.c_int(0)
    try:
        return _dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 14, ctypes.byref(c), ctypes.sizeof(c)) == 0 and c.value != 0
    except Exception:
        return False


def _hwnd_title(hwnd: int) -> str:
    n = _user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd))
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(ctypes.c_void_p(hwnd), buf, n + 1)
    return buf.value


def _hwnd_process_stem(hwnd: int) -> str:
    pid = ctypes.c_ulong(0)
    _user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    hp = _kernel32.OpenProcess(0x1000, False, pid.value) if pid.value else 0
    if not hp:
        return ""
    try:
        buf, sz = ctypes.create_unicode_buffer(260), ctypes.c_ulong(260)
        if _kernel32.QueryFullProcessImageNameW(ctypes.c_void_p(hp), 0, buf, ctypes.byref(sz)):
            base = buf.value.rsplit("\\", 1)[-1].casefold()
            return base[:-4] if base.endswith(".exe") else base
    finally:
        _kernel32.CloseHandle(ctypes.c_void_p(hp))
    return ""


def _hwnd_box(hwnd: int, vscreen: tuple[int, int, int, int] | None = None) -> list[int] | None:
    r = _RECT()
    try:
        if _dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
            _user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(r))
    except Exception:
        _user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(r))
    vx, vy, vw, vh = vscreen or tuple(_user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
    box = [max(vx, int(r.left)), max(vy, int(r.top)), min(vx + vw, int(r.right)), min(vy + vh, int(r.bottom))]
    return box if box[2] > box[0] and box[3] > box[1] else None


def _list_visible_windows(include_overlays: bool = False) -> list[dict[str, Any]]:
    fg = int(_user32.GetForegroundWindow())
    vs = tuple(_user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
    out: list[dict[str, Any]] = []

    def _cb(hwnd, _lp):
        h = int(hwnd)
        if not _user32.IsWindowVisible(hwnd) or _is_window_cloaked(h):
            return True
        title = _hwnd_title(h)
        if not title or (not include_overlays and title in _GHOST_TITLES):
            return True
        proc = _hwnd_process_stem(h)
        if not include_overlays and proc in _GHOST_PROCS:
            return True
        minimized = bool(_user32.IsIconic(ctypes.c_void_p(h)))
        out.append({"title": title[:120], "process": proc, "rect": None if minimized else _hwnd_box(h, vs), "minimized": minimized, "foreground": h == fg})
        return True

    _user32.EnumWindows(_ENUM_PROC(_cb), 0)
    return out


def _find_window_hwnd(window: str) -> tuple[int | None, str]:
    exact_q, cf = window.strip(), window.strip().casefold()
    if cf in ("active", "foreground"):
        fg = int(_user32.GetForegroundWindow())
        return (fg, _hwnd_title(fg)) if fg else (None, "")
    stem_q = cf[:-4] if cf.endswith(".exe") else cf
    exact, sub, proc = [], [], []

    def _cb(hwnd, _lp):
        h = int(hwnd)
        if not _user32.IsWindowVisible(hwnd) or _is_window_cloaked(h):
            return True
        title = _hwnd_title(h)
        if not title:
            return True
        if title == exact_q:
            exact.append((h, title))
            return False
        if cf in title.casefold():
            sub.append((h, title))
        elif not sub:
            s = _hwnd_process_stem(h)
            if s and (s == stem_q or stem_q in s):
                proc.append((h, title))
        return True

    _user32.EnumWindows(_ENUM_PROC(_cb), 0)
    return (exact or sub or proc or [(None, "")])[0]


def _find_window_rect(window: str, *, auto_restore: bool = False) -> tuple[list[int] | None, str, bool]:
    hwnd, title = _find_window_hwnd(window)
    if not hwnd:
        return None, "", False
    if _user32.IsIconic(ctypes.c_void_p(hwnd)):
        if not auto_restore:
            return None, title, True
        _user32.ShowWindow(ctypes.c_void_p(hwnd), 9)
        time.sleep(0.12)
    return _hwnd_box(hwnd), title, False


def _resolve_capture_rect(window: str | None, region: list[int] | None, *, auto_restore: bool = False):
    import windows_mcp.uia as uia

    if region and len(region) == 4:
        pts = [int(v) for v in region]
        return uia.Rect(*pts), (pts[0], pts[1]), None, None
    if window:
        wrect, title, minimized = _find_window_rect(window, auto_restore=auto_restore)
        if minimized:
            return None, (0, 0), title, f"window_minimized: {title!r}"
        if not wrect:
            return None, (0, 0), None, f"window_not_found: {window!r}"
        return uia.Rect(*wrect), (wrect[0], wrect[1]), title, None
    return None, (0, 0), None, None


def _create_uia():
    cached = getattr(_uia_tls, "ctx", None)
    if cached is not None:
        return cached
    import comtypes, comtypes.client

    comtypes.CoInitialize()
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as uia

    auto = comtypes.client.CreateObject(uia.CUIAutomation8, interface=uia.IUIAutomation)
    try:
        a6 = auto.QueryInterface(uia.IUIAutomation6)
        a6.TransactionTimeout, a6.ConnectionTimeout = 2000, 1000
    except Exception:
        pass
    cr = auto.CreateCacheRequest()
    cr.AddProperty(uia.UIA_NamePropertyId)
    cr.AddProperty(uia.UIA_BoundingRectanglePropertyId)
    cr.AddProperty(uia.UIA_ControlTypePropertyId)
    ids = (uia.UIA_ButtonControlTypeId, uia.UIA_HyperlinkControlTypeId, uia.UIA_TabItemControlTypeId, uia.UIA_MenuItemControlTypeId, uia.UIA_CheckBoxControlTypeId, uia.UIA_EditControlTypeId, uia.UIA_ComboBoxControlTypeId, uia.UIA_ListItemControlTypeId)
    ct_labels = {uia.UIA_ButtonControlTypeId: "button", uia.UIA_HyperlinkControlTypeId: "link", uia.UIA_TabItemControlTypeId: "tab", uia.UIA_MenuItemControlTypeId: "menuitem", uia.UIA_CheckBoxControlTypeId: "checkbox", uia.UIA_EditControlTypeId: "edit", uia.UIA_ComboBoxControlTypeId: "combobox", uia.UIA_ListItemControlTypeId: "listitem"}
    ic = auto.CreatePropertyCondition(uia.UIA_ControlTypePropertyId, ids[0])
    for cid in ids[1:]:
        ic = auto.CreateOrCondition(ic, auto.CreatePropertyCondition(uia.UIA_ControlTypePropertyId, cid))
    _uia_tls.ctx = (auto, uia, cr, ic, ct_labels)
    return _uia_tls.ctx


def _run_fast_invoke(window: str, name: str = "", action: str = "invoke", exact: bool = False, control_type: str = "button", fallback_click: bool = False, desktop: Any = None, limit: int = 50) -> dict[str, Any]:
    t0 = time.perf_counter()
    if action == "windows":
        wins, needle = _list_visible_windows(), (window or name or "").strip().casefold()
        if needle:
            wins = [w for w in wins if needle in w["title"].casefold() or needle in w["process"]]
        return {"ok": True, "action": "windows", "count": len(wins), "windows": wins[: max(1, min(100, int(limit)))], "elapsed_ms": _ms(t0)}

    hwnd, title = _find_window_hwnd(window)
    if not hwnd:
        return {"ok": False, "error": f"window_not_found: {window!r}", "elapsed_ms": _ms(t0)}
    auto, uia, cr, ic, ct_labels = _create_uia()
    win = auto.ElementFromHandle(hwnd)
    if not win:
        return {"ok": False, "error": f"uia_handle_failed: {title!r}", "window": title, "elapsed_ms": _ms(t0)}

    ct_key = (control_type or "button").strip().lower()
    ct_attr = "interactive" if ct_key == "interactive" else _CT_MAP.get(ct_key, _CT_MAP["button"])
    base_cond = ic if ct_key == "interactive" else (auto.CreatePropertyCondition(uia.UIA_ControlTypePropertyId, getattr(uia, ct_attr)) if ct_attr else auto.CreateTrueCondition())

    if action == "list":
        needle, cap, ck, now = (name or "").strip().casefold(), max(1, min(200, int(limit))), (hwnd, ct_key), time.perf_counter()
        with _uia_list_lock:
            ent = _uia_list_cache.get(ck)
            cached_all = ent[1] if (ent is not None and (now - ent[0]) <= _UIA_LIST_TTL) else None
        from_cache = cached_all is not None
        if cached_all is None:
            items, cached_all = win.FindAllBuildCache(uia.TreeScope_Descendants, base_cond, cr), []
            if items:
                for i in range(items.Length):
                    el = items.GetElement(i)
                    nm = (el.CachedName or "").strip() if el else ""
                    if not nm:
                        continue
                    r = el.CachedBoundingRectangle
                    if r.right > r.left and r.bottom > r.top:
                        cid = getattr(el, "CachedControlType", 0)
                        cached_all.append({"name": nm[:120], "type": ct_labels.get(cid, ct_key), "cx": (r.left + r.right) // 2, "cy": (r.top + r.bottom) // 2, "rect": [r.left, r.top, r.right, r.bottom]})
            with _uia_list_lock:
                if len(_uia_list_cache) > 8:
                    _uia_list_cache.clear()
                _uia_list_cache[ck] = (time.perf_counter(), cached_all)
        found = [e for e in cached_all if not needle or needle in e["name"].casefold()][:cap]
        return {"ok": True, "window": title, "action": "list", "control_type": ct_key, "count": len(found), "cached": from_cache, "elements": found, "elapsed_ms": _ms(t0)}

    target = None
    if exact:
        nc = auto.CreatePropertyCondition(uia.UIA_NamePropertyId, name)
        el = win.FindFirstBuildCache(uia.TreeScope_Descendants, auto.CreateAndCondition(base_cond, nc) if ct_attr else nc, cr)
        if el:
            target = el
    else:
        items, needle = win.FindAllBuildCache(uia.TreeScope_Descendants, base_cond, cr), name.casefold()
        if items:
            for i in range(items.Length):
                el = items.GetElement(i)
                if el and needle in (el.CachedName or "").casefold():
                    target = el
                    break
    if not target:
        return {"ok": False, "error": f"element_not_found: {name!r} in {title!r}", "window": title, "elapsed_ms": _ms(t0)}

    r = target.CachedBoundingRectangle
    rect = [r.left, r.top, r.right, r.bottom]
    info = {"ok": True, "window": title, "name": target.CachedName or "", "rect": rect, "action": action}
    if action == "find":
        return {**info, "elapsed_ms": _ms(t0)}
    if action == "focus":
        target.SetFocus()
        return {**info, "elapsed_ms": _ms(t0)}
    if action == "toggle":
        pat = target.GetCurrentPattern(uia.UIA_TogglePatternId)
        if not pat:
            return {**info, "ok": False, "error": "toggle_pattern_unavailable", "elapsed_ms": _ms(t0)}
        pat.QueryInterface(uia.IUIAutomationTogglePattern).Toggle()
        _invalidate_caches(hwnd)
        return {**info, "elapsed_ms": _ms(t0)}
    for pid, iface, method, act_name in ((uia.UIA_InvokePatternId, uia.IUIAutomationInvokePattern, "Invoke", "invoke"), (uia.UIA_SelectionItemPatternId, uia.IUIAutomationSelectionItemPattern, "Select", "select")):
        pat = target.GetCurrentPattern(pid)
        if pat:
            getattr(pat.QueryInterface(iface), method)()
            _invalidate_caches(hwnd)
            return {**info, "action": act_name, "elapsed_ms": _ms(t0)}
    if fallback_click and desktop is not None and rect[2] > rect[0] and rect[3] > rect[1]:
        cx, cy = (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2
        desktop.click(loc=[cx, cy], button="left", clicks=1)
        _invalidate_caches(hwnd)
        return {**info, "action": "fallback_click", "click_loc": [cx, cy], "elapsed_ms": _ms(t0)}
    return {**info, "ok": False, "error": "invoke_pattern_unavailable", "elapsed_ms": _ms(t0)}


def _norm(s: str) -> str:
    return "".join(s.split()).casefold()


def _match_ocr_text(result: Any, query: str) -> list[dict[str, Any]]:
    needle, matches = _norm(query), []
    if not needle:
        return matches
    for line in result.lines:
        words = getattr(line, "words", ()) or ()
        nw, hit = [_norm(w.text) for w in words], False
        for i in range(len(nw)):
            if not nw[i]:
                continue
            acc = ""
            for j in range(i, len(nw)):
                acc += nw[j]
                if needle in acc:
                    sp = words[i : j + 1]
                    matches.append({"text": "".join(w.text for w in sp), "box": [min(w.left for w in sp), min(w.top for w in sp), max(w.left + w.width for w in sp), max(w.top + w.height for w in sp)]})
                    hit = True
                    break
                if len(acc) > len(needle) + 12:
                    break
            if hit:
                break
        if not hit and needle in _norm(line.text):
            matches.append({"text": line.text, "box": [line.left, line.top, line.left + line.width, line.top + line.height]})
    return matches


def _recognize_cached(img: Any, language: str, cache_key: str) -> tuple[Any, float, bool]:
    import numpy as np
    from windows_mcp.ocr import service as ocr_svc

    thumb, now = fast_thumb(img, 12), time.perf_counter()
    with _ocr_lock:
        ent = _ocr_cache.get(cache_key)
        if ent is not None and (now - ent[0]) <= _OCR_TTL:
            if thumb[0] == ent[1][0]:
                return ent[2], 0.0, True
            mask = thumb_diff_mask(thumb, ent[1], threshold=10)
            if mask is not None and not np.any(mask):
                return ent[2], 0.0, True
    t0 = time.perf_counter()
    res = ocr_svc.recognize(img if img.mode == "RGB" else img.convert("RGB"), language or "")
    ms = _ms(t0)
    with _ocr_lock:
        if len(_ocr_cache) > 8:
            _ocr_cache.clear()
        _ocr_cache[cache_key] = (time.perf_counter(), thumb, res)
    return res, ms, False


def _run_click_text(text: str, *, window: str | None = None, region: list[int] | None = None, action: str = "click", occurrence: int = 1, near: list[int] | None = None, scroll_search: int = 0, scroll_direction: str = "down", language: str = "", max_width: int = 1440, desktop: Any = None) -> dict[str, Any]:
    from PIL import Image
    from windows_mcp.desktop import screenshot as ss

    t0 = time.perf_counter()
    if window and action != "find" and desktop is not None:
        h_fg, _ = _find_window_hwnd(window)
        if h_fg and int(_user32.GetForegroundWindow()) != h_fg:
            try:
                desktop.bring_window_to_top(h_fg)
                time.sleep(0.08)
            except Exception:
                pass
    cap_rect, (ox, oy), win_title, err = _resolve_capture_rect(window, region, auto_restore=(action != "find"))
    if err:
        return {"ok": False, "error": err, "elapsed_ms": _ms(t0)}

    max_scrolls = max(0, min(6, int(scroll_search))) if desktop is not None else 0
    sdir, scrolls_done, scroll_exhausted, prev_st = ("up" if str(scroll_direction).strip().lower() == "up" else "down"), 0, False, None
    while True:
        img, backend = ss.capture(cap_rect)
        scale = (max_width / float(img.width)) if (max_width > 0 and img.width > max_width) else 1.0
        if scale != 1.0:
            img = img.resize((max_width, max(1, int(round(img.height * scale)))), Image.BILINEAR)
        cur_st = fast_thumb(img, 12) if max_scrolls > 0 else None
        if prev_st is not None and cur_st is not None and cur_st[0] == prev_st[0]:
            scroll_exhausted = True
            break
        ocr_res, ocr_ms, cached = _recognize_cached(img, language, f"{win_title or region or 'full'}:{language}:{img.width}x{img.height}")
        raw = _match_ocr_text(ocr_res, text)
        if raw or scrolls_done >= max_scrolls:
            break
        prev_st = cur_st
        desktop.scroll(loc=[ox + int(round(img.width / scale)) // 2, oy + int(round(img.height / scale)) // 2], type="vertical", direction=sdir, wheel_times=5)
        _invalidate_caches()
        time.sleep(0.12)
        scrolls_done += 1

    if not raw:
        return {"ok": False, "error": f"text_not_found: {text!r}", "window": win_title, "backend": backend, "ocr_ms": ocr_ms, "ocr_cached": cached, "scrolls_done": scrolls_done, "scroll_exhausted": scroll_exhausted, "lines_scanned": len(ocr_res.lines), "elapsed_ms": _ms(t0)}

    inv = 1.0 / scale
    ms_list = [{"text": m["text"], "cx": ox + int(round((m["box"][0] + m["box"][2]) * inv / 2)), "cy": oy + int(round((m["box"][1] + m["box"][3]) * inv / 2)), "rect": [ox + int(round(m["box"][0] * inv)), oy + int(round(m["box"][1] * inv)), ox + int(round(m["box"][2] * inv)), oy + int(round(m["box"][3] * inv))]} for m in raw]
    chosen = min(ms_list, key=lambda m: (m["cx"] - int(near[0])) ** 2 + (m["cy"] - int(near[1])) ** 2) if (near and len(near) == 2) else ms_list[max(0, min(len(ms_list) - 1, int(occurrence) - 1))]
    out = {"ok": True, "action": action, "matched": chosen, "total_matches": len(ms_list), "window": win_title, "backend": backend, "ocr_ms": ocr_ms, "ocr_cached": cached, "scrolls_done": scrolls_done}
    if action == "find":
        return {**out, "matches": ms_list[:10], "elapsed_ms": _ms(t0)}
    if desktop is None:
        return {**out, "ok": False, "error": "desktop_unavailable"}
    loc = [chosen["cx"], chosen["cy"]]
    if action == "move":
        desktop.move(loc)
    else:
        desktop.click(loc=loc, button="right" if action == "right_click" else "left", clicks=2 if action == "double_click" else 1)
        _invalidate_caches()
    return {**out, "elapsed_ms": _ms(t0)}


def _wait_text(text: str, *, window: str | None = None, region: list[int] | None = None, appear: bool = True, timeout_ms: int = 5000, poll_ms: int = 120, language: str = "", max_width: int = 1440) -> dict[str, Any]:
    """Wait until text visually appears (or disappears) via dxcam + memcmp-gated WinRT OCR."""
    from PIL import Image
    from windows_mcp.desktop import screenshot as ss

    t0 = time.perf_counter()
    cap_rect, (ox, oy), win_title, err = _resolve_capture_rect(window, region)
    if err:
        return {"ok": False, "error": err, "elapsed_ms": _ms(t0)}

    deadline = t0 + max(0.1, min(20.0, timeout_ms / 1000.0))
    last_thumb, ocr_runs, frames = None, 0, 0
    while True:
        img, _ = ss.capture(cap_rect)
        frames += 1
        scale = (max_width / float(img.width)) if (max_width > 0 and img.width > max_width) else 1.0
        if scale != 1.0:
            img = img.resize((max_width, max(1, int(round(img.height * scale)))), Image.BILINEAR)
        cur_thumb = fast_thumb(img, 12)
        if last_thumb is None or cur_thumb[0] != last_thumb[0]:
            last_thumb = cur_thumb
            ocr_runs += 1
            ocr_res, _, _ = _recognize_cached(img, language, f"wt:{win_title or region or 'full'}:{language}:{img.width}x{img.height}")
            hits = _match_ocr_text(ocr_res, text)
            if appear and hits:
                inv = 1.0 / scale
                b = hits[0]["box"]
                return {"ok": True, "mode": "appear", "text": text, "matched": {"text": hits[0]["text"], "cx": ox + int(round((b[0] + b[2]) * inv / 2)), "cy": oy + int(round((b[1] + b[3]) * inv / 2))}, "frames": frames, "ocr_runs": ocr_runs, "elapsed_ms": _ms(t0)}
            if (not appear) and (not hits):
                return {"ok": True, "mode": "disappear", "text": text, "frames": frames, "ocr_runs": ocr_runs, "elapsed_ms": _ms(t0)}
        if time.perf_counter() >= deadline:
            return {"ok": False, "timeout": True, "mode": "appear" if appear else "disappear", "text": text, "frames": frames, "ocr_runs": ocr_runs, "elapsed_ms": _ms(t0)}
        time.sleep(max(0.03, poll_ms / 1000.0))


def _wait_element(window: str, name: str, *, control_type: str = "interactive", exact: bool = False, appear: bool = True, timeout_ms: int = 5000, poll_ms: int = 50) -> dict[str, Any]:
    """Wait for a named UIA element to appear or disappear (background-safe, zero OCR)."""
    t0 = time.perf_counter()
    deadline = t0 + max(0.05, min(20.0, timeout_ms / 1000.0))
    polls = 0
    while True:
        polls += 1
        res = _run_fast_invoke(window=window, name=name, action="find", exact=exact, control_type=control_type)
        found = bool(res.get("ok"))
        if appear and found:
            return {"ok": True, "mode": "appear", "window": res.get("window", window), "name": res.get("name", name), "rect": res.get("rect"), "polls": polls, "elapsed_ms": _ms(t0)}
        if (not appear) and (not found):
            return {"ok": True, "mode": "disappear", "window": window, "name": name, "polls": polls, "elapsed_ms": _ms(t0)}
        if time.perf_counter() >= deadline:
            return {"ok": False, "timeout": True, "mode": "appear" if appear else "disappear", "window": window, "name": name, "polls": polls, "elapsed_ms": _ms(t0)}
        time.sleep(max(0.02, poll_ms / 1000.0))


def _wait_visual(mode: str, *, window: str | None = None, region: list[int] | None = None, timeout_ms: int = 3000, stable_ms: int = 280, threshold: float = 0.002, poll_ms: int = 40) -> dict[str, Any]:
    import numpy as np
    from windows_mcp.desktop import screenshot as ss

    t0 = time.perf_counter()
    cap_rect, _, _, _ = _resolve_capture_rect(window, region)
    prev = fast_thumb(ss.capture(cap_rect)[0], 12)
    deadline, stable_sec, stable_since, frames, ratio = t0 + max(0.05, min(15.0, timeout_ms / 1000.0)), max(0.08, min(5.0, stable_ms / 1000.0)), time.perf_counter(), 1, 0.0
    while time.perf_counter() < deadline:
        time.sleep(max(0.015, poll_ms / 1000.0))
        cur = fast_thumb(ss.capture(cap_rect)[0], 12)
        frames += 1
        ratio = 0.0 if cur[0] == prev[0] else (1.0 if (m := thumb_diff_mask(cur, prev, 12)) is None else float(np.count_nonzero(m)) / float(m.size))
        if mode == "change" and ratio >= threshold:
            return {"ok": True, "mode": mode, "changed_ratio": round(ratio, 4), "frames": frames, "elapsed_ms": _ms(t0)}
        if mode == "stable":
            if ratio >= threshold:
                prev, stable_since = cur, time.perf_counter()
            elif time.perf_counter() - stable_since >= stable_sec:
                return {"ok": True, "mode": mode, "changed_ratio": round(ratio, 4), "frames": frames, "elapsed_ms": _ms(t0)}
    return {"ok": False, "mode": mode, "timeout": True, "changed_ratio": round(ratio, 4), "frames": frames, "elapsed_ms": _ms(t0)}


def _run_smart_act(target: str, *, window: str | None = None, action: str = "click", text: str = "", clear: bool = False, press_enter: bool = False, occurrence: int = 1, near: list[int] | None = None, scroll_search: int = 0, verify_change: bool = False, verify_timeout_ms: int = 900, desktop: Any = None) -> dict[str, Any]:
    import numpy as np
    from windows_mcp.desktop import screenshot as ss

    t0 = time.perf_counter()
    vrect, _, _, verr = _resolve_capture_rect(window, None, auto_restore=(action != "find")) if (verify_change and action != "find") else (None, (0, 0), None, None)
    if verr and action != "find":
        return {"ok": False, "target": target, "window": window, "strategy_used": "none", "error": verr, "elapsed_ms": _ms(t0)}

    def _verify_since(bthumb):
        tv, dl = time.perf_counter(), time.perf_counter() + max(0.1, min(5.0, verify_timeout_ms / 1000.0))
        while time.perf_counter() < dl:
            time.sleep(0.04)
            cur = fast_thumb(ss.capture(vrect)[0], 12)
            if cur[0] == bthumb[0]:
                continue
            m = thumb_diff_mask(cur, bthumb, 12)
            if m is None or (float(np.count_nonzero(m)) / float(m.size)) >= 0.0015:
                return True, _ms(tv)
        return False, _ms(tv)

    before = fast_thumb(ss.capture(vrect)[0], 12) if (verify_change and action != "find") else None
    strategy, detail, retried = None, {}, False
    if window and action in ("click", "find"):
        for ex in (True, False):
            res = _run_fast_invoke(window=window, name=target, action="find" if action == "find" else "invoke", exact=ex, control_type="button" if ex else "interactive")
            if res.get("ok"):
                strategy, detail = ("uia_exact" if ex else "uia_fuzzy"), res
                break
    if strategy is None:
        ocr_act = "find" if action in ("find", "type") else action
        res = _run_click_text(text=target, window=window, action=ocr_act, occurrence=occurrence, near=near, scroll_search=scroll_search, desktop=None if (ocr_act == "find" and scroll_search == 0) else desktop)
        if not res.get("ok"):
            return {"ok": False, "target": target, "window": window, "strategy_used": "none", "error": res.get("error", "target_not_found"), "elapsed_ms": _ms(t0)}
        strategy, detail = "ocr_visual", res
        if action == "type" and desktop is not None:
            desktop.type(loc=[res["matched"]["cx"], res["matched"]["cy"]], text=text, clear=clear, press_enter=press_enter)
            _invalidate_caches()
            strategy = "ocr_type"

    verified, verify_ms = (None, 0.0)
    if before is not None:
        verified, verify_ms = _verify_since(before)
        if not verified and strategy == "ocr_visual" and action != "find":
            _invalidate_caches()
            b2 = fast_thumb(ss.capture(vrect)[0], 12)
            r2 = _run_click_text(text=target, window=window, action=action, occurrence=occurrence, near=near, desktop=desktop)
            if r2.get("ok"):
                retried, detail = True, r2
                v2, vm2 = _verify_since(b2)
                verified, verify_ms = v2, round(verify_ms + vm2, 1)
    return {"ok": True, "target": target, "action": action, "strategy_used": strategy, "verified_changed": verified, "verify_ms": verify_ms, "retried": retried, "detail": detail, "elapsed_ms": _ms(t0)}


def _exec_batch_step(step: dict[str, Any], desktop: Any) -> dict[str, Any]:
    op = str(step.get("op", "")).strip().lower()
    if op == "move":
        desktop.move(loc=step["loc"]); return {"ok": True}
    if op == "wait_ms":
        time.sleep(max(0, min(10_000, int(step.get("ms", 100)))) / 1000.0); return {"ok": True}
    if op in ("click", "type", "shortcut", "scroll", "switch_window"):
        if op == "click": desktop.click(loc=step["loc"], button=step.get("button", "left"), clicks=int(step.get("clicks", 1))); res = {"ok": True}
        elif op == "type": desktop.type(loc=step["loc"], text=step["text"], clear=step.get("clear", False), caret_position=step.get("caret_position", "idle"), press_enter=step.get("press_enter", False)); res = {"ok": True}
        elif op == "shortcut": desktop.shortcut(step["shortcut"]); res = {"ok": True}
        elif op == "scroll": desktop.scroll(loc=step.get("loc"), type=step.get("type", "vertical"), direction=step.get("direction", "down"), wheel_times=int(step.get("wheel_times", 3))); res = {"ok": True}
        else: msg, rc = desktop.switch_app(step["window"]); res = {"ok": rc == 0, "message": msg}
        _invalidate_caches()
        return res
    if op in ("wait_change", "wait_stable"):
        return _wait_visual("change" if op == "wait_change" else "stable", window=step.get("window"), region=step.get("region"), timeout_ms=int(step.get("timeout_ms", 3000 if op == "wait_change" else 4000)), stable_ms=int(step.get("stable_ms", 280)), threshold=float(step.get("threshold", 0.002)))
    if op == "wait_text":
        return _wait_text(text=step["text"], window=step.get("window"), region=step.get("region"), appear=bool(step.get("appear", True)), timeout_ms=int(step.get("timeout_ms", 5000)), poll_ms=int(step.get("poll_ms", 120)), language=str(step.get("language", "")))
    if op == "wait_element":
        return _wait_element(window=step["window"], name=step["name"], control_type=step.get("control_type", "interactive"), exact=bool(step.get("exact", False)), appear=bool(step.get("appear", True)), timeout_ms=int(step.get("timeout_ms", 5000)), poll_ms=int(step.get("poll_ms", 50)))
    if op == "click_text":
        act, ss_n = str(step.get("action", "click")), int(step.get("scroll_search", 0))
        return _run_click_text(text=step["text"], window=step.get("window"), region=step.get("region"), action=act, occurrence=int(step.get("occurrence", 1)), near=step.get("near"), scroll_search=ss_n, scroll_direction=str(step.get("scroll_direction", "down")), language=str(step.get("language", "")), desktop=None if (act == "find" and ss_n == 0) else desktop)
    if op == "smart_act":
        act, ss_n = str(step.get("action", "click")), int(step.get("scroll_search", 0))
        return _run_smart_act(target=step["target"], window=step.get("window"), action=act, text=str(step.get("text", "")), clear=bool(step.get("clear", False)), press_enter=bool(step.get("press_enter", False)), occurrence=int(step.get("occurrence", 1)), near=step.get("near"), scroll_search=ss_n, verify_change=bool(step.get("verify_change", False)), verify_timeout_ms=int(step.get("verify_timeout_ms", 900)), desktop=None if (act == "find" and ss_n == 0) else desktop)
    if op == "fast_invoke":
        fb = bool(step.get("fallback_click", False))
        return _run_fast_invoke(window=step.get("window", ""), name=step.get("name", ""), action=step.get("action", "invoke"), exact=bool(step.get("exact", False)), control_type=step.get("control_type", "button"), fallback_click=fb, desktop=desktop if fb else None, limit=int(step.get("limit", 50)))
    raise ValueError(f"Unsupported op: {op!r}")


def register(mcp: Any, *, get_desktop: Callable[[], Any], get_analytics: Callable[[], Any]) -> None:
    @mcp.tool(name="FastInvoke", description="Skydive native UIA action (~30ms): finds/invokes/toggles/focuses/lists elements in a window (title, process name, or 'active') WITHOUT moving cursor. Use action='windows' (~1ms) for visible apps or action='list' for 30x faster element discovery.", annotations=ToolAnnotations(title="FastInvoke", readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False))
    @with_analytics(get_analytics(), "FastInvoke-Tool", run_sync_in_thread=False)
    def fast_invoke_tool(window: str = "", name: str = "", action: Literal["invoke", "toggle", "focus", "find", "list", "windows"] = "invoke", exact: bool = False, control_type: Literal["button", "tab", "menuitem", "link", "edit", "checkbox", "combobox", "listitem", "interactive", "any"] = "button", fallback_click: bool = False, limit: int = 50) -> str:
        return json.dumps(_run_fast_invoke(window=window, name=name, action=action, exact=exact, control_type=control_type, fallback_click=fallback_click, desktop=get_desktop() if fallback_click else None, limit=limit), ensure_ascii=False)

    @mcp.tool(name="SmartAct", description="Skydive closed-loop semantic action across ANY Windows app: UIA-first -> dxcam+WinRT OCR fallback (near/occurrence/scroll_search) -> optional visual verify + auto-retry, in ONE call.", annotations=ToolAnnotations(title="SmartAct", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False))
    @with_analytics(get_analytics(), "SmartAct-Tool", run_sync_in_thread=False)
    def smart_act_tool(target: str, window: str | None = None, action: Literal["click", "double_click", "right_click", "type", "find"] = "click", text: str = "", clear: bool = False, press_enter: bool = False, occurrence: int = 1, near: list[int] | str | None = None, scroll_search: int = 0, verify_change: bool = False, verify_timeout_ms: int = 900) -> str:
        return json.dumps(_run_smart_act(target=target, window=window, action=action, text=text, clear=clear, press_enter=press_enter, occurrence=occurrence, near=json.loads(near) if isinstance(near, str) else near, scroll_search=scroll_search, verify_change=verify_change, verify_timeout_ms=verify_timeout_ms, desktop=None if (action == "find" and scroll_search == 0) else get_desktop()), ensure_ascii=False)

    @mcp.tool(name="ClickText", description="Universal visual text clicker (browsers, Canvas, Wallpaper Engine, WeChat, games, PDFs). dxcam + offline WinRT OCR (zh/en) with C memcmp cache, near=[x,y], occurrence, and bidirectional scroll_search.", annotations=ToolAnnotations(title="ClickText", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False))
    @with_analytics(get_analytics(), "ClickText-Tool", run_sync_in_thread=False)
    def click_text_tool(text: str, window: str | None = None, region: list[int] | str | None = None, action: Literal["click", "double_click", "right_click", "move", "find"] = "click", occurrence: int = 1, near: list[int] | str | None = None, scroll_search: int = 0, scroll_direction: Literal["down", "up"] = "down", language: str = "") -> str:
        return json.dumps(_run_click_text(text=text, window=window, region=json.loads(region) if isinstance(region, str) else region, action=action, occurrence=occurrence, near=json.loads(near) if isinstance(near, str) else near, scroll_search=scroll_search, scroll_direction=scroll_direction, language=language, desktop=None if (action == "find" and scroll_search == 0) else get_desktop()), ensure_ascii=False)

    @mcp.tool(name="BatchActions", description="Skydive chained execution in ONE MCP round-trip. Ops: click, move, type, shortcut, scroll, switch_window, wait_ms, wait_change, wait_stable, wait_text, click_text, smart_act, fast_invoke. Set return_screenshot=True to attach a post-action frame.", annotations=ToolAnnotations(title="BatchActions", readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False))
    @with_analytics(get_analytics(), "BatchActions-Tool", run_sync_in_thread=False)
    def batch_actions_tool(actions: list[dict[str, Any]] | str, return_screenshot: bool = False, screenshot_window: str | None = None, delta_only: bool = False) -> Any:
        steps = json.loads(actions) if isinstance(actions, str) else actions
        if not isinstance(steps, list) or not steps:
            raise ValueError("actions must be a non-empty list of step dicts")
        desktop, t_all, results = get_desktop(), time.perf_counter(), []
        for idx, step in enumerate(steps):
            t0, op = time.perf_counter(), str(step.get("op", "")).strip().lower()
            try:
                res = _exec_batch_step(step, desktop)
                row = {"i": idx, "op": op, **res, "elapsed_ms": res.get("elapsed_ms", _ms(t0))}
            except Exception as exc:
                row = {"i": idx, "op": op, "ok": False, "error": str(exc), "elapsed_ms": _ms(t0)}
            results.append(row)
            if not row.get("ok"):
                return json.dumps({"ok": False, "stopped_at": idx, "total_ms": _ms(t_all), "steps": results}, ensure_ascii=False)
        summary = json.dumps({"ok": True, "total_ms": _ms(t_all), "steps": results}, ensure_ascii=False)
        if not return_screenshot:
            return summary
        from windows_mcp.tools._snapshot_helpers import build_snapshot_response, capture_desktop_state

        region, note_extra = None, ""
        if screenshot_window:
            wrect, wtitle, wmin = _find_window_rect(screenshot_window)
            if wmin:
                note_extra = f"\nNote: screenshot_window {wtitle!r} is minimized; fell back to full screen."
            elif wrect is None:
                note_extra = f"\nNote: screenshot_window {screenshot_window!r} not found; fell back to full screen."
            else:
                region = wrect
        cap = capture_desktop_state(desktop, use_vision=True, use_dom=False, use_annotation=False, use_ui_tree=False, width_reference_line=None, height_reference_line=None, display=None, region=region, tool_name="BatchActions screenshot", delta_only=delta_only)
        return build_snapshot_response(cap, include_ui_details=False, ui_detail_note=f"BatchActions: {summary}{note_extra}")
