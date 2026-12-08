"""GTA VI runtime window detection (Windows, standard library only).

A window is the game when its class matches detection.window_class **or** its
executable matches detection.exe_allow — the two signals are independent, and a
match on either one is enough. That is deliberate: forks rename the executable
(shipped builds here are larp.exe, victory.exe and OceanDrive.exe) and a copy
that is not in the default list must still work. The deny list wins over both,
so a launcher that reuses the game class is never selected. An install path is
never consulted.

Live observation (2026-12-08, larp-gimzzy-4.0.4): the running runtime exposes one
top-level window with class "sgaWindowClass" and the title
"Americas | larp 27 fps 36.6 ms/frame 12 draws/frame"; no window of class
"larp" existed. Both names are in the default class list. GAME_TITLE_HINT is
reporting only: it lets --probe point at a window whose class *and* exe name are
both unknown, and it can never select anything.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import fnmatch
import os
import re
import sys
from dataclasses import dataclass
from typing import Iterable, Sequence

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
FILETIME_EPOCH_DELTA_MS = 11_644_473_600_000  # 1601-01-01 -> 1970-01-01, milliseconds

# Reporting only: never used to select a window (see game_like_unmatched).
# Deliberately narrow: a browser tab called "GTA 6 patch notes" is not evidence of a game
# window, and a false hint line teaches users to edit the config for no reason.
GAME_TITLE_HINT = re.compile(r"(?i)\b(americas|grand theft auto)\b")

DETECTION_DEFAULTS = {
    "window_class": ["larp", "sgaWindowClass"],
    # Executable names of the builds measured on disk (EVIDENCE row 35): larp.exe in
    # the larp / larpcity / larp-gimzzy trees, victory.exe and OceanDrive.exe in the
    # oceandrive tree. A build outside this list is still found by its class.
    "exe_allow": ["larp*.exe", "victory.exe", "gimzzy*.exe", "oceandrive*.exe"],
    "exe_deny": ["larp-launcher.exe", "*-launcher.exe", "launcher*.exe"],
    "caption_regex": None,
    "min_width": 640,
    "min_height": 360,
}

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_DPI_ENABLED = [False]  # latched before the first GetWindowRect, so sizes are always real pixels
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

_user32.EnumWindows.argtypes = (_WNDENUMPROC, wt.LPARAM)
_user32.EnumWindows.restype = wt.BOOL
_user32.IsWindowVisible.argtypes = (wt.HWND,)
_user32.IsWindowVisible.restype = wt.BOOL
_user32.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
_user32.GetWindowRect.restype = wt.BOOL
_user32.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
_user32.GetClassNameW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetWindowTextLengthW.argtypes = (wt.HWND,)
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
_user32.GetWindowThreadProcessId.restype = wt.DWORD

_kernel32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.CloseHandle.argtypes = (wt.HANDLE,)
_kernel32.CloseHandle.restype = wt.BOOL
_kernel32.QueryFullProcessImageNameW.argtypes = (
    wt.HANDLE,
    wt.DWORD,
    wt.LPWSTR,
    ctypes.POINTER(wt.DWORD),
)
_kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
_kernel32.GetProcessTimes.argtypes = (
    wt.HANDLE,
    ctypes.POINTER(wt.FILETIME),
    ctypes.POINTER(wt.FILETIME),
    ctypes.POINTER(wt.FILETIME),
    ctypes.POINTER(wt.FILETIME),
)
_kernel32.GetProcessTimes.restype = wt.BOOL


@dataclass(frozen=True)
class WindowInfo:
    """One top-level window plus what we could learn about its owner."""

    hwnd: int
    class_name: str
    title: str
    pid: int
    visible: bool
    width: int
    height: int
    exe_path: str | None = None
    exe_name: str | None = None
    created_ms: int | None = None

    @property
    def area(self) -> int:
        return max(self.width, 0) * max(self.height, 0)


@dataclass
class Selection:
    """Result of evaluating every window against the detection config."""

    window: WindowInfo | None
    matched: list[WindowInfo]
    rejected: list[tuple[WindowInfo, str]]


def _read_text(getter, hwnd: int, size: int) -> str:
    buffer = ctypes.create_unicode_buffer(size)
    getter(hwnd, buffer, size)
    return buffer.value


def process_image_path(pid: int) -> str | None:
    """Full image path of a process, or None when it cannot be queried."""
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        size = wt.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        return buffer.value or None
    finally:
        _kernel32.CloseHandle(handle)


def process_creation_ms(pid: int) -> int | None:
    """Process start time as Unix epoch milliseconds (survives bridge restarts)."""
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        created = wt.FILETIME()
        exited = wt.FILETIME()
        kernel = wt.FILETIME()
        user = wt.FILETIME()
        if not _kernel32.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return None
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        return ticks // 10_000 - FILETIME_EPOCH_DELTA_MS
    finally:
        _kernel32.CloseHandle(handle)


def _read_window(hwnd: int, cache: dict[int, tuple[str | None, str | None, int | None]]) -> WindowInfo:
    pid = wt.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    rect = wt.RECT()
    _user32.GetWindowRect(hwnd, ctypes.byref(rect))
    if pid.value not in cache:
        path = process_image_path(pid.value)
        name = os.path.basename(path) if path else None
        cache[pid.value] = (path, name, process_creation_ms(pid.value))
    path, name, created = cache[pid.value]
    title_len = _user32.GetWindowTextLengthW(hwnd)
    return WindowInfo(
        hwnd=int(hwnd or 0),
        class_name=_read_text(_user32.GetClassNameW, hwnd, 256),
        title=_read_text(_user32.GetWindowTextW, hwnd, max(title_len, 0) + 1) if title_len else "",
        pid=int(pid.value),
        visible=bool(_user32.IsWindowVisible(hwnd)),
        width=max(rect.right - rect.left, 0),
        height=max(rect.bottom - rect.top, 0),
        exe_path=path,
        exe_name=name,
        created_ms=created,
    )


def _enable_dpi_awareness() -> None:
    """Report real pixels: without this a 1280x720 window measures 640x360 at 200% scaling."""
    if _DPI_ENABLED[0]:
        return
    _DPI_ENABLED[0] = True
    try:  # per-monitor v2, then system-aware; either is enough, both fail quietly if already set
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-2))
    except (AttributeError, OSError):
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def collect_windows(visible_only: bool = False) -> list[WindowInfo]:
    """Enumerate top-level windows. Never raises on a single unreadable window."""
    _enable_dpi_awareness()
    rows: list[WindowInfo] = []
    cache: dict[int, tuple[str | None, str | None, int | None]] = {}

    def callback(hwnd, _lparam):
        try:
            info = _read_window(hwnd, cache)
        except Exception:  # a window can vanish mid-enumeration
            return True
        if visible_only and not info.visible:
            return True
        rows.append(info)
        return True

    enum_proc = _WNDENUMPROC(callback)
    _user32.EnumWindows(enum_proc, 0)
    return rows


def _as_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return [str(item) for item in value]


def _class_matches(class_name: str, configured) -> bool:
    return class_name in _as_list(configured)


def _exe_matches(exe_name: str, patterns: Sequence[str]) -> bool:
    lowered = exe_name.lower()
    return any(fnmatch.fnmatchcase(lowered, pattern.lower()) for pattern in patterns)


def match_signals(window: WindowInfo, config: dict) -> tuple[bool, bool]:
    """The two independent ways to be the game: class matched, executable matched."""
    classes = config.get("window_class", DETECTION_DEFAULTS["window_class"])
    allow = _as_list(config.get("exe_allow", DETECTION_DEFAULTS["exe_allow"]))
    class_hit = _class_matches(window.class_name, classes)
    exe_hit = bool(window.exe_name) and _exe_matches(window.exe_name, allow)
    return class_hit, exe_hit


def match_reason(window: WindowInfo, config: dict) -> str | None:
    """Why a window matched: 'class+exe', 'class', 'exe'; None when it did not."""
    class_hit, exe_hit = match_signals(window, config)
    if class_hit and exe_hit:
        return "class+exe"
    if class_hit:
        return "class"
    if exe_hit:
        return "exe"
    return None


def evaluate(window: WindowInfo, config: dict) -> str | None:
    """Return None when the window is a match, else a short rejection reason.

    Class and executable are independent signals: a build that renames its exe
    still matches by class, and a build that registers a class the default list
    has never seen still matches by exe. Both have to be unknown before a window
    is rejected; the deny list is checked first and beats either signal.
    """
    if not window.visible:
        return "not_visible"
    min_width = int(config.get("min_width", DETECTION_DEFAULTS["min_width"]))
    min_height = int(config.get("min_height", DETECTION_DEFAULTS["min_height"]))
    if window.width < min_width or window.height < min_height:
        return f"too_small({window.width}x{window.height})"
    if not window.exe_name:
        return "exe_unknown"
    deny = _as_list(config.get("exe_deny", DETECTION_DEFAULTS["exe_deny"]))
    if _exe_matches(window.exe_name, deny):
        return "exe_denied"
    if match_reason(window, config) is None:
        return "class_and_exe"
    caption = config.get("caption_regex")
    if caption and not re.search(caption, window.title):
        return "caption_mismatch"
    return None


def select_window(windows: Iterable[WindowInfo], config: dict) -> Selection:
    """Pick the largest matching window; report the rest with their reason."""
    matched: list[WindowInfo] = []
    rejected: list[tuple[WindowInfo, str]] = []
    for window in windows:
        reason = evaluate(window, config)
        if reason is None:
            matched.append(window)
        else:
            rejected.append((window, reason))
    matched.sort(key=lambda item: (-item.area, item.hwnd))
    return Selection(window=matched[0] if matched else None, matched=matched, rejected=rejected)


def game_like_unmatched(windows: Iterable[WindowInfo], config: dict) -> list[WindowInfo]:
    """Game-looking windows that match neither signal — the build changed both names.

    Reporting only: this function can never make a window selectable. It is what
    --probe and the bridge log use to say "this looks like the game; add its class
    or its exe to the config".
    """
    min_width = int(config.get("min_width", DETECTION_DEFAULTS["min_width"]))
    min_height = int(config.get("min_height", DETECTION_DEFAULTS["min_height"]))
    deny = _as_list(config.get("exe_deny", DETECTION_DEFAULTS["exe_deny"]))
    found = []
    for window in windows:
        if not window.visible or not window.exe_name:
            continue
        if window.width < min_width or window.height < min_height:
            continue
        if _exe_matches(window.exe_name, deny):
            continue
        if match_reason(window, config) is not None:
            continue
        if not GAME_TITLE_HINT.search(window.title):
            continue
        found.append(window)
    found.sort(key=lambda item: (-item.area, item.hwnd))
    return found


def near_misses(windows: Iterable[WindowInfo], config: dict) -> list[WindowInfo]:
    """Allowed-exe windows whose class is not listed (report only).

    These windows are *selected* by the exe signal; the probe prints them so the
    class can be added to detection.window_class and the match becomes exact.
    """
    classes = _as_list(config.get("window_class", DETECTION_DEFAULTS["window_class"]))
    allow = _as_list(config.get("exe_allow", DETECTION_DEFAULTS["exe_allow"]))
    deny = _as_list(config.get("exe_deny", DETECTION_DEFAULTS["exe_deny"]))
    min_width = int(config.get("min_width", DETECTION_DEFAULTS["min_width"]))
    min_height = int(config.get("min_height", DETECTION_DEFAULTS["min_height"]))
    found = [
        window
        for window in windows
        if window.visible
        and window.class_name not in classes
        and window.exe_name
        and window.width >= min_width
        and window.height >= min_height
        and not _exe_matches(window.exe_name, deny)
        and _exe_matches(window.exe_name, allow)
    ]
    found.sort(key=lambda item: (-item.area, item.hwnd))
    return found


def describe(window: WindowInfo) -> str:
    """One-line log form for a window."""
    return (
        f"hwnd={window.hwnd} class={window.class_name!r} pid={window.pid} "
        f'exe="{window.exe_name or "?"}" {window.width}x{window.height} '
        f"title={window.title!r}"
    )


def probe_lines(windows: Sequence[WindowInfo]) -> list[str]:
    """hwnd | class | pid | exe path | WxH | title for every visible window."""
    lines = []
    for window in windows:
        lines.append(
            " | ".join(
                (
                    str(window.hwnd),
                    window.class_name or "-",
                    str(window.pid),
                    window.exe_path or "-",
                    f"{window.width}x{window.height}",
                    window.title,
                )
            )
        )
    return lines


def _configure_streams() -> None:
    """Make console output survive titles that are not in the console code page."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main(argv: Sequence[str] | None = None) -> int:
    _configure_streams()
    parser = argparse.ArgumentParser(description="Dump the top-level windows on this desktop.")
    parser.add_argument("--probe", action="store_true", help="print every visible window (default action)")
    parser.add_argument("--all", action="store_true", help="include hidden windows")
    args = parser.parse_args(argv)
    windows = collect_windows(visible_only=not args.all)
    for line in probe_lines(windows):
        print(line)
    print(f"-- {len(windows)} window(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
