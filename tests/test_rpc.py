"""Unit tests for rpc.py: framing, a fake named-pipe server, reconnect and ERROR frames.

The pipe tests start a real Windows named-pipe server (CreateNamedPipeW) on a unique name,
so they need no Discord client and no game.  Every server thread is joined and every handle
closed in tearDown, so a failing assertion can never hang discovery.
"""

from __future__ import annotations

import itertools
import json
import os
import struct
import sys
import threading
import time
import unittest
import uuid
from unittest import mock

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import rpc  # noqa: E402  (the path bootstrap above must run first)

_WINDOWS = sys.platform == "win32"

_COUNTER = itertools.count(1)

_PIPE_ACCESS_DUPLEX = 0x00000003
_PIPE_TYPE_BYTE = 0x00000000
_PIPE_TYPE_MESSAGE = 0x00000004
_PIPE_WAIT = 0x00000000
_ERROR_PIPE_CONNECTED = 535
_ERROR_MORE_DATA = 234
_INVALID_HANDLE = (1 << (struct.calcsize("P") * 8)) - 1

if _WINDOWS:
    import ctypes
    from ctypes import wintypes

    _K32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _K32.CreateNamedPipeW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
    ]
    _K32.CreateNamedPipeW.restype = wintypes.HANDLE
    _K32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
    _K32.ConnectNamedPipe.restype = wintypes.BOOL
    _K32.ReadFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.LPDWORD,
        wintypes.LPVOID,
    ]
    _K32.ReadFile.restype = wintypes.BOOL
    _K32.WriteFile.argtypes = [
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.LPDWORD,
        wintypes.LPVOID,
    ]
    _K32.WriteFile.restype = wintypes.BOOL
    _K32.CloseHandle.argtypes = [wintypes.HANDLE]
    _K32.CloseHandle.restype = wintypes.BOOL
else:  # pragma: no cover - the suite targets Windows
    ctypes = None
    wintypes = None
    _K32 = None


def pipe_name_for(tag):
    """A unique pipe path, so repeated runs and parallel runs never collide."""
    return r"\\.\pipe\gta6-rpc-%s-%d-%d-%s" % (
        tag,
        os.getpid(),
        next(_COUNTER),
        uuid.uuid4().hex[:8],
    )


def _create_pipe(pipe_name, pipe_type):
    handle = _K32.CreateNamedPipeW(
        pipe_name, _PIPE_ACCESS_DUPLEX, pipe_type | _PIPE_WAIT, 1, 65536, 65536, 0, None
    )
    if not handle or (int(handle) & _INVALID_HANDLE) == _INVALID_HANDLE:
        raise OSError(
            "CreateNamedPipeW(%r) failed with win32 error %d"
            % (pipe_name, ctypes.get_last_error())
        )
    return handle


def _read_exact(handle, count):
    buffer = bytearray()
    while len(buffer) < count:
        want = count - len(buffer)
        chunk = ctypes.create_string_buffer(want)
        read = wintypes.DWORD(0)
        ok = _K32.ReadFile(handle, chunk, want, ctypes.byref(read), None)
        if read.value:
            buffer += chunk.raw[: read.value]
            continue
        if not ok:
            error = ctypes.get_last_error()
            if error == _ERROR_MORE_DATA:
                continue
            raise OSError("ReadFile failed with win32 error %d" % error)
        raise OSError("ReadFile returned 0 bytes")
    return bytes(buffer)


def _write_all(handle, data):
    sent = 0
    while sent < len(data):
        chunk = data[sent:]
        written = wintypes.DWORD(0)
        ok = _K32.WriteFile(handle, chunk, len(chunk), ctypes.byref(written), None)
        if not ok:
            raise OSError("WriteFile failed with win32 error %d" % ctypes.get_last_error())
        if not written.value:
            raise OSError("WriteFile wrote 0 bytes")
        sent += written.value


def _read_frame(handle):
    header = _read_exact(handle, 8)
    op, length = struct.unpack("<ii", header)
    body = _read_exact(handle, length) if length else b""
    frame = rpc.decode_frame(header + body)
    return frame.op, frame.data


def _write_frame(handle, op, payload):
    _write_all(handle, rpc.encode_frame(op, payload))


