#!/usr/bin/env python3
"""GTA VI Discord presence bridge.

Watches the desktop for a GTA VI runtime window and pushes a Rich Presence
card over Discord's local IPC pipe. Standard library only: no injection, no
game modification, no network access.

Run with --help for the flags, or use presence.cmd for the service commands.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import logging.handlers
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import detect
import rpc


def _base_dir(frozen: bool, executable: str, module_file: str) -> Path:
    """The folder the bridge treats as its own: next to the exe when frozen, else next to this file."""
    return Path(executable if frozen else module_file).resolve().parent


HERE = _base_dir(getattr(sys, "frozen", False), sys.executable, __file__)
APP_NAME = "Grand Theft Auto VI"
MUTEX_NAME = r"Global\gta6-presence-bridge"
STATE_PATH = HERE / "logs" / "state.json"
STOP_PATH = HERE / "logs" / "stop.flag"
PRETEND_SECONDS = 60.0
ERROR_ALREADY_EXISTS = 183
STOP_TIMEOUT_SECONDS = 12.0
KILL_WAIT_SECONDS = 3.0
SEND_BACKOFF_CAP_SECONDS = 60.0
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259

CONFIG_DEFAULTS: dict[str, Any] = {
    "client_id": "1445160676522856458",
    # "official": Discord's own game record carries the name, so a fresh unzip shows a card with
    # no application of your own. "own" needs a client id you created and uploaded art.
    "profile": "official",
    "activity": {
        "details": "Story Mode",
        "state": None,
        "large_image": "gta6",
        "large_text": "Grand Theft Auto VI",
    },
    "detection": {
        "window_class": list(detect.DETECTION_DEFAULTS["window_class"]),
        "exe_allow": list(detect.DETECTION_DEFAULTS["exe_allow"]),
        "exe_deny": list(detect.DETECTION_DEFAULTS["exe_deny"]),
        "caption_regex": None,
        "min_width": 640,
        "min_height": 360,
        "poll_seconds": 2.0,
    },
    "rpc": {"pipe_name": None, "keepalive_seconds": 15},
    "log": {"path": "logs/bridge.log", "max_bytes": 1_048_576, "keep": 3},
}


class ConfigError(Exception):
    """The config file is missing, unreadable or has an unusable value."""


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(path: Path) -> dict:
    """Read config.json over the built-in defaults; never mutate the file."""
    data: dict = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"cannot read {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"{path}: the top level must be a JSON object")
    cfg = _deep_merge(CONFIG_DEFAULTS, data)
    for section in ("detection", "rpc", "activity", "log"):
        value = cfg.get(section)
        if value is not None and not isinstance(value, dict):
            raise ConfigError(f"{section} must be a JSON object")
    client_id = str(cfg.get("client_id") or "").strip()
    if not client_id:
        raise ConfigError("client_id is empty (copy the Application ID from the Discord developer portal)")
    cfg["client_id"] = client_id
    profile = str(cfg.get("profile") or "own").lower()
    if profile not in ("own", "official"):
        raise ConfigError("profile must be 'own' or 'official'")
    cfg["profile"] = profile
    detection = cfg.setdefault("detection", {})
    try:
        detection["poll_seconds"] = max(0.25, float(detection.get("poll_seconds") or 2.0))
    except (TypeError, ValueError) as exc:
        raise ConfigError("detection.poll_seconds must be a number") from exc
    rpc_cfg = cfg.setdefault("rpc", {})
    try:
        rpc_cfg["keepalive_seconds"] = max(1.0, float(rpc_cfg.get("keepalive_seconds") or 15))
    except (TypeError, ValueError) as exc:
        raise ConfigError("rpc.keepalive_seconds must be a number") from exc
    return cfg


def clean_text(value: Any, minimum: int, maximum: int) -> str | None:
    """Discord text rule: omit below the minimum, hard-truncate above the maximum."""
    if value is None:
        return None
    text = str(value).strip()
    if len(text) < minimum:
        return None
    return text[:maximum]


def build_activity(cfg: dict, started_ms: int | None, assets_disabled: bool = False) -> dict:
    """The SET_ACTIVITY activity object for the configured profile."""
    profile = str(cfg.get("profile") or "own").lower()
    activity_cfg = cfg.get("activity") or {}
    activity: dict[str, Any] = {"type": 0}
    if profile == "own":
        override = clean_text(activity_cfg.get("name"), 2, 128) if isinstance(activity_cfg, dict) else None
        activity["name"] = override or APP_NAME
    details = clean_text(activity_cfg.get("details"), 2, 128)
    state = clean_text(activity_cfg.get("state"), 2, 128)
    if details:
        activity["details"] = details
    if state:
        activity["state"] = state
    if started_ms:
        activity["timestamps"] = {"start": int(started_ms)}
    large_image = str(activity_cfg.get("large_image") or "").strip()
    large_text = clean_text(activity_cfg.get("large_text"), 1, 128)
    if profile == "own" and large_image and not assets_disabled:
        assets = {"large_image": large_image}
        if large_text:
            assets["large_text"] = large_text
        activity["assets"] = assets
    activity["status_display_type"] = 0
    return activity


class DryRunRPC:
    """Stands in for DiscordRPC: prints each frame instead of writing to a pipe."""

    def __init__(self) -> None:
        self.pipe_name = "dry-run"
        self.pipe_index = None
        self.connected = True
        self.frames: list[dict] = []

    def connect(self) -> str:
        return "dry-run"

    def handshake(self) -> dict:
        return {"dry-run": True}

    def set_activity(self, pid: int, activity: dict | None) -> str:
        nonce = str(uuid.uuid4())
        frame = {"cmd": "SET_ACTIVITY", "args": {"pid": pid, "activity": activity}, "nonce": nonce}
        self.frames.append(frame)
        print(json.dumps(frame, ensure_ascii=False), flush=True)
        return nonce

    def wait_for_nonce(self, nonce: str, timeout: float) -> dict:
        return {}

    def poll(self, timeout: float = 0.0) -> list:
        return []

    def close(self) -> None:
        self.connected = False

    def __enter__(self) -> "DryRunRPC":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


class SingleInstance:
    """Named-mutex guard so a second bridge exits instead of fighting the first."""

    def __init__(self, name: str = MUTEX_NAME) -> None:
        self.name = name
        self._handle: int | None = None
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
        self._kernel32.CreateMutexW.restype = ctypes.c_void_p
        self._kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
        self._kernel32.CloseHandle.restype = ctypes.c_bool

    def acquire(self) -> bool:
        """True when this process owns the mutex. Fails closed: no mutex, no bridge."""
        names = [self.name]
        if self.name.startswith("Global\\"):
            names.append("Local\\" + self.name[len("Global\\"):])
        failures: list[str] = []
        for name in names:
            handle = self._kernel32.CreateMutexW(None, False, name)
            if handle:
                self._handle = handle
                self.name = name
                return ctypes.get_last_error() != ERROR_ALREADY_EXISTS
            failures.append(f"{name} (error {ctypes.get_last_error()})")
        raise OSError(0, "cannot create the single-instance mutex: " + ", ".join(failures))

    def release(self) -> None:
        if self._handle:
            self._kernel32.CloseHandle(ctypes.c_void_p(self._handle))
            self._handle = None


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _read_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _process_has_exited(pid: int) -> bool:
    """True when the process is gone or finished (a handle held elsewhere can keep a dead pid openable)."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    kernel32.GetExitCodeProcess.restype = ctypes.c_bool
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return True
    try:
        code = ctypes.c_uint32(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value != STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _bridge_alive(state: dict) -> bool:
    """True only for the process that wrote this state: same pid and the same creation time.

    A state without pid_created_ms (old format) or with a different value is not the bridge:
    the pid may have been reused by another program after a crash.
    """
    recorded = state.get("pid_created_ms")
    if isinstance(recorded, bool) or not isinstance(recorded, int):
        return False
    try:
        pid = int(state.get("pid"))
    except (TypeError, ValueError):
        return False
    if detect.process_creation_ms(pid) != recorded:
        return False
    return not _process_has_exited(pid)


def _resolve_pipe(value: str | None) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    if text.startswith("\\\\") or text.startswith("discord-ipc-"):
        return text
    if text.isdigit():
        return f"discord-ipc-{int(text)}"
    return text


class Bridge:
    """Owns the poll loop, the Discord connection and the recorded state."""

    def __init__(
        self,
        cfg: dict,
        *,
        config_path: Path | None = None,
        dry_run: bool = False,
        once: bool = False,
        pretend: bool = False,
        pipe_name: str | None = None,
        state_path: Path | None = None,
        stop_path: Path | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.cfg = cfg
        self.config_path = config_path
        self.dry_run = dry_run
        self.once = once
        self.pretend = pretend
        self.pipe_override = _resolve_pipe(pipe_name)
        self.state_path = Path(state_path) if state_path else STATE_PATH
        self.stop_path = Path(stop_path) if stop_path else STOP_PATH
        self.log = logger or logging.getLogger("bridge")
        self.client: Any = None
        self.pipe: str | None = None
        self.pipe_index: int | None = None
        self.current_pid: int | None = None
        self.current_window: detect.WindowInfo | None = None
        self.activity_set = False
        self.assets_disabled = False
        self.last_send = 0.0
        self.last_ack: str | None = None
        self.last_error: str | None = None
        self.next_connect_at = 0.0
        self.backoff = rpc.Backoff()
        self.keepalive = float(cfg["rpc"].get("keepalive_seconds") or 15)
        self.send_backoff = rpc.Backoff(start=self.keepalive, cap=max(SEND_BACKOFF_CAP_SECONDS, self.keepalive))
        self.next_send_at = 0.0
        self.stop_requested = False
        self.stop_at: float | None = None
        self.started_at = _now_iso()
        self._last_state_blob: str | None = None
        self._last_state_running: bool | None = None
        self._logged_no_window = False
        self._announced_pid: int | None = None
        self._others_signature: tuple[int, ...] = ()
        self._pretend_window: detect.WindowInfo | None = None
        self._own_created_ms: int | None = detect.process_creation_ms(os.getpid())
        self._fallback_pid: int | None = None
        self._fallback_started_ms: int | None = None
        self._logged_state_errors: set[str] = set()
        self._logged_classes: set[str] = set()
        self._logged_hwnds: set[int] = set()
        self.poll = float(cfg["detection"].get("poll_seconds") or 2.0)

    # -- state -----------------------------------------------------------
    def _state_payload(self, running: bool) -> dict:
        window = self.current_window
        game = None
        if window is not None:
            game = {
                "hwnd": window.hwnd,
                "pid": window.pid,
                "exe": window.exe_name,
                "title": window.title,
                "width": window.width,
                "height": window.height,
                "started_ms": window.created_ms,
            }
        return {
            "running": running,
            "pid": os.getpid(),
            "pid_created_ms": self._own_created_ms,
            "started_at": self.started_at,
            "pipe": self.pipe,
            "pipe_index": self.pipe_index,
            "handshake": "dry-run" if self.dry_run else ("ok" if self.pipe else "none"),
            "last_ack": self.last_ack,
            "last_error": self.last_error,
            "pretend": self.pretend,
            "dry_run": self.dry_run,
            "game": game,
        }

    def write_state(self, running: bool) -> None:
        payload = self._state_payload(running)
        blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        if blob == self._last_state_blob and running == self._last_state_running:
            return
        payload["updated_at"] = _now_iso()
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
            os.replace(temporary, self.state_path)
        except OSError as exc:
            message = str(exc)
            if message not in self._logged_state_errors:
                self._logged_state_errors.add(message)
                self.log.warning("cannot write %s (--status may be stale): %s", self.state_path, message)
            return
        self._last_state_blob = blob
        self._last_state_running = running

    # -- connection ------------------------------------------------------
    def ensure_connection(self) -> bool:
        if self.client is not None and getattr(self.client, "connected", False):
            return True
        if self.dry_run:
            self.client = DryRunRPC()
            self.pipe = "dry-run"
            return True
        now = time.monotonic()
        if now < self.next_connect_at:
            return False
        client = rpc.DiscordRPC(self.cfg["client_id"], pipe_name=self.pipe_override)
        try:
            pipe = client.connect()
        except rpc.PipeUnavailable as exc:
            delay = self.backoff.next_delay()
            self.next_connect_at = now + delay
            self.log.info("Discord pipe unavailable (%s); next attempt in %.0f s", exc, delay)
            client.close()
            return False
        try:
            ready = client.handshake()
        except rpc.RpcError as exc:
            delay = self.backoff.next_delay()
            self.next_connect_at = now + delay
            self.last_error = f"handshake: {exc}"
            self.log.warning("handshake failed on %s: %s; next attempt in %.0f s", pipe, exc, delay)
            client.close()
            return False
        self.client = client
        self.pipe = pipe
        self.pipe_index = client.pipe_index
        self.next_connect_at = 0.0
        self.backoff.reset()
        user = str((ready.get("user") or {}).get("username") or "?")
        self.log.info("connected to %s; handshake ok (user %s)", pipe, user)
        self.write_state(True)
        return True

    def _drop_connection(self, reason: str) -> None:
        self.log.warning("connection lost: %s", reason)
        if self.client is not None:
            try:
                self.client.close()
            except Exception:
                pass
        self.client = None
        self.pipe = None
        self.pipe_index = None
        self.activity_set = False
        self.current_pid = None
        delay = self.backoff.next_delay()
        self.next_connect_at = time.monotonic() + delay
        self.log.info("reconnect in %.0f s", delay)

    def _transmit(self, pid: int, activity: dict) -> str:
        nonce = self.client.set_activity(pid, activity)
        self.client.wait_for_nonce(nonce, timeout=5.0)
        return nonce

    def _reject(self, exc: rpc.RemoteError) -> None:
        """A rejected frame: keep the card as it was and wait before the next attempt."""
        delay = self.send_backoff.next_delay()
        self.next_send_at = time.monotonic() + delay
        self.log.error("ERROR frame (verbatim): %s; next retry in %.0f s", json.dumps(exc.raw, ensure_ascii=False), delay)
        self.log.warning("presence kept: the card stays as it was, this frame was rejected")
        self.write_state(True)

    def _send_activity(self, pid: int, started_ms: int | None) -> bool:
        if not self.ensure_connection():
            return False
        if self.client is None:
            return False
        activity = build_activity(self.cfg, started_ms, assets_disabled=self.assets_disabled)
        try:
            nonce = self._transmit(pid, activity)
        except rpc.RemoteError as exc:
            self.last_error = f"ERROR {exc.code}: {exc.message}"
            if exc.mentions_asset and not self.assets_disabled:
                self.log.error("ERROR frame (verbatim): %s", json.dumps(exc.raw, ensure_ascii=False))
                self.assets_disabled = True
                self.log.warning("Discord rejected the asset; retrying once without the assets block")
                activity = build_activity(self.cfg, started_ms, assets_disabled=True)
                try:
                    nonce = self._transmit(pid, activity)
                except rpc.RemoteError as retry_exc:
                    self.last_error = f"ERROR {retry_exc.code}: {retry_exc.message}"
                    self._reject(retry_exc)
                    return False
                except rpc.RpcError as retry_exc:
                    self._drop_connection(str(retry_exc))
                    return False
            else:
                self._reject(exc)
                return False
        except rpc.RpcError as exc:
            self._drop_connection(str(exc))
            return False
        self.send_backoff.reset()
        self.next_send_at = 0.0
        self.current_pid = pid
        self.activity_set = True
        self.last_send = time.monotonic()
        self.last_ack = f"{_now_iso()} nonce={nonce[:8]}"
        self.last_error = None
        if self.dry_run:
            self.log.info("SET_ACTIVITY printed (dry run, pid=%s, nonce=%s)", pid, nonce[:8])
        else:
            self.log.info("SET_ACTIVITY acked (pid=%s, nonce=%s)", pid, nonce[:8])
        self.write_state(True)
        return True

    def _clear(self) -> None:
        if not self.activity_set:
            return
        client = self.client
        if client is None or not getattr(client, "connected", False):
            self.activity_set = False
            return
        pid = self.current_pid or os.getpid()
        if pid != os.getpid() and detect.process_creation_ms(pid) is None:
            pid = os.getpid()  # the game is gone: a dead pid can make the client reject the clear
        try:
            nonce = client.set_activity(pid, None)
            client.wait_for_nonce(nonce, timeout=3.0)
            self.log.info("activity cleared (activity: null, pid=%s)", pid)
        except rpc.RpcError as exc:
            self.log.warning("could not clear the activity: %s", exc)
        finally:
            self.activity_set = False

    # -- loop ------------------------------------------------------------
    def find_window(self) -> detect.WindowInfo | None:
        detection = self.cfg.get("detection") or {}
        if self.pretend:
            selection = detect.select_window(detect.collect_windows(visible_only=False), detection)
            if selection.window is not None:
                return selection.window
            if self._pretend_window is None:
                now_ms = int(time.time() * 1000)
                self._pretend_window = detect.WindowInfo(
                    hwnd=0,
                    class_name="pretend",
                    title="pretend-running",
                    pid=os.getpid(),
                    visible=True,
                    width=1280,
                    height=720,
                    exe_path=sys.executable,
                    exe_name=os.path.basename(sys.executable),
                    created_ms=now_ms,
                )
                self.log.info("pretend-running: no game window on screen, using this process (pid %s)", os.getpid())
            return self._pretend_window
        selection = detect.select_window(detect.collect_windows(visible_only=False), detection)
        if selection.window is None:
            self._log_game_like_unmatched(selection, detection)
            if not self._logged_no_window:
                counts: dict[str, int] = {}
                for _window, reason in selection.rejected:
                    key = reason.split("(")[0]
                    counts[key] = counts.get(key, 0) + 1
                self.log.info("no game window matched; %d windows scanned, rejections %s", len(selection.rejected), counts)
                self._logged_no_window = True
            return None
        self._logged_no_window = False
        if detect.match_reason(selection.window, detection) == "exe":
            self._log_exe_only_match(selection.window)
        signature = tuple(item.hwnd for item in selection.matched)
        if signature != self._others_signature:
            self._others_signature = signature
            for other in selection.matched[1:]:
                self.log.info("also matched, ignored because it is smaller: %s", detect.describe(other))
        return selection.window

    def _log_exe_only_match(self, window: detect.WindowInfo) -> None:
        """The card works, but on the weaker of the two signals: say so once per class."""
        if window.class_name in self._logged_classes:
            return
        self._logged_classes.add(window.class_name)
        self.log.info(
            "matched by exe only (%s); class %r is not in detection.window_class - add it and the match becomes exact",
            window.exe_name,
            window.class_name,
        )

    def _log_game_like_unmatched(self, selection: detect.Selection, detection: dict) -> None:
        """A window with a game title that matches neither signal: name what to add."""
        windows = [window for window, _reason in selection.rejected]
        for window in detect.game_like_unmatched(windows, detection):
            if window.hwnd in self._logged_hwnds:
                continue
            self._logged_hwnds.add(window.hwnd)
            self.log.warning(
                "unmatched game-like window: class %r exe %r %dx%d title %r - "
                "add the class to detection.window_class or the exe to detection.exe_allow",
                window.class_name,
                window.exe_name,
                window.width,
                window.height,
                window.title,
            )

    def _started_for(self, window: detect.WindowInfo) -> int:
        """Process start time; with none known, the first-seen time of this pid stays fixed."""
        if window.created_ms:
            self._fallback_pid = None
            return window.created_ms
        if self._fallback_pid != window.pid or self._fallback_started_ms is None:
            self._fallback_pid = window.pid
            self._fallback_started_ms = int(time.time() * 1000)
            self.log.warning(
                "process start time of pid %s is unknown; using the time it was first seen for the elapsed timer",
                window.pid,
            )
        return self._fallback_started_ms

    def step(self) -> None:
        if self.stop_path.exists():
            self.log.info("stop flag found (%s)", self.stop_path)
            self.stop_requested = True
            return
        window = self.find_window()
        self.current_window = window
        if window is None:
            if self.current_pid is not None:
                self.log.info("game window gone; clearing the card")
                self._clear()
                self.current_pid = None
                self.activity_set = False
            self.write_state(True)
            return
        started_ms = self._started_for(window)
        if self.current_pid != window.pid:
            if self._announced_pid != window.pid:
                self._announced_pid = window.pid
                self.next_send_at = 0.0
                self.send_backoff.reset()
                self.log.info("game window: %s", detect.describe(window))
            self.current_pid = None
            if time.monotonic() >= self.next_send_at:
                self._send_activity(window.pid, started_ms)
            self.write_state(True)
            return
        now = time.monotonic()
        if now - self.last_send >= self.keepalive and now >= self.next_send_at:
            self._send_activity(window.pid, started_ms)
        self.write_state(True)

    def _sleep(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while not self.stop_requested:
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            if self.stop_path.exists():
                self.stop_requested = True
                return
            time.sleep(min(0.2, remaining))

    def run(self) -> int:
        self.log.info(
            "bridge starting: pid=%s profile=%s dry_run=%s pretend=%s once=%s",
            os.getpid(),
            self.cfg.get("profile"),
            self.dry_run,
            self.pretend,
            self.once,
        )
        if self.pretend:
            self.stop_at = time.monotonic() + PRETEND_SECONDS
        try:
            if self.stop_path.exists():
                self.stop_path.unlink()
                self.log.warning("removed a stale stop flag left by an earlier run")
        except OSError:
            pass
        self.write_state(True)
        exit_code = 0
        try:
            while not self.stop_requested:
                try:
                    self.step()
                except Exception:  # a failed poll must never take the daemon down
                    self.log.exception("poll failed; retrying after the reconnect delay")
                    self._drop_connection("poll error")
                    if self.once:
                        exit_code = 1
                if self.once:
                    break
                if self.stop_at is not None and time.monotonic() >= self.stop_at:
                    self.log.info("pretend window (%.0f s) elapsed", PRETEND_SECONDS)
                    break
                self._sleep(self.poll)
        except KeyboardInterrupt:
            self.log.info("interrupted by the user")
        finally:
            self.shutdown()
        return exit_code

    def shutdown(self) -> None:
        try:
            if self.activity_set:
                self._clear()
        finally:
            if self.client is not None:
                try:
                    self.client.close()
                except Exception:
                    pass
                self.client = None
            try:
                if self.stop_path.exists():
                    self.stop_path.unlink()
            except OSError:
                pass
            self.current_window = None
            if not self.dry_run:  # no live pipe after exit: --status must not report a handshake
                self.pipe = None
                self.pipe_index = None
            self.write_state(False)
            self.log.info("bridge stopped")


def setup_logging(cfg: dict) -> logging.Logger:
    logger = logging.getLogger("bridge")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    log_cfg = cfg.get("log") or {}
    raw_path = Path(str(log_cfg.get("path") or "logs/bridge.log"))
    path = raw_path if raw_path.is_absolute() else HERE / raw_path
    path.parent.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    file_handler = logging.handlers.RotatingFileHandler(
        path,
        maxBytes=int(log_cfg.get("max_bytes") or 1_048_576),
        backupCount=int(log_cfg.get("keep") or 3),
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    if sys.stderr is not None:
        stream_handler = logging.StreamHandler(sys.stderr)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)
    return logger


def _configure_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def cmd_probe(config_path: Path) -> int:
    windows = detect.collect_windows(visible_only=True)
    for line in detect.probe_lines(windows):
        print(line)
    print(f"-- {len(windows)} visible window(s)")
    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        print(f"-- detection config not used: {exc}")
        return 0
    selection = detect.select_window(detect.collect_windows(visible_only=False), cfg["detection"])
    if selection.window is None:
        print("-- no window matches the detection config")
    else:
        reason = detect.match_reason(selection.window, cfg["detection"])
        print(f"-- selected ({reason}): " + detect.describe(selection.window))
    for window, reason in selection.rejected:
        if window.class_name in detect._as_list(cfg["detection"].get("window_class")):
            print(f"-- rejected ({reason}): {detect.describe(window)}")
    for window in detect.near_misses(windows, cfg["detection"]):
        print(
            f"-- exe-only match: class {window.class_name!r} exe={window.exe_name} "
            f"{window.width}x{window.height} hwnd={window.hwnd}"
        )
        print(f'   add "{window.class_name}" to detection.window_class and this match becomes exact')
    for window in detect.game_like_unmatched(windows, cfg["detection"]):
        print(
            f"-- unmatched game-like window: class {window.class_name!r} exe={window.exe_name} "
            f"{window.width}x{window.height} hwnd={window.hwnd} title={window.title!r}"
        )
        print("   add its class to detection.window_class, or its exe to detection.exe_allow")
    return 0


def cmd_status(state_path: Path = STATE_PATH) -> int:
    state = _read_state(state_path)
    if not state:
        print(f"bridge: never ran (no {state_path})")
        return 0
    running_flag = bool(state.get("running"))
    alive = _bridge_alive(state)
    if running_flag and alive:
        status = "running"
    elif running_flag:
        status = f"not running (state is stale: pid {state.get('pid')} now belongs to another process or is gone)"
    else:
        status = "not running"
    print(f"bridge: {status} (pid {state.get('pid')}, started {state.get('started_at')})")
    index = state.get("pipe_index")
    print(f"pipe: {state.get('pipe') or 'none'} (index {index if index is not None else '-'})")
    print(f"handshake: {state.get('handshake') or 'none'}")
    print(f"last ack: {state.get('last_ack') or 'none'}")
    print(f"last error: {state.get('last_error') or 'none'}")
    game = state.get("game")
    if game:
        print(
            "game: hwnd={hwnd} pid={pid} exe={exe} {width}x{height} title={title!r}".format(
                hwnd=game.get("hwnd"),
                pid=game.get("pid"),
                exe=game.get("exe"),
                width=game.get("width"),
                height=game.get("height"),
                title=game.get("title"),
            )
        )
    else:
        print("game: none detected")
    print(f"updated: {state.get('updated_at') or '-'}")
    return 0


def cmd_stop(state_path: Path = STATE_PATH, stop_path: Path = STOP_PATH) -> int:
    state = _read_state(state_path)
    if not state or not state.get("running") or not _bridge_alive(state):
        try:
            if stop_path.exists():
                stop_path.unlink()
        except OSError:
            pass
        print("bridge: not running")
        return 0
    stop_path.parent.mkdir(parents=True, exist_ok=True)
    stop_path.write_text(str(time.time()), encoding="utf-8")
    print(f"bridge: stop requested (pid {state.get('pid')})")
    deadline = time.monotonic() + STOP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        current = _read_state(state_path)
        if not current.get("running"):
            if state.get("last_ack"):
                print("bridge: stopped, card cleared")
            else:
                print("bridge: stopped (no activity had been set)")
            return 0
        if not _bridge_alive(state):
            print("bridge: process ended without updating its state")
            return 0
        time.sleep(0.25)
    pid = state.get("pid")
    if _bridge_alive(state):  # identity re-checked right before the kill
        print(f"bridge: no clean exit after {STOP_TIMEOUT_SECONDS:.0f} s, terminating pid {pid}")
        try:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, text=True, check=False)
        except OSError as exc:
            print(f"taskkill failed: {exc}")
        gone_by = time.monotonic() + KILL_WAIT_SECONDS
        while _bridge_alive(state) and time.monotonic() < gone_by:
            time.sleep(0.1)
    if _bridge_alive(state):
        return 1
    try:
        if stop_path.exists():
            stop_path.unlink()
    except OSError:
        pass
    return 0


def _install_signal_handlers(bridge: Bridge) -> None:
    def handler(_signum, _frame) -> None:
        bridge.stop_requested = True

    for name in ("SIGINT", "SIGBREAK", "SIGTERM"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    _configure_streams()
    parser = argparse.ArgumentParser(prog="bridge.py", description="GTA VI Discord presence bridge")
    parser.add_argument("--config", type=Path, default=HERE / "config.json", help="config file (default: config.json next to this script)")
    parser.add_argument("--probe", action="store_true", help="print every visible window and exit")
    parser.add_argument("--dry-run", action="store_true", help="print the payload instead of talking to Discord")
    parser.add_argument("--once", action="store_true", help="evaluate once, then exit")
    parser.add_argument("--pretend-running", action="store_true", help="behave as if the game were running (60 s)")
    parser.add_argument("--status", action="store_true", help="print the last recorded state and exit")
    parser.add_argument("--pipe-name", default=None, help="use this Discord pipe instead of scanning discord-ipc-0..9")
    parser.add_argument("--stop", action="store_true", help="ask a running bridge to clear the card and exit")
    args = parser.parse_args(argv)

    if args.probe:
        return cmd_probe(args.config)
    if args.status:
        return cmd_status()
    if args.stop:
        return cmd_stop()
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    logger = setup_logging(cfg)
    guard = SingleInstance()
    try:
        acquired = guard.acquire()
    except OSError as exc:
        print(f"bridge: {exc}", file=sys.stderr)
        logger.error("%s", exc)
        return 4
    if not acquired:
        print(f"bridge: already running (mutex {MUTEX_NAME})", file=sys.stderr)
        logger.info("second instance refused: mutex %s is held", MUTEX_NAME)
        return 3
    bridge = Bridge(
        cfg,
        config_path=args.config,
        dry_run=args.dry_run,
        once=args.once,
        pretend=args.pretend_running,
        pipe_name=args.pipe_name,
        logger=logger,
    )
    _install_signal_handlers(bridge)
    try:
        return bridge.run()
    finally:
        guard.release()


if __name__ == "__main__":
    raise SystemExit(main())
