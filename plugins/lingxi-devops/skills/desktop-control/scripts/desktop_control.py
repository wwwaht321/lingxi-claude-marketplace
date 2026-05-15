#!/usr/bin/env python3
"""macOS Desktop Control Module for WPS Lingxi.

Provides screenshot, mouse, keyboard, clipboard, window, and app management
capabilities via a Python API. Requires: pyautogui, mss, Pillow, pyobjc.

Usage (from Jupyter):
    import sys, os
    sys.path.insert(0, os.path.join(os.getenv("SKILL_PATH"), "desktop-control", "scripts"))
    import desktop_control as dc

    # Screenshot
    info = dc.screenshot()          # base64 JPEG
    img  = dc.screenshot_image()    # PIL Image object
    path = dc.screenshot_save("~/Desktop/screen.png")

    # Mouse
    dc.click(500, 300)
    dc.right_click(500, 300)
    dc.double_click(500, 300)
    dc.drag(100, 200, 400, 500)
    dc.move_mouse(500, 300)
    dc.scroll_up(5)
    dc.scroll_down(5)
    pos = dc.cursor_position()

    # Keyboard
    dc.type_text("Hello World")
    dc.press_key("enter")
    dc.hotkey("cmd", "s")
    dc.hold_keys(["shift"], 500)

    # Clipboard
    dc.set_clipboard("text")
    text = dc.get_clipboard()

    # Windows & Apps
    apps = dc.list_windows()
    apps = dc.list_running_apps()
    dc.open_app("Safari")
    dc.activate_app("Safari")
    dc.frontmost_app()

    # Display
    displays = dc.list_displays()
    dc.capture_region(100, 100, 500, 300)  # x, y, w, h

    # Permissions
    dc.check_permissions()
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import time
from io import BytesIO
from pathlib import Path
from typing import Any, Optional

import mss
from PIL import Image

os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
os.environ.setdefault("PYAUTOGUI_HIDE_SUPPORT_PROMPT", "1")

import pyautogui  # noqa: E402

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0


# ── Key Mapping ────────────────────────────────────────────────────────────────

KEY_MAP = {
    "cmd": "command", "command": "command", "meta": "command", "super": "command",
    "ctrl": "ctrl", "control": "ctrl",
    "shift": "shift",
    "alt": "option", "option": "option", "opt": "option",
    "fn": "fn",
    "escape": "esc", "esc": "esc",
    "enter": "enter", "return": "enter",
    "tab": "tab", "space": "space",
    "backspace": "backspace", "delete": "delete", "forwarddelete": "delete",
    "up": "up", "down": "down", "left": "left", "right": "left",
    "home": "home", "end": "end", "pageup": "pageup", "pagedown": "pagedown",
    "capslock": "capslock",
    "-": "minus", "=": "equals",
    **{f"f{i}": f"f{i}" for i in range(1, 13)},
}


def _normalize_key(name: str) -> str:
    key = name.strip().lower()
    if key not in KEY_MAP:
        raise ValueError(f"Unsupported key: {name!r}. Supported: {sorted(KEY_MAP.keys())}")
    return KEY_MAP[key]


# ── Internal Helpers ───────────────────────────────────────────────────────────

def _run_osascript(script: str) -> str:
    result = subprocess.run(
        ["osascript", "-e", script],
        text=True, capture_output=True, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "osascript failed")
    return result.stdout.strip()


def _display_size() -> tuple[int, int]:
    return pyautogui.size()


def _save_image(img: Image.Image, path: str, fmt: str = "PNG") -> str:
    path = os.path.expanduser(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    img.save(path, format=fmt)
    return os.path.abspath(path)


def _image_to_base64(img: Image.Image, fmt: str = "JPEG", quality: int = 75) -> str:
    buf = BytesIO()
    img.save(buf, format=fmt, quality=quality, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


# ── Screenshot ─────────────────────────────────────────────────────────────────

def screenshot(display_id: Optional[int] = None, resize: Optional[tuple[int, int]] = None) -> dict[str, Any]:
    """Capture a display screenshot as base64 JPEG.

    Args:
        display_id: Display ID (None = primary).
        resize: Optional (width, height) to resize.
    Returns:
        Dict with keys: base64, width, height, displayWidth, displayHeight, displayId.
    """
    display = _choose_display(display_id)
    monitor = {"left": display["originX"], "top": display["originY"],
               "width": display["width"], "height": display["height"]}
    with mss.mss() as sct:
        raw = sct.grab(monitor)
        img = Image.frombytes("RGB", raw.size, raw.rgb)
    if resize:
        img = img.resize(resize, Image.Resampling.LANCZOS)
    return {
        "base64": _image_to_base64(img),
        "width": img.width,
        "height": img.height,
        "displayWidth": display["width"],
        "displayHeight": display["height"],
        "displayId": display["displayId"],
        "originX": display["originX"],
        "originY": display["originY"],
    }


def screenshot_image(display_id: Optional[int] = None) -> Image.Image:
    """Capture a display screenshot as PIL Image."""
    display = _choose_display(display_id)
    monitor = {"left": display["originX"], "top": display["originY"],
               "width": display["width"], "height": display["height"]}
    with mss.mss() as sct:
        raw = sct.grab(monitor)
        return Image.frombytes("RGB", raw.size, raw.rgb)


def screenshot_save(path: str = "~/Desktop/screenshot.png",
                    display_id: Optional[int] = None,
                    fmt: str = "PNG") -> str:
    """Capture screenshot and save to file. Returns absolute path."""
    img = screenshot_image(display_id)
    return _save_image(img, path, fmt)


def capture_region(x: int, y: int, width: int, height: int,
                   resize: Optional[tuple[int, int]] = None) -> dict[str, Any]:
    """Capture a screen region as base64 JPEG.

    Args:
        x, y: Top-left corner.
        width, height: Region size.
        resize: Optional (width, height) to resize.
    """
    region = {"left": x, "top": y, "width": width, "height": height}
    with mss.mss() as sct:
        raw = sct.grab(region)
        img = Image.frombytes("RGB", raw.size, raw.rgb)
    if resize:
        img = img.resize(resize, Image.Resampling.LANCZOS)
    return {"base64": _image_to_base64(img), "width": img.width, "height": img.height}


# ── Display Management ─────────────────────────────────────────────────────────

def _choose_display(display_id: Optional[int] = None) -> dict[str, Any]:
    displays = list_displays()
    if not displays:
        raise RuntimeError("No active displays found")
    if display_id is None:
        for d in displays:
            if d["isPrimary"]:
                return d
        return displays[0]
    for d in displays:
        if d["displayId"] == display_id:
            return d
    raise RuntimeError(f"Unknown display: {display_id}")


def list_displays() -> list[dict[str, Any]]:
    """List all active displays with geometry info."""
    from Quartz import (CGDisplayBounds, CGDisplayIsMain, CGDisplayModeGetPixelHeight,
                         CGDisplayModeGetPixelWidth, CGDisplayPixelsHigh,
                         CGDisplayPixelsWide, CGGetActiveDisplayList, CGMainDisplayID)

    max_displays = 32
    err, active, count = CGGetActiveDisplayList(max_displays, None, None)
    if err != 0:
        raise RuntimeError(f"CGGetActiveDisplayList failed: {err}")

    displays = []
    main_id = CGMainDisplayID()
    for idx, display_id in enumerate(active[:count]):
        bounds = CGDisplayBounds(display_id)
        logical_w = int(bounds.size.width)
        logical_h = int(bounds.size.height)
        physical_w = int(CGDisplayPixelsWide(display_id))
        physical_h = int(CGDisplayPixelsHigh(display_id))
        try:
            from Quartz import CGDisplayCopyDisplayMode, CGDisplayModeGetPixelWidth as _w, CGDisplayModeGetPixelHeight as _h
            mode = CGDisplayCopyDisplayMode(display_id)
            if mode:
                physical_w = int(_w(mode)) or physical_w
                physical_h = int(_h(mode)) or physical_h
        except Exception:
            pass
        scale = physical_w / logical_w if logical_w else 1
        displays.append({
            "displayId": int(display_id),
            "width": logical_w,
            "height": logical_h,
            "scaleFactor": round(scale, 2),
            "originX": int(bounds.origin.x),
            "originY": int(bounds.origin.y),
            "isPrimary": bool(display_id == main_id or CGDisplayIsMain(display_id)),
            "name": f"Display {idx + 1}",
        })
    return displays


# ── Mouse ──────────────────────────────────────────────────────────────────────

def click(x: int, y: int, button: str = "left", clicks: int = 1,
          modifiers: Optional[list[str]] = None) -> None:
    """Click at coordinates. Modifiers e.g. ['cmd', 'shift']."""
    pyautogui.moveTo(x, y)
    if modifiers:
        keys = [_normalize_key(m) for m in modifiers]
        for k in keys:
            pyautogui.keyDown(k)
        try:
            pyautogui.click(x=x, y=y, button=button, clicks=clicks, interval=0.08)
        finally:
            for k in reversed(keys):
                pyautogui.keyUp(k)
    else:
        pyautogui.click(x=x, y=y, button=button, clicks=clicks, interval=0.08)


def left_click(x: int, y: int) -> None:
    click(x, y, "left", 1)


def right_click(x: int, y: int) -> None:
    click(x, y, "right", 1)


def double_click(x: int, y: int) -> None:
    click(x, y, "left", 2)


def triple_click(x: int, y: int) -> None:
    click(x, y, "left", 3)


def drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.2,
         button: str = "left") -> None:
    """Drag from (x1,y1) to (x2,y2)."""
    pyautogui.moveTo(x1, y1)
    pyautogui.dragTo(x2, y2, duration=duration, button=button)


def move_mouse(x: int, y: int) -> None:
    """Move mouse to coordinates."""
    pyautogui.moveTo(x, y)


def scroll_up(clicks: int = 5, x: Optional[int] = None, y: Optional[int] = None) -> None:
    """Scroll up. If x,y given, move mouse there first."""
    if x is not None and y is not None:
        pyautogui.moveTo(x, y)
    pyautogui.scroll(clicks, x=x or pyautogui.position().x, y=y or pyautogui.position().y)


def scroll_down(clicks: int = 5, x: Optional[int] = None, y: Optional[int] = None) -> None:
    """Scroll down."""
    if x is not None and y is not None:
        pyautogui.moveTo(x, y)
    pyautogui.scroll(-clicks, x=x or pyautogui.position().x, y=y or pyautogui.position().y)


def scroll_left(clicks: int = 5) -> None:
    pos = pyautogui.position()
    pyautogui.hscroll(-clicks, x=pos.x, y=pos.y)


def scroll_right(clicks: int = 5) -> None:
    pos = pyautogui.position()
    pyautogui.hscroll(clicks, x=pos.x, y=pos.y)


def cursor_position() -> dict[str, int]:
    """Get current mouse position as {x, y}."""
    x, y = pyautogui.position()
    return {"x": int(x), "y": int(y)}


# ── Keyboard ───────────────────────────────────────────────────────────────────

def type_text(text: str, interval: float = 0.01) -> None:
    """Type text character by character. For Chinese input, prefer set_clipboard + paste."""
    pyautogui.write(text, interval=interval)


def paste_text(text: str) -> None:
    """Type text via clipboard paste (works with IME / Chinese input)."""
    from AppKit import NSPasteboard, NSPasteboardTypeString
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    pb.setString_forType_(text, NSPasteboardTypeString)
    pyautogui.hotkey("command", "v")
    time.sleep(0.05)


def press_key(key: str) -> None:
    """Press a single key."""
    pyautogui.press(_normalize_key(key))


def hotkey(*keys: str, interval: float = 0.02) -> None:
    """Press a key combination, e.g. hotkey('cmd', 's')."""
    normalized = [_normalize_key(k) for k in keys]
    pyautogui.hotkey(*normalized, interval=interval)


def hold_keys(keys: list[str], duration_ms: int) -> None:
    """Hold keys for a duration, then release."""
    normalized = [_normalize_key(k) for k in keys]
    for k in normalized:
        pyautogui.keyDown(k)
    try:
        time.sleep(max(duration_ms, 0) / 1000)
    finally:
        for k in reversed(normalized):
            pyautogui.keyUp(k)


# ── Clipboard ──────────────────────────────────────────────────────────────────

def get_clipboard() -> str:
    """Read text from system clipboard."""
    from AppKit import NSPasteboard, NSPasteboardTypeString
    value = NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString)
    return "" if value is None else str(value)


def set_clipboard(text: str) -> None:
    """Write text to system clipboard."""
    from AppKit import NSPasteboard, NSPasteboardTypeString
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    pb.setString_forType_(text, NSPasteboardTypeString)


# ── Window & App Management ────────────────────────────────────────────────────

def list_windows() -> list[dict[str, Any]]:
    """List on-screen windows. Returns list of dicts with ownerName, title, bounds."""
    from Quartz import (CGWindowListCopyWindowInfo, kCGNullWindowID, kCGWindowBounds,
                         kCGWindowIsOnscreen, kCGWindowLayer, kCGWindowListExcludeDesktopElements,
                         kCGWindowListOptionOnScreenOnly, kCGWindowName, kCGWindowOwnerName)
    windows = CGWindowListCopyWindowInfo(
        kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements,
        kCGNullWindowID,
    )
    out = []
    for w in windows or []:
        if int(w.get(kCGWindowLayer, 0)) != 0:
            continue
        if not bool(w.get(kCGWindowIsOnscreen, True)):
            continue
        bounds = w.get(kCGWindowBounds) or {}
        bw = int(bounds.get("Width", 0))
        bh = int(bounds.get("Height", 0))
        if bw <= 1 or bh <= 1:
            continue
        out.append({
            "ownerName": w.get(kCGWindowOwnerName, "") or "",
            "title": w.get(kCGWindowName, "") or "",
            "bounds": {
                "x": int(bounds.get("X", 0)),
                "y": int(bounds.get("Y", 0)),
                "width": bw,
                "height": bh,
            },
        })
    return out


def list_running_apps() -> list[dict[str, str]]:
    """List running applications with bundleId and displayName."""
    from AppKit import NSWorkspace
    apps = []
    seen = set()
    for app in NSWorkspace.sharedWorkspace().runningApplications() or []:
        bid = app.bundleIdentifier()
        if not bid or bid in seen:
            continue
        seen.add(bid)
        name = app.localizedName() or bid
        apps.append({"bundleId": str(bid), "displayName": str(name)})
    return sorted(apps, key=lambda a: a["displayName"].lower())


def frontmost_app() -> dict[str, str]:
    """Get the currently frontmost application."""
    from AppKit import NSWorkspace
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    if not app or not app.bundleIdentifier():
        return {}
    return {
        "bundleId": str(app.bundleIdentifier()),
        "displayName": str(app.localizedName() or app.bundleIdentifier()),
    }


def activate_app(name_or_bundle: str) -> None:
    """Bring an app to the foreground by display name or bundle ID."""
    _run_osascript(f'tell application "{name_or_bundle}" to activate')


def open_app(name_or_bundle: str) -> None:
    """Open an application by display name or bundle ID."""
    _run_osascript(f'tell application "{name_or_bundle}" to activate')


def quit_app(name_or_bundle: str) -> None:
    """Quit an application."""
    _run_osascript(f'tell application "{name_or_bundle}" to quit')


def app_under_point(x: int, y: int) -> dict[str, str]:
    """Get the application at screen coordinates (x, y)."""
    from Quartz import CGRectMake, CGRectContainsPoint, CGPointMake
    point = CGPointMake(x, y)
    running_by_name = {}
    from AppKit import NSWorkspace
    for app in NSWorkspace.sharedWorkspace().runningApplications() or []:
        if app.bundleIdentifier():
            running_by_name[str(app.localizedName() or app.bundleIdentifier())] = str(app.bundleIdentifier())
    for window in list_windows():
        b = window["bounds"]
        rect = ((b["x"], b["y"]), (b["width"], b["height"]))
        if CGRectContainsPoint(rect, point):
            owner = window["ownerName"]
            bid = running_by_name.get(owner)
            if bid:
                return {"bundleId": bid, "displayName": owner}
    return frontmost_app()


# ── Permissions ────────────────────────────────────────────────────────────────

def check_permissions() -> dict[str, Any]:
    """Check Accessibility and Screen Recording permissions."""
    accessibility = True
    try:
        _run_osascript('tell application "System Events" to get name of first process')
    except Exception:
        accessibility = False

    screen_recording = True
    try:
        screenshot_image()
    except Exception:
        screen_recording = False

    return {
        "accessibility": accessibility,
        "screenRecording": screen_recording,
    }


# ── Utility ────────────────────────────────────────────────────────────────────

def wait(seconds: float) -> None:
    """Wait for a number of seconds."""
    time.sleep(seconds)


# ── CLI Mode (for direct subprocess calls) ─────────────────────────────────────

def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="macOS Desktop Control")
    parser.add_argument("command", help="Command to execute")
    parser.add_argument("--payload", default="{}", help="JSON payload")
    args = parser.parse_args()

    payload = json.loads(args.payload)

    def _out(data: Any) -> None:
        sys.stdout.write(json.dumps(data, ensure_ascii=False, default=str) + "\n")
        sys.stdout.flush()

    try:
        cmd = args.command

        if cmd == "screenshot":
            resize = None
            if payload.get("targetWidth") and payload.get("targetHeight"):
                resize = (int(payload["targetWidth"]), int(payload["targetHeight"]))
            _out({"ok": True, "result": screenshot(payload.get("displayId"), resize)})

        elif cmd == "save_screenshot":
            path = screenshot_save(payload.get("path", "~/Desktop/screenshot.png"))
            _out({"ok": True, "result": {"path": path}})

        elif cmd == "capture_region":
            _out({"ok": True, "result": capture_region(
                int(payload["x"]), int(payload["y"]),
                int(payload["width"]), int(payload["height"]),
            )})

        elif cmd == "click":
            click(int(payload["x"]), int(payload["y"]),
                  payload.get("button", "left"), int(payload.get("count", 1)),
                  payload.get("modifiers"))
            _out({"ok": True})

        elif cmd == "drag":
            drag(int(payload["from"]["x"]), int(payload["from"]["y"]),
                 int(payload["to"]["x"]), int(payload["to"]["y"]))
            _out({"ok": True})

        elif cmd == "move_mouse":
            move_mouse(int(payload["x"]), int(payload["y"]))
            _out({"ok": True})

        elif cmd == "scroll":
            if payload.get("direction") in ("up", "down"):
                clicks = int(payload.get("amount", 5))
                if payload["direction"] == "down":
                    clicks = -clicks
                pyautogui.scroll(clicks)
            _out({"ok": True})

        elif cmd == "cursor_position":
            _out({"ok": True, "result": cursor_position()})

        elif cmd == "type":
            text = str(payload.get("text", ""))
            if payload.get("use_paste"):
                paste_text(text)
            else:
                type_text(text)
            _out({"ok": True})

        elif cmd == "key":
            key_action(str(payload["keySequence"]), int(payload.get("repeat", 1)))
            _out({"ok": True})

        elif cmd == "hold_key":
            hold_keys(payload.get("keyNames", []), int(payload.get("durationMs", 0)))
            _out({"ok": True})

        elif cmd == "read_clipboard":
            _out({"ok": True, "result": get_clipboard()})

        elif cmd == "write_clipboard":
            set_clipboard(str(payload.get("text", "")))
            _out({"ok": True})

        elif cmd == "list_windows":
            _out({"ok": True, "result": list_windows()})

        elif cmd == "list_running_apps":
            _out({"ok": True, "result": list_running_apps()})

        elif cmd == "frontmost_app":
            _out({"ok": True, "result": frontmost_app()})

        elif cmd == "activate_app":
            activate_app(str(payload.get("app", "")))
            _out({"ok": True})

        elif cmd == "open_app":
            open_app(str(payload.get("app", "")))
            _out({"ok": True})

        elif cmd == "quit_app":
            quit_app(str(payload.get("app", "")))
            _out({"ok": True})

        elif cmd == "list_displays":
            _out({"ok": True, "result": list_displays()})

        elif cmd == "check_permissions":
            _out({"ok": True, "result": check_permissions()})

        elif cmd == "app_under_point":
            _out({"ok": True, "result": app_under_point(int(payload["x"]), int(payload["y"]))})

        elif cmd == "wait":
            wait(float(payload.get("seconds", 1)))
            _out({"ok": True})

        else:
            _out({"ok": False, "error": f"Unknown command: {cmd}"})
            return 2

    except Exception as exc:
        _out({"ok": False, "error": str(exc)})
        return 1

    return 0


def key_action(sequence: str, repeat: int = 1) -> None:
    """Execute a key sequence like 'cmd+s' or 'shift+tab'."""
    parts = [_normalize_key(p) for p in sequence.split("+") if p.strip()]
    for _ in range(max(1, repeat)):
        if len(parts) == 1:
            pyautogui.press(parts[0])
        else:
            pyautogui.hotkey(*parts, interval=0.02)
        time.sleep(0.01)


if __name__ == "__main__":
    raise SystemExit(main())