def _wait_for_client_close(handle):
    """Keep the server end open until the client closes, so replies are never lost."""
    chunk = ctypes.create_string_buffer(1)
    read = wintypes.DWORD(0)
    _K32.ReadFile(handle, chunk, 1, ctypes.byref(read), None)


class FakePipeServer(threading.Thread):
    """One-shot named-pipe server: create, accept one client, run the handler, close."""

    def __init__(self, pipe_name, handler, pipe_type="byte"):
        super().__init__(name="fake-pipe", daemon=True)
        self.pipe_name = pipe_name
        self.handler = handler
        self.pipe_type = _PIPE_TYPE_MESSAGE if pipe_type == "message" else _PIPE_TYPE_BYTE
        self.ready = threading.Event()
        self.done = threading.Event()
        self.error = None
        self.pipe_handle = None
        self._pipe_lock = threading.Lock()

    def run(self):
        try:
            self.pipe_handle = _create_pipe(self.pipe_name, self.pipe_type)
            self.ready.set()
            if not _K32.ConnectNamedPipe(self.pipe_handle, None):
                error = ctypes.get_last_error()
                if error != _ERROR_PIPE_CONNECTED:
                    raise OSError("ConnectNamedPipe failed with win32 error %d" % error)
            self.handler(self.pipe_handle)
        except BaseException as exc:  # noqa: BLE001 - surfaced by the owning test
            self.error = exc
        finally:
            self.ready.set()
            self._close_handle()
            self.done.set()

    def _close_handle(self):
        with self._pipe_lock:
            handle, self.pipe_handle = self.pipe_handle, None
        if handle:
            _K32.CloseHandle(handle)

    def wait_ready(self, timeout=3.0):
        if not self.ready.wait(timeout):
            raise AssertionError("fake pipe server %r did not start" % self.pipe_name)
        if self.error is not None:
            raise AssertionError("fake pipe server failed: %r" % (self.error,))

    def shutdown(self, timeout=3.0):
        """Finish the thread; the client must be closed first so pending reads return."""
        self.done.wait(timeout)
        if self.is_alive():
            self._close_handle()
            self.join(timeout)
        return not self.is_alive()


class CodecTests(unittest.TestCase):
    def test_handshake_frame_is_exact(self):
        frame = rpc.encode_frame(rpc.OP_HANDSHAKE, {"v": 1, "client_id": "123"})
        body = b'{"v":1,"client_id":"123"}'
        self.assertEqual(frame, struct.pack("<ii", 0, len(body)) + body)
        self.assertEqual(len(frame), 8 + len(body))
        self.assertEqual(struct.unpack("<ii", frame[:8]), (0, len(body)))
        self.assertFalse(frame.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b": ", frame[8:])
        self.assertNotIn(b", ", frame[8:])

    def test_handshake_round_trip(self):
        payload = {"v": 1, "client_id": "123"}
        frame = rpc.decode_frame(rpc.encode_frame(rpc.OP_HANDSHAKE, payload))
        self.assertEqual(frame.op, rpc.OP_HANDSHAKE)
        self.assertEqual(frame.data, payload)
        self.assertEqual(frame.raw, rpc.encode_frame(rpc.OP_HANDSHAKE, payload))
        self.assertIsInstance(frame.raw, bytes)

    def test_set_activity_round_trip(self):
        payload = {
            "cmd": "SET_ACTIVITY",
            "args": {
                "pid": 4242,
                "activity": {
                    "type": 0,
                    "name": "Grand Theft Auto VI",
                    "details": "Story Mode",
                    "large_image": "gta6",
                },
            },
            "nonce": "8f0c1f9a-0e5b-4a2c-9d43-6a4d1b7c2e11",
        }
        encoded = rpc.encode_frame(rpc.OP_FRAME, payload)
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.assertEqual(encoded, struct.pack("<ii", 1, len(body)) + body)
        self.assertEqual(rpc.decode_header(encoded), (rpc.OP_FRAME, len(body)))
        decoded = rpc.decode_frame(encoded)
        self.assertEqual(decoded.op, rpc.OP_FRAME)
        self.assertEqual(decoded.data, payload)

    def test_clear_activity_is_json_null(self):
        encoded = rpc.encode_frame(rpc.OP_FRAME, {"pid": 7, "activity": None})
        self.assertIn(b'"activity":null', encoded)
        self.assertIn(b'"pid":7', encoded)
        self.assertIsNone(rpc.decode_frame(encoded).data["activity"])

    def test_none_payload_encodes_empty_object(self):
        encoded = rpc.encode_frame(rpc.OP_CLOSE, None)
        self.assertEqual(encoded, struct.pack("<ii", rpc.OP_CLOSE, 2) + b"{}")
        self.assertEqual(rpc.decode_frame(encoded).data, {})

    def test_decode_header_rejects_short_buffer(self):
        with self.assertRaises(ValueError):
            rpc.decode_header(b"")
        with self.assertRaises(ValueError):
            rpc.decode_header(b"\x01\x00\x00")

    def test_decode_frame_rejects_truncated_payload(self):
        encoded = rpc.encode_frame(rpc.OP_FRAME, {"cmd": "SET_ACTIVITY"})
        with self.assertRaises(ValueError):
            rpc.decode_frame(b"")
        with self.assertRaises(ValueError):
            rpc.decode_frame(encoded[:7])
        with self.assertRaises(ValueError):
            rpc.decode_frame(encoded[:8])
        with self.assertRaises(ValueError):
            rpc.decode_frame(encoded[:-1])

    def test_decode_rejects_negative_length(self):
        with self.assertRaises(ValueError):
            rpc.decode_header(struct.pack("<ii", 1, -1))
        with self.assertRaises(ValueError):
            rpc.decode_frame(struct.pack("<ii", 1, -1))

    def test_decode_rejects_non_json_payload(self):
        body = b"not json"
        with self.assertRaises(ValueError):
            rpc.decode_frame(struct.pack("<ii", 1, len(body)) + body)

    def test_decode_ignores_trailing_bytes(self):
        first = rpc.encode_frame(rpc.OP_FRAME, {"n": 1})
        second = rpc.encode_frame(rpc.OP_PING, {"n": 2})
        decoded = rpc.decode_frame(first + second)
        self.assertEqual(decoded.raw, first)
        self.assertEqual(decoded.data, {"n": 1})


