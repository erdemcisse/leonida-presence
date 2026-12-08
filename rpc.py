"""Discord local Rich Presence client over Windows named pipes (standard library only).

Frames on the pipe are: little-endian int32 opcode, little-endian int32 payload length,
UTF-8 JSON body.  No NUL terminator, compact JSON (no spaces).

Public contract consumed by bridge.py:

* PIPE_DIR, PIPE_NAMES and the five opcodes,
* Frame, encode_frame, decode_frame, decode_header,
* RpcError / PipeUnavailable / HandshakeRejected / RemoteError,
* Backoff,
* DiscordRPC.

Only the transport is Windows-specific and every Windows call happens inside a function,
so this module imports on any platform.  The pipe is opened with CreateFileW and switched
to PIPE_READMODE_BYTE so that a message-mode server still streams bytes; when the ctypes
path is unavailable the module falls back to open(path, "r+b", buffering=0).  There is no
background thread and no keepalive timer in here - the caller drives poll() and decides
when to re-send the presence.
"""

from __future__ import annotations

import json
import os
import struct
import threading
import time
import uuid
from dataclasses import dataclass

__all__ = [
    "PIPE_DIR",
    "PIPE_NAMES",
    "OP_HANDSHAKE",
    "OP_FRAME",
    "OP_CLOSE",
    "OP_PING",
    "OP_PONG",
    "Frame",
    "encode_frame",
    "decode_frame",
    "decode_header",
    "RpcError",
    "PipeUnavailable",
    "HandshakeRejected",
    "RemoteError",
    "Backoff",
    "DiscordRPC",
]

PIPE_DIR = "\\\\.\\pipe\\"
PIPE_NAMES = ["discord-ipc-%d" % index for index in range(10)]

OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2
OP_PING = 3
OP_PONG = 4

_HEADER = struct.Struct("<ii")
_HEADER_SIZE = _HEADER.size
_MAX_PAYLOAD = 16 * 1024 * 1024
_READ_CHUNK = 65536
_POLL_INTERVAL = 0.01
_HANDSHAKE_SLICE = 0.1
_NONCE_SLICE = 0.1

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_OPEN_EXISTING = 3
_PIPE_READMODE_BYTE = 0x00000000
_ERROR_PIPE_BUSY = 231


# --------------------------------------------------------------------------- errors


class RpcError(Exception):
    """Base class for every failure raised by this module."""


class PipeUnavailable(RpcError):
    """No Discord IPC pipe could be opened.

    The attempted attribute holds every pipe path that was tried, in order.
    """

    def __init__(self, attempted):
        self.attempted = [str(path) for path in attempted]
        if self.attempted:
            message = "no Discord IPC pipe available; tried %d: %s" % (
                len(self.attempted),
                ", ".join(self.attempted),
            )
        else:
            message = "no Discord IPC pipe available"
        super().__init__(message)


class HandshakeRejected(RpcError):
    """The handshake ended in an ERROR frame, a closed pipe or a timeout."""


class RemoteError(RpcError):
    """Discord answered a frame with evt == "ERROR".

    code is kept as received (int or str), message is always a str and raw is the frame
    payload, so a caller can surface the rejected field verbatim.
    """

    def __init__(self, data=None, message=None):
        if isinstance(data, dict):
            self.raw = dict(data)
        else:
            self.raw = {}
            if message is None and data is not None:
                message = str(data)
        detail = self.raw.get("data")
        if not isinstance(detail, dict):
            detail = self.raw
        self.code = detail.get("code")
        text = message if message is not None else detail.get("message")
        self.message = "" if text is None else str(text)
        shown = self.message or "unknown error"
        super().__init__("Discord error %r: %s" % (self.code, shown))

    @property
    def mentions_asset(self):
        """True when the error names an asset or an invalid image."""
        haystack = ("%s %s" % (self.message, "" if self.code is None else self.code)).lower()
        return any(token in haystack for token in ("asset", "image", "large_image", "invalid"))