class BackoffTests(unittest.TestCase):
    def test_default_schedule(self):
        backoff = rpc.Backoff()
        self.assertEqual(
            [backoff.next_delay() for _ in range(7)],
            [2.0, 4.0, 8.0, 16.0, 32.0, 60.0, 60.0],
        )

    def test_reset_returns_to_start(self):
        backoff = rpc.Backoff()
        for _ in range(4):
            backoff.next_delay()
        backoff.reset()
        self.assertEqual(backoff.next_delay(), 2.0)
        self.assertEqual(backoff.next_delay(), 4.0)

    def test_custom_start_and_cap(self):
        backoff = rpc.Backoff(start=0.5, cap=1.5, factor=2.0)
        self.assertEqual([backoff.next_delay() for _ in range(4)], [0.5, 1.0, 1.5, 1.5])


class ErrorContractTests(unittest.TestCase):
    def test_pipe_unavailable_carries_attempts(self):
        attempted = [r"\\.\pipe\a", r"\\.\pipe\b"]
        error = rpc.PipeUnavailable(attempted)
        self.assertIsInstance(error, rpc.RpcError)
        self.assertEqual(error.attempted, attempted)
        self.assertIn(attempted[0], str(error))

    def test_remote_error_attributes(self):
        error = rpc.RemoteError({"code": 4000, "message": "Invalid Asset: large_image"})
        self.assertIsInstance(error, rpc.RpcError)
        self.assertEqual(error.code, 4000)
        self.assertEqual(error.message, "Invalid Asset: large_image")
        self.assertEqual(error.raw["code"], 4000)
        self.assertTrue(error.mentions_asset)
        self.assertTrue(rpc.RemoteError({"code": 4000, "message": "bad image"}).mentions_asset)
        self.assertTrue(rpc.RemoteError({"code": "invalid_asset", "message": "nope"}).mentions_asset)
        self.assertFalse(rpc.RemoteError({"code": 4000, "message": "rate limited"}).mentions_asset)

    def test_mentions_asset_ignores_unrelated_invalid_errors(self):
        self.assertFalse(rpc.RemoteError({"code": 4000, "message": "Invalid client id"}).mentions_asset)
        self.assertFalse(rpc.RemoteError({"message": "Invalid Payload"}).mentions_asset)
        self.assertTrue(rpc.RemoteError({"message": "Invalid Asset: large_image"}).mentions_asset)
        self.assertTrue(rpc.RemoteError({"message": "unknown image"}).mentions_asset)


@unittest.skipUnless(_WINDOWS, "Windows named pipes are required")
class TransportTests(unittest.TestCase):
    def setUp(self):
        self._servers = []
        self._client = None

    def tearDown(self):
        if self._client is not None:
            self._client.close()
        stuck = []
        for server in self._servers:
            if not server.shutdown(3.0):
                stuck.append(server)
        if stuck:
            self.fail("fake pipe server thread did not stop: %r" % (stuck,))
        for server in self._servers:
            if server.error is not None:
                self.fail("fake pipe server raised: %r" % (server.error,))

    def start_server(self, handler, name=None, pipe_type="byte"):
        server = FakePipeServer(name or pipe_name_for("t"), handler, pipe_type=pipe_type)
        self._servers.append(server)
        server.start()
        server.wait_ready()
        return server

    def make_client(self, pipe_name, timeout=2.0):
        self._client = rpc.DiscordRPC("123", pipe_name=pipe_name, timeout=timeout)
        return self._client

    def test_handshake_and_set_activity(self):
        state = {}

        def handler(handle):
            op, payload = _read_frame(handle)
            state["handshake_op"] = op
            state["handshake"] = payload
            _write_frame(
                handle,
                rpc.OP_FRAME,
                {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1, "user": {"id": "1"}}},
            )
            op, payload = _read_frame(handle)
            state["activity_op"] = op
            state["activity"] = payload
            _write_frame(
                handle,
                rpc.OP_FRAME,
                {"cmd": "SET_ACTIVITY", "evt": None, "nonce": payload["nonce"], "data": {}},
            )
            _wait_for_client_close(handle)

        server = self.start_server(handler)
        client = self.make_client(server.pipe_name)
        self.assertEqual(client.connect(), server.pipe_name)
        self.assertTrue(client.connected)
        self.assertIsNone(client.pipe_index)

        activity = {
            "type": 0,
            "name": "Grand Theft Auto VI",
            "details": "Story Mode",
            "timestamps": {"start": 1700000000000},
            "assets": {"large_image": "gta6", "large_text": "Grand Theft Auto VI"},
            "status_display_type": 0,
        }
        self.assertEqual(client.handshake(), {"v": 1, "user": {"id": "1"}})
        nonce = client.set_activity(4242, activity)
        ack = client.wait_for_nonce(nonce, 2.0)

        self.assertEqual(ack["cmd"], "SET_ACTIVITY")
        self.assertIsNone(ack["evt"])
        self.assertEqual(ack["nonce"], nonce)
        self.assertEqual(state["handshake_op"], rpc.OP_HANDSHAKE)
        self.assertEqual(state["handshake"], {"v": 1, "client_id": "123"})
        self.assertEqual(state["activity_op"], rpc.OP_FRAME)
        self.assertEqual(state["activity"]["cmd"], "SET_ACTIVITY")
        self.assertEqual(state["activity"]["nonce"], nonce)
        self.assertEqual(state["activity"]["args"], {"pid": 4242, "activity": activity})

        client.close()
        self.assertTrue(server.done.wait(3.0), "server thread did not finish")
        self.assertIsNone(server.error)

    def test_message_mode_pipe(self):
        state = {}

        def handler(handle):
            op, payload = _read_frame(handle)
            state["op"] = op
            state["payload"] = payload
            _write_frame(
                handle,
                rpc.OP_FRAME,
                {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1, "mode": "message"}},
            )
            _wait_for_client_close(handle)

        server = self.start_server(handler, pipe_type="message")
        client = self.make_client(server.pipe_name)
        self.assertEqual(client.connect(), server.pipe_name)
        self.assertEqual(client.handshake(), {"v": 1, "mode": "message"})
        self.assertEqual(state["op"], rpc.OP_HANDSHAKE)
        self.assertEqual(state["payload"], {"v": 1, "client_id": "123"})

        client.close()
        self.assertTrue(server.done.wait(3.0), "server thread did not finish")
        self.assertIsNone(server.error)

    def test_poll_answers_ping_with_pong(self):
        state = {"pong": threading.Event()}

        def handler(handle):
            _write_frame(handle, rpc.OP_PING, {"x": 1})
            op, payload = _read_frame(handle)
            state["op"] = op
            state["payload"] = payload
            state["pong"].set()
            _wait_for_client_close(handle)

        server = self.start_server(handler)
        client = self.make_client(server.pipe_name)
        client.connect()

        self.assertEqual(client.poll(2.0), [])
        self.assertTrue(state["pong"].wait(3.0), "the client never answered the PING")
        self.assertEqual(state["op"], rpc.OP_PONG)
        self.assertEqual(state["payload"], {"x": 1})

    def test_asset_error_raises_remote_error(self):
        def handler(handle):
            _read_frame(handle)
            _write_frame(handle, rpc.OP_FRAME, {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1}})
            _, payload = _read_frame(handle)
            _write_frame(
                handle,
                rpc.OP_FRAME,
                {
                    "cmd": "SET_ACTIVITY",
                    "evt": "ERROR",
                    "data": {"code": 4000, "message": "Invalid Asset: large_image"},
                    "nonce": payload["nonce"],
                },
            )
            _wait_for_client_close(handle)

        server = self.start_server(handler)
        client = self.make_client(server.pipe_name)
        client.connect()
        client.handshake()
        nonce = client.set_activity(4242, {"details": "Story Mode"})

        with self.assertRaises(rpc.RemoteError) as caught:
            client.wait_for_nonce(nonce, 2.0)
        error = caught.exception
        self.assertEqual(error.code, 4000)
        self.assertIn("Invalid Asset", error.message)
        self.assertTrue(error.mentions_asset)
        self.assertEqual(error.raw["nonce"], nonce)

    def test_reconnect_after_close_and_reopen(self):
        name = pipe_name_for("reconnect")

        def first(handle):
            _read_frame(handle)
            _write_frame(
                handle,
                rpc.OP_FRAME,
                {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1, "round": 1}},
            )
            _wait_for_client_close(handle)

        first_server = self.start_server(first, name=name)
        client = self.make_client(name)
        self.assertEqual(client.connect(), name)
        self.assertEqual(client.handshake(), {"v": 1, "round": 1})

        client.close()
        self.assertTrue(first_server.done.wait(3.0), "first server did not finish")
        self.assertIsNone(first_server.error)

        def second(handle):
            _read_frame(handle)
            _write_frame(
                handle,
                rpc.OP_FRAME,
                {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1, "round": 2}},
            )
            _wait_for_client_close(handle)

        second_server = self.start_server(second, name=name)
        self.assertEqual(client.connect(), name)
        self.assertTrue(client.connected)
        self.assertEqual(client.handshake(), {"v": 1, "round": 2})

        client.close()
        self.assertTrue(second_server.done.wait(3.0), "second server did not finish")
        self.assertIsNone(second_server.error)

    def test_scan_reports_pipe_index(self):
        token = uuid.uuid4().hex[:8]
        names = ["gta6-scan-%s-a" % token, "gta6-scan-%s-b" % token]

        def handler(handle):
            _read_frame(handle)
            _write_frame(handle, rpc.OP_FRAME, {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1}})
            _wait_for_client_close(handle)

        expected = rpc.PIPE_DIR + names[1]
        self.start_server(handler, name=expected)
        with mock.patch.object(rpc, "PIPE_NAMES", names):
            self._client = rpc.DiscordRPC("123", pipe_name=None, timeout=2.0)
            self.assertEqual(self._client.connect(), expected)
            self.assertEqual(self._client.pipe_index, 1)
            self.assertEqual(self._client.pipe_name, expected)
            self.assertTrue(self._client.connected)
            self.assertEqual(self._client.handshake(), {"v": 1})

    def test_connect_without_win32_api_fails_fast(self):
        name = pipe_name_for("nowin32")
        client = self.make_client(name, timeout=2.0)
        started = time.monotonic()
        with mock.patch.object(rpc, "_kernel32", return_value=None):
            with self.assertRaises(rpc.PipeUnavailable):
                client.connect()
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertFalse(client.connected)
        self.assertIn("Win32 named-pipe API unavailable", client.last_error)

    def test_missing_pipe_raises_pipe_unavailable(self):
        name = pipe_name_for("missing")
        client = self.make_client(name)
        with self.assertRaises(rpc.PipeUnavailable) as caught:
            client.connect()
        self.assertEqual(caught.exception.attempted, [name])
        self.assertIn(name, str(caught.exception))
        self.assertFalse(client.connected)
        self.assertEqual(client.poll(0.0), [])