# -------------------------------------------------------------------------- framing


@dataclass
class Frame:
    """One decoded frame: opcode, JSON payload (normally a dict) and the exact bytes."""

    op: int
    data: object
    raw: bytes


def encode_frame(op, payload):
    """Encode one frame; payload=None becomes b"{}"."""
    body = json.dumps({} if payload is None else payload, separators=(",", ":")).encode("utf-8")
    return _HEADER.pack(int(op), len(body)) + body


def decode_header(buf):
    """Return (opcode, payload_length) from the first 8 bytes of a frame."""
    if len(buf) < _HEADER_SIZE:
        raise ValueError("need 8 bytes for a frame header, got %d" % len(buf))
    op, length = _HEADER.unpack_from(buf, 0)
    if length < 0:
        raise ValueError("frame payload length is negative (%d)" % length)
    return op, length


def decode_frame(buf):
    """Decode one complete frame; raise ValueError on a short or malformed buffer."""
    op, length = decode_header(buf)
    end = _HEADER_SIZE + length
    if len(buf) < end:
        raise ValueError("frame is truncated: need %d bytes, have %d" % (end, len(buf)))
    raw = bytes(buf[:end])
    body = raw[_HEADER_SIZE:]
    if not body:
        return Frame(op, None, raw)
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("frame payload is not valid UTF-8 JSON: %s" % exc) from exc
    return Frame(op, data, raw)


# ------------------------------------------------------------------------- schedule


class Backoff:
    """Reconnect schedule: 2 s, 4 s, 8 s, 16 s, 32 s, 60 s, 60 s, ..."""

    def __init__(self, start=2.0, cap=60.0, factor=2.0):
        self.start = float(start)
        self.cap = float(cap)
        self.factor = float(factor)
        self._next = self.start

    def next_delay(self):
        delay = min(self._next, self.cap)
        self._next = min(self._next * self.factor, self.cap)
        return delay

    def reset(self):
        self._next = self.start

    def __repr__(self):
        return "Backoff(start=%r, cap=%r, factor=%r, next=%r)" % (
            self.start,
            self.cap,
            self.factor,
            self._next,
        )


# ------------------------------------------------------------------- win32 bindings


class _Win32Api:
    """Win32 prototypes, built once on first use (never at import time)."""

    def __init__(self, ctypes_module):
        import msvcrt
        from ctypes import wintypes

        ctypes = ctypes_module
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        self.ctypes = ctypes
        self.wintypes = wintypes
        self.msvcrt = msvcrt

        self.create_file = kernel32.CreateFileW
        self.create_file.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        self.create_file.restype = wintypes.HANDLE

        self.set_named_pipe_handle_state = kernel32.SetNamedPipeHandleState
        self.set_named_pipe_handle_state.argtypes = [
            wintypes.HANDLE,
            wintypes.LPDWORD,
            wintypes.LPDWORD,
            wintypes.LPDWORD,
        ]
        self.set_named_pipe_handle_state.restype = wintypes.BOOL

        self.peek_named_pipe = kernel32.PeekNamedPipe
        self.peek_named_pipe.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.LPDWORD,
            wintypes.LPDWORD,
            wintypes.LPDWORD,
        ]
        self.peek_named_pipe.restype = wintypes.BOOL

        self.wait_named_pipe = kernel32.WaitNamedPipeW
        self.wait_named_pipe.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        self.wait_named_pipe.restype = wintypes.BOOL

        self.close_handle = kernel32.CloseHandle
        self.close_handle.argtypes = [wintypes.HANDLE]
        self.close_handle.restype = wintypes.BOOL

        self.invalid_handle = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1


_K32_LOCK = threading.Lock()
_K32_STATE = {"built": False, "api": None}


def _kernel32():
    """Return the Win32 API table, or None when this host cannot provide it."""
    if _K32_STATE["built"]:
        return _K32_STATE["api"]
    with _K32_LOCK:
        if _K32_STATE["built"]:
            return _K32_STATE["api"]
        api = None
        try:
            import ctypes

            if getattr(ctypes, "WinDLL", None) is not None and hasattr(ctypes, "windll"):
                api = _Win32Api(ctypes)
        except Exception:  # any import or prototype problem degrades to the builtin open()
            api = None
        _K32_STATE["api"] = api
        _K32_STATE["built"] = True
        return api


def _last_error(api):
    try:
        return int(api.ctypes.get_last_error())
    except Exception:
        return 0


def _handle_ok(api, handle):
    if not handle:
        return False
    value = handle if isinstance(handle, int) else getattr(handle, "value", 0)
    value = int(value or 0)
    if not value:
        return False
    return (value & api.invalid_handle) != api.invalid_handle


def resolve_pipe_path(name):
    """Turn "discord-ipc-3" into its full path and pass a full path through."""
    text = str(name).strip()
    if not text:
        return PIPE_DIR
    if text.lower().startswith(PIPE_DIR.lower()):
        return text
    if text.startswith(PIPE_DIR[:2]) or text.startswith("//"):
        return text
    return PIPE_DIR + text


# --------------------------------------------------------------------------- client


class DiscordRPC:
    """One connection to a Discord IPC pipe.

    The caller owns the lifecycle: connect() -> handshake() -> send()/set_activity()
    -> poll()/wait_for_nonce() -> close().
    """

    def __init__(self, client_id, pipe_name=None, timeout=2.0):
        self.client_id = str(client_id)
        self.timeout = float(timeout)
        self.pipe_name = None
        self.pipe_index = None
        self.last_error = None
        self._requested = pipe_name if pipe_name else None
        self._file = None
        self._handle = None
        self._buffer = b""
        self._connected = False
        self._ready = None

    # -- properties ------------------------------------------------------

    @property
    def connected(self):
        return bool(self._connected and self._file is not None)

    def __repr__(self):
        return "DiscordRPC(client_id=%r, pipe=%r, index=%r, connected=%r)" % (
            self.client_id,
            self.pipe_name,
            self.pipe_index,
            self.connected,
        )

    # -- lifecycle -------------------------------------------------------

    def connect(self):
        """Open the first usable pipe and return its full path."""
        self.close()
        self.pipe_name = None
        self.pipe_index = None
        candidates, scanned = self._candidates()
        attempted = []
        for index, path in candidates:
            attempted.append(path)
            try:
                self._open_pipe(path)
            except OSError as exc:
                self.last_error = "%s: %s" % (path, exc)
                continue
            self.pipe_name = path
            self.pipe_index = index if scanned else None
            self._connected = True
            self.last_error = None
            return path
        raise PipeUnavailable(attempted)

    def close(self):
        """Close the transport.  Safe to call twice."""
        self._connected = False
        self._buffer = b""
        self._handle = None
        stream, self._file = self._file, None
        if stream is not None:
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()
        return False

    # -- protocol --------------------------------------------------------

    def handshake(self):
        """Send the opcode 0 handshake and return the READY payload data dict."""
        if not self.connected:
            raise RpcError("handshake() needs an open pipe; call connect() first")
        self._write(encode_frame(OP_HANDSHAKE, {"v": 1, "client_id": self.client_id}))
        deadline = time.monotonic() + float(self.timeout)
        while True:
            remaining = deadline - time.monotonic()
            for frame in self.poll(0.0 if remaining <= 0 else min(remaining, _HANDSHAKE_SLICE)):
                if frame.op == OP_CLOSE:
                    raise HandshakeRejected("Discord closed the pipe during the handshake")
                if frame.op != OP_FRAME:
                    continue
                data = frame.data if isinstance(frame.data, dict) else {}
                event = data.get("evt")
                if event == "READY":
                    self._ready = data
                    payload = data.get("data")
                    return payload if isinstance(payload, dict) else {}
                if event == "ERROR":
                    raise HandshakeRejected(
                        "handshake rejected: code=%r message=%r"
                        % (data.get("code"), data.get("message"))
                    )
            if time.monotonic() >= deadline:
                raise HandshakeRejected(
                    "handshake timed out after %.1f s waiting for READY" % float(self.timeout)
                )

    def send(self, cmd, args):
        """Send one opcode 1 frame and return its nonce."""
        nonce = str(uuid.uuid4())
        payload = {"cmd": cmd, "args": {} if args is None else args, "nonce": nonce}
        self._write(encode_frame(OP_FRAME, payload))
        return nonce

    def set_activity(self, pid, activity):
        """SET_ACTIVITY for the game pid; activity=None clears the card."""
        return self.send("SET_ACTIVITY", {"pid": int(pid), "activity": activity})

    def poll(self, timeout=0.0):
        """Collect frames that are already on the wire; never block past timeout.

        PING frames are answered with a PONG carrying the same payload and are not
        returned.  A closed or broken pipe marks the connection dead and returns the
        frames collected so far (usually none) instead of raising.
        """
        frames = []
        if not self.connected:
            return frames
        deadline = time.monotonic() + max(0.0, float(timeout))
        answered_ping = False
        while True:
            alive = self._absorb()
            for frame in self._drain_frames():
                if frame.op == OP_PING:
                    answered_ping = True
                    self._send_pong(frame)
                    continue
                frames.append(frame)
                if frame.op == OP_CLOSE:
                    self._mark_dead("Discord sent CLOSE")
            if frames or not alive:
                break
            if answered_ping and not self._buffer:
                break
            now = time.monotonic()
            if now >= deadline:
                break
            time.sleep(min(_POLL_INTERVAL, deadline - now))
        return frames

    def wait_for_nonce(self, nonce, timeout):
        """Return the data dict of the frame carrying nonce.

        Raises RemoteError when Discord answers with evt == "ERROR" and RpcError on a
        timeout or when the pipe closes first.
        """
        if not self.connected:
            raise RpcError("cannot wait for nonce %s: the IPC pipe is not connected" % nonce)
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            remaining = deadline - time.monotonic()
            for frame in self.poll(0.0 if remaining <= 0 else min(remaining, _NONCE_SLICE)):
                if frame.op == OP_CLOSE:
                    raise RpcError("Discord closed the pipe while waiting for nonce %s" % nonce)
                if frame.op != OP_FRAME:
                    continue
                data = frame.data if isinstance(frame.data, dict) else {}
                matches = data.get("nonce") == nonce
                if data.get("evt") == "ERROR" and (matches or not data.get("nonce")):
                    raise RemoteError(data)
                if matches:
                    return data
            if not self.connected:
                raise RpcError(
                    "connection lost while waiting for nonce %s (%s)"
                    % (nonce, self.last_error or "pipe closed")
                )
            if time.monotonic() >= deadline:
                raise RpcError(
                    "timed out after %.1f s waiting for nonce %s" % (float(timeout), nonce)
                )

    # -- transport -------------------------------------------------------

    def _candidates(self):
        if self._requested is None:
            return [(index, PIPE_DIR + name) for index, name in enumerate(PIPE_NAMES)], True
        return [(None, resolve_pipe_path(self._requested))], False

    def _open_pipe(self, path):
        api = _kernel32()
        first_error = None
        if api is not None:
            try:
                self._open_win32(api, path)
                return
            except OSError as exc:
                first_error = exc
        try:
            stream = open(path, "r+b", buffering=0)
        except OSError as exc:
            if first_error is not None:
                raise OSError(
                    "CreateFileW failed (%s) and builtin open failed (%s)" % (first_error, exc)
                ) from exc
            raise
        handle = None
        if api is not None:
            try:
                handle = api.msvcrt.get_osfhandle(stream.fileno())
            except (OSError, ValueError):
                handle = None
        self._attach(stream, handle)

    def _open_win32(self, api, path):
        handle = api.create_file(
            path, _GENERIC_READ | _GENERIC_WRITE, 0, None, _OPEN_EXISTING, 0, None
        )
        if not _handle_ok(api, handle):
            error = _last_error(api)
            if error == _ERROR_PIPE_BUSY:
                api.wait_named_pipe(path, 250)
                handle = api.create_file(
                    path, _GENERIC_READ | _GENERIC_WRITE, 0, None, _OPEN_EXISTING, 0, None
                )
                error = _last_error(api)
            if not _handle_ok(api, handle):
                raise OSError(error, "CreateFileW failed", path)

        try:
            mode = api.wintypes.DWORD(_PIPE_READMODE_BYTE)
            api.set_named_pipe_handle_state(handle, api.ctypes.byref(mode), None, None)
        except Exception:
            pass  # byte mode is also the default; a failure here is not fatal

        try:
            fd = api.msvcrt.open_osfhandle(int(handle), os.O_RDWR | getattr(os, "O_BINARY", 0))
        except (OSError, OverflowError, ValueError) as exc:
            api.close_handle(handle)
            raise OSError("open_osfhandle failed: %s" % exc, path)
        if fd < 0:
            api.close_handle(handle)
            raise OSError("open_osfhandle returned %d" % fd, path)
        try:
            stream = os.fdopen(fd, "r+b", buffering=0)
        except OSError as exc:
            os.close(fd)
            raise OSError("fdopen failed: %s" % exc, path)
        self._attach(stream, handle)

    def _attach(self, stream, handle):
        self._file = stream
        self._buffer = b""
        self._handle = int(handle) if handle not in (None, -1) else None

    def _write(self, data):
        stream = self._file
        if stream is None or not self._connected:
            raise RpcError("cannot write: the IPC pipe is not connected")
        sent = 0
        try:
            while sent < len(data):
                written = stream.write(data[sent:])
                if not written:
                    raise OSError("short write")
                sent += written
            stream.flush()
        except (OSError, ValueError) as exc:
            self._mark_dead("write failed: %s" % exc)
            raise RpcError("IPC write failed: %s" % exc) from exc

    def _send_pong(self, frame):
        try:
            self._write(encode_frame(OP_PONG, frame.data))
        except RpcError:
            pass  # the pipe died while answering; poll() already marked it dead

    def _peek(self):
        """Bytes readable now: >= 0 when known, -1 dead, None when it cannot be probed."""
        api = _kernel32()
        if api is None or self._handle is None:
            return None
        available = api.wintypes.DWORD(0)
        ok = api.peek_named_pipe(self._handle, None, 0, None, api.ctypes.byref(available), None)
        if not ok:
            error = _last_error(api)
            self._mark_dead("pipe closed (win32 error %d)" % error)
            return -1
        return int(available.value)

    def _absorb(self):
        available = self._peek()
        if available is None:
            return True
        if available < 0:
            return False
        if available == 0:
            return True
        try:
            chunk = self._file.read(min(available, _READ_CHUNK))
        except (OSError, ValueError) as exc:
            self._mark_dead("read failed: %s" % exc)
            return False
        if not chunk:
            self._mark_dead("pipe closed by peer")
            return False
        self._buffer += chunk
        return True

    def _drain_frames(self):
        frames = []
        while len(self._buffer) >= _HEADER_SIZE:
            op, length = _HEADER.unpack_from(self._buffer, 0)
            if length < 0 or length > _MAX_PAYLOAD:
                self._mark_dead("invalid frame length %d" % length)
                break
            end = _HEADER_SIZE + length
            if len(self._buffer) < end:
                break
            raw = self._buffer[:end]
            self._buffer = self._buffer[end:]
            try:
                frames.append(decode_frame(raw))
            except ValueError as exc:
                self._mark_dead("undecodable frame: %s" % exc)
                break
        return frames

    def _mark_dead(self, reason):
        if reason:
            self.last_error = str(reason)
        self._connected = False
        self._buffer = b""
        self._handle = None
        stream, self._file = self._file, None
        if stream is not None:
            try:
                stream.close()
            except (OSError, ValueError):
                pass
