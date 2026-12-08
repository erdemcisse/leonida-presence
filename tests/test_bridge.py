"""bridge.py tests: payload shape, config merge, dry-run frames, state, clear on exit.

Nothing here needs Discord or the game. The dry-run client prints each frame instead
of writing to a pipe, and --pretend-running substitutes a window for detection.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import logging
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bridge  # noqa: E402
import detect  # noqa: E402
import rpc  # noqa: E402


def own_config() -> dict:
    cfg = copy.deepcopy(bridge.CONFIG_DEFAULTS)
    cfg["profile"] = "own"
    cfg["activity"]["details"] = "Story Mode"
    cfg["activity"]["large_image"] = "gta6"
    cfg["activity"]["large_text"] = "Grand Theft Auto VI"
    return cfg


class PayloadTests(unittest.TestCase):
    def test_own_profile_matches_the_documented_payload(self) -> None:
        activity = bridge.build_activity(own_config(), 1765000000000)
        self.assertEqual(
            activity,
            {
                "type": 0,
                "name": "Grand Theft Auto VI",
                "details": "Story Mode",
                "timestamps": {"start": 1765000000000},
                "assets": {"large_image": "gta6", "large_text": "Grand Theft Auto VI"},
                "status_display_type": 0,
            },
        )

    def test_official_profile_drops_name_and_assets(self) -> None:
        cfg = own_config()
        cfg["profile"] = "official"
        activity = bridge.build_activity(cfg, 1765000000000)
        self.assertNotIn("name", activity)
        self.assertNotIn("assets", activity)
        self.assertEqual(activity["details"], "Story Mode")
        self.assertEqual(activity["timestamps"], {"start": 1765000000000})

    def test_details_shorter_than_two_characters_are_omitted(self) -> None:
        for text in ("", " ", "A"):
            cfg = own_config()
            cfg["activity"]["details"] = text
            activity = bridge.build_activity(cfg, 1765000000000)
            self.assertNotIn("details", activity, f"details={text!r} was kept")

    def test_details_are_truncated_to_128(self) -> None:
        cfg = own_config()
        cfg["activity"]["details"] = "x" * 200
        self.assertEqual(bridge.build_activity(cfg, 1)["details"], "x" * 128)

    def test_state_field_is_independent_of_details(self) -> None:
        cfg = own_config()
        cfg["activity"]["state"] = "Vice City"
        activity = bridge.build_activity(cfg, 1)
        self.assertEqual(activity["state"], "Vice City")
        cfg["activity"]["state"] = ""
        self.assertNotIn("state", bridge.build_activity(cfg, 1))

    def test_large_text_is_truncated_to_128(self) -> None:
        cfg = own_config()
        cfg["activity"]["large_text"] = "y" * 300
        self.assertEqual(bridge.build_activity(cfg, 1)["assets"]["large_text"], "y" * 128)

    def test_assets_disabled_keeps_the_rest(self) -> None:
        activity = bridge.build_activity(own_config(), 1765000000000, assets_disabled=True)
        self.assertNotIn("assets", activity)
        self.assertEqual(activity["details"], "Story Mode")
        self.assertEqual(activity["timestamps"], {"start": 1765000000000})

    def test_missing_large_image_drops_the_asset_block(self) -> None:
        cfg = own_config()
        cfg["activity"]["large_image"] = ""
        self.assertNotIn("assets", bridge.build_activity(cfg, 1))

    def test_no_start_time_means_no_timestamps_key(self) -> None:
        self.assertNotIn("timestamps", bridge.build_activity(own_config(), None))

    def test_clean_text_boundaries(self) -> None:
        self.assertIsNone(bridge.clean_text(None, 2, 8))
        self.assertIsNone(bridge.clean_text("a", 2, 8))
        self.assertEqual(bridge.clean_text("  ab  ", 2, 8), "ab")
        self.assertEqual(bridge.clean_text("abcdefghij", 2, 8), "abcdefgh")


class NameOverrideTests(unittest.TestCase):
    def test_activity_name_override_replaces_the_default(self) -> None:
        cfg = own_config()
        cfg["activity"]["name"] = "Custom Title"
        self.assertEqual(bridge.build_activity(cfg, 1765000000000)["name"], "Custom Title")

    def test_blank_override_falls_back_to_the_default_name(self) -> None:
        cfg = own_config()
        cfg["activity"]["name"] = " "
        self.assertEqual(bridge.build_activity(cfg, 1765000000000)["name"], "Grand Theft Auto VI")

    def test_official_profile_never_sends_a_name(self) -> None:
        cfg = own_config()
        cfg["profile"] = "official"
        cfg["activity"]["name"] = "Custom Title"
        self.assertNotIn("name", bridge.build_activity(cfg, 1765000000000))


class ConfigShapeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def load(self, payload: dict) -> dict:
        path = self.dir / "config.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return bridge.load_config(path)

    def test_a_section_that_is_not_an_object_is_a_config_error(self) -> None:
        for payload in ({"rpc": 5}, {"detection": []}, {"activity": "Story Mode"}, {"log": "x"}):
            with self.subTest(payload=payload), self.assertRaises(bridge.ConfigError):
                self.load(payload)


class LoopResilienceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def make_runner(self, once: bool) -> tuple[bridge.Bridge, list[logging.LogRecord]]:
        logger = logging.getLogger("test.bridge.loop")
        logger.propagate = False
        for existing in list(logger.handlers):
            logger.removeHandler(existing)
        records: list[logging.LogRecord] = []
        handler = logging.Handler()
        handler.emit = records.append  # type: ignore[method-assign]
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        runner = bridge.Bridge(
            own_config(),
            dry_run=True,
            once=once,
            pretend=True,
            state_path=self.dir / "state.json",
            stop_path=self.dir / "stop.flag",
            logger=logger,
        )
        runner._sleep = lambda seconds: None  # type: ignore[method-assign]
        return runner, records

    def test_a_failing_poll_is_logged_and_the_loop_continues(self) -> None:
        runner, records = self.make_runner(once=False)
        calls = {"n": 0}

        def step() -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("boom")
            runner.stop_requested = True

        runner.step = step  # type: ignore[method-assign]
        code = runner.run()
        self.assertEqual(calls["n"], 2, "the loop must survive a failing poll")
        self.assertEqual(code, 0)
        self.assertTrue(
            any(record.levelno >= logging.ERROR and "poll failed" in record.getMessage() for record in records),
            [record.getMessage() for record in records],
        )
        self.assertTrue(any(record.exc_info for record in records), "the traceback must reach the log")

    def test_once_returns_nonzero_when_the_poll_fails(self) -> None:
        runner, _records = self.make_runner(once=True)

        def step() -> None:
            raise RuntimeError("boom")

        runner.step = step  # type: ignore[method-assign]
        self.assertEqual(runner.run(), 1)


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def write_json(self, payload: dict) -> Path:
        path = self.dir / "config.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_missing_file_falls_back_to_defaults(self) -> None:
        cfg = bridge.load_config(self.dir / "absent.json")
        self.assertEqual(cfg["client_id"], bridge.CONFIG_DEFAULTS["client_id"])
        self.assertEqual(cfg["detection"]["window_class"], ["larp", "sgaWindowClass"])

    def test_partial_override_merges_with_defaults(self) -> None:
        cfg = bridge.load_config(self.write_json({"activity": {"details": "Freemode"}}))
        self.assertEqual(cfg["activity"]["details"], "Freemode")
        self.assertEqual(cfg["activity"]["large_image"], "gta6")
        self.assertEqual(cfg["detection"]["poll_seconds"], 2.0)

    def test_empty_client_id_is_rejected(self) -> None:
        with self.assertRaises(bridge.ConfigError):
            bridge.load_config(self.write_json({"client_id": ""}))

    def test_unknown_profile_is_rejected(self) -> None:
        with self.assertRaises(bridge.ConfigError):
            bridge.load_config(self.write_json({"profile": "streamer"}))

    def test_poll_interval_is_clamped(self) -> None:
        cfg = bridge.load_config(self.write_json({"detection": {"poll_seconds": 0}}))
        self.assertGreaterEqual(cfg["detection"]["poll_seconds"], 0.25)

    def test_broken_json_is_a_config_error(self) -> None:
        path = self.dir / "broken.json"
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(bridge.ConfigError):
            bridge.load_config(path)


class PipeResolutionTests(unittest.TestCase):
    def test_numbers_and_names(self) -> None:
        self.assertIsNone(bridge._resolve_pipe(None))
        self.assertEqual(bridge._resolve_pipe("3"), "discord-ipc-3")
        self.assertEqual(bridge._resolve_pipe("discord-ipc-7"), "discord-ipc-7")
        self.assertEqual(bridge._resolve_pipe(r"\\?\pipe\custom"), r"\\?\pipe\custom")


class SingleInstanceTests(unittest.TestCase):
    def test_second_holder_is_refused_until_release(self) -> None:
        name = "Local\\gta6-presence-test-" + uuid.uuid4().hex
        first = bridge.SingleInstance(name)
        second = bridge.SingleInstance(name)
        try:
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            second.release()
            first.release()
            third = bridge.SingleInstance(name)
            try:
                self.assertTrue(third.acquire())
            finally:
                third.release()
        finally:
            first.release()
            second.release()


class DryRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def run_once(self) -> tuple[list[dict], dict]:
        state_path = self.dir / "state.json"
        stop_path = self.dir / "stop.flag"
        logger = logging.getLogger("test.bridge")
        logger.addHandler(logging.NullHandler())
        runner = bridge.Bridge(
            own_config(),
            dry_run=True,
            once=True,
            pretend=True,
            state_path=state_path,
            stop_path=stop_path,
            logger=logger,
        )
        self.running_state: dict = {}
        original_write = runner.write_state

        def recording_write(running: bool) -> None:
            original_write(running)
            if running and state_path.exists():
                self.running_state = json.loads(state_path.read_text(encoding="utf-8"))

        runner.write_state = recording_write  # type: ignore[method-assign]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = runner.run()
        self.assertEqual(code, 0)
        frames = [json.loads(line) for line in out.getvalue().splitlines() if line.startswith("{")]
        self.assertFalse(stop_path.exists(), "the run left a stop flag behind")
        self.assertFalse(state_path.with_suffix(".tmp").exists(), "a temporary state file was left behind")
        return frames, json.loads(state_path.read_text(encoding="utf-8"))

    def test_one_step_set_then_clear(self) -> None:
        frames, state = self.run_once()
        self.assertEqual(len(frames), 2, frames)
        set_frame, clear_frame = frames
        self.assertEqual(set_frame["cmd"], "SET_ACTIVITY")
        self.assertEqual(set_frame["args"]["activity"]["details"], "Story Mode")
        self.assertEqual(set_frame["args"]["activity"]["name"], "Grand Theft Auto VI")
        self.assertIsInstance(set_frame["args"]["pid"], int)
        self.assertGreater(set_frame["args"]["pid"], 0)
        self.assertTrue(uuid.UUID(set_frame["nonce"]))
        self.assertNotEqual(set_frame["nonce"], clear_frame["nonce"], "nonces must be unique per frame")
        self.assertIsNone(clear_frame["args"]["activity"])

    def test_state_records_the_selected_window_and_a_clean_exit(self) -> None:
        frames, state = self.run_once()
        self.assertFalse(state["running"])
        self.assertTrue(state["dry_run"])
        self.assertEqual(state["pipe"], "dry-run")
        # while running the selected window is recorded; the final write after exit clears it
        self.assertIsNotNone(self.running_state["game"])
        self.assertEqual(self.running_state["game"]["pid"], frames[0]["args"]["pid"])
        self.assertIsNone(state["game"])
        self.assertIn("updated_at", state)


class StatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def status(self, state_path: Path) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = bridge.cmd_status(state_path)
        self.assertEqual(code, 0)
        return out.getvalue()

    def test_missing_state_says_never_ran(self) -> None:
        self.assertIn("never ran", self.status(self.dir / "state.json"))

    def test_dead_pid_is_reported_as_stale(self) -> None:
        path = self.dir / "state.json"
        path.write_text(json.dumps({"running": True, "pid": 999996}), encoding="utf-8")
        text = self.status(path)
        self.assertIn("stale", text)

    def test_clean_exit_state_is_not_running(self) -> None:
        path = self.dir / "state.json"
        path.write_text(json.dumps({"running": False, "pid": os.getpid()}), encoding="utf-8")
        self.assertIn("not running", self.status(path))

    def test_stop_without_a_live_bridge_clears_a_stale_flag(self) -> None:
        state = self.dir / "state.json"
        stop = self.dir / "stop.flag"
        stop.write_text("stale", encoding="utf-8")
        state.write_text(json.dumps({"running": False, "pid": os.getpid()}), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = bridge.cmd_stop(state, stop)
        self.assertEqual(code, 0)
        self.assertIn("not running", out.getvalue())
        self.assertFalse(stop.exists())


class FakeClient:
    """Recording stand-in for the Discord client; outcomes are consumed one per frame."""

    def __init__(self, outcomes: list | None = None) -> None:
        self.connected = True
        self.pipe_index = 0
        self.frames: list[dict] = []
        self.outcomes = list(outcomes or [])

    def connect(self) -> str:
        return "fake-pipe"

    def handshake(self) -> dict:
        return {"user": {"username": "tester"}}

    def set_activity(self, pid: int, activity: dict | None) -> str:
        nonce = str(uuid.uuid4())
        self.frames.append({"cmd": "SET_ACTIVITY", "args": {"pid": pid, "activity": activity}, "nonce": nonce})
        return nonce

    def wait_for_nonce(self, nonce: str, timeout: float) -> dict:
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if outcome is not None:
                raise outcome
        return {}

    def close(self) -> None:
        self.connected = False


class Clock:
    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t


ASSET_ERROR = {"code": 4000, "message": "Invalid Asset: large_image"}
OTHER_ERROR = {"code": 4000, "message": "Invalid client id"}


def game_window(created_ms: int | None = 1_765_000_000_000) -> detect.WindowInfo:
    return detect.WindowInfo(
        hwnd=77,
        class_name="larp",
        title="Grand Theft Auto VI",
        pid=4242,
        visible=True,
        width=1920,
        height=1080,
        exe_path="C:/Games/larp.exe",
        exe_name="larp.exe",
        created_ms=created_ms,
    )


class SendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.clock = Clock()
        patcher = mock.patch.object(bridge.time, "monotonic", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.records: list[logging.LogRecord] = []

    def make_runner(self, client: FakeClient | None, window: detect.WindowInfo | None = None) -> bridge.Bridge:
        logger = logging.getLogger("test.bridge.send")
        logger.propagate = False
        for existing in list(logger.handlers):
            logger.removeHandler(existing)
        handler = logging.Handler()
        handler.emit = self.records.append  # type: ignore[method-assign]
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        runner = bridge.Bridge(
            own_config(),
            state_path=self.dir / "state.json",
            stop_path=self.dir / "stop.flag",
            logger=logger,
        )
        runner.client = client
        runner.find_window = lambda: window or game_window()  # type: ignore[method-assign]
        return runner

    def step_at(self, runner: bridge.Bridge, offset: float) -> None:
        self.clock.t = 1000.0 + offset
        runner.step()

    @staticmethod
    def start_of(frame: dict) -> int:
        return frame["args"]["activity"]["timestamps"]["start"]

    def test_keepalive_resends_at_15_s_not_before(self) -> None:
        client = FakeClient()
        runner = self.make_runner(client)
        self.step_at(runner, 0)
        self.assertEqual(len(client.frames), 1)
        self.step_at(runner, 14.9)
        self.assertEqual(len(client.frames), 1, "resent before the keepalive elapsed")
        self.step_at(runner, 15.0)
        self.assertEqual(len(client.frames), 2)
        first, second = client.frames
        self.assertEqual(second["args"]["pid"], first["args"]["pid"])
        self.assertEqual(self.start_of(second), self.start_of(first))
        self.assertEqual(self.start_of(first), 1_765_000_000_000)

    def test_asset_error_retries_once_without_assets(self) -> None:
        client = FakeClient([rpc.RemoteError(ASSET_ERROR)])
        runner = self.make_runner(client)
        self.step_at(runner, 0)
        self.assertEqual(len(client.frames), 2)
        self.assertIn("assets", client.frames[0]["args"]["activity"])
        self.assertNotIn("assets", client.frames[1]["args"]["activity"])
        self.assertTrue(runner.activity_set)
        self.assertEqual(runner.current_pid, 4242)
        self.step_at(runner, 15.0)
        self.assertEqual(len(client.frames), 3)
        self.assertNotIn("assets", client.frames[2]["args"]["activity"])

    def test_second_asset_error_does_not_loop(self) -> None:
        client = FakeClient([rpc.RemoteError(ASSET_ERROR), rpc.RemoteError(ASSET_ERROR)])
        runner = self.make_runner(client)
        self.step_at(runner, 0)
        self.assertEqual(len(client.frames), 2)
        self.assertFalse(runner.activity_set)
        self.step_at(runner, 2.0)
        self.assertEqual(len(client.frames), 2, "a rejected frame was resent at the next poll")

    def test_non_asset_error_waits_before_resending(self) -> None:
        client = FakeClient([rpc.RemoteError(OTHER_ERROR)])
        runner = self.make_runner(client)
        self.step_at(runner, 0)
        self.assertEqual(len(client.frames), 1)
        errors = [r for r in self.records if r.levelno == logging.ERROR]
        self.assertEqual(len(errors), 1)
        self.assertIn("Invalid client id", errors[0].getMessage())
        for offset in (2.0, 4.0, 6.0, 14.9):
            self.step_at(runner, offset)
            self.assertEqual(len(client.frames), 1, f"resent at +{offset} s")
        self.step_at(runner, 15.0)
        self.assertEqual(len(client.frames), 2)
        self.assertTrue(runner.activity_set)

    def test_rejected_keepalive_waits_before_resending(self) -> None:
        client = FakeClient([None, rpc.RemoteError(OTHER_ERROR)])
        runner = self.make_runner(client)
        self.step_at(runner, 0)
        self.step_at(runner, 15.0)
        self.assertEqual(len(client.frames), 2, "the keepalive was not sent")
        for offset in (17.0, 19.0, 29.9):
            self.step_at(runner, offset)
            self.assertEqual(len(client.frames), 2, f"rejected keepalive resent at +{offset} s")
        self.step_at(runner, 30.0)
        self.assertEqual(len(client.frames), 3)

    def test_final_state_drops_the_pipe_and_handshake(self) -> None:
        runner = self.make_runner(FakeClient())
        self.step_at(runner, 0)
        runner.pipe = r"\\.\pipe\discord-ipc-0"
        runner.shutdown()
        state = json.loads((self.dir / "state.json").read_text(encoding="utf-8"))
        self.assertFalse(state["running"])
        self.assertIsNone(state["pipe"])
        self.assertEqual(state["handshake"], "none")

    def test_reconnect_sends_the_activity_again(self) -> None:
        first = FakeClient()
        second = FakeClient()
        runner = self.make_runner(first)
        with mock.patch.object(bridge.rpc, "DiscordRPC", lambda *args, **kwargs: second):
            self.step_at(runner, 0)
            self.assertEqual(len(first.frames), 1)
            first.connected = False
            runner._drop_connection("test: connection lost")
            self.step_at(runner, 1.0)
            self.assertEqual(len(second.frames), 0, "sent before the reconnect delay passed")
            self.step_at(runner, 2.5)
        self.assertEqual(len(second.frames), 1)
        self.assertEqual(second.frames[0]["cmd"], "SET_ACTIVITY")
        self.assertEqual(second.frames[0]["args"]["pid"], 4242)
        self.assertEqual(self.start_of(second.frames[0]), self.start_of(first.frames[0]))

    def test_unknown_creation_time_keeps_a_stable_start(self) -> None:
        client = FakeClient()
        runner = self.make_runner(client, game_window(created_ms=None))
        wall = {"now": 1_800_000_000.0}
        with mock.patch.object(bridge.time, "time", lambda: wall["now"]):
            self.step_at(runner, 0)
            wall["now"] += 15.0
            self.step_at(runner, 15.0)
        self.assertEqual(len(client.frames), 2)
        self.assertEqual(self.start_of(client.frames[0]), 1_800_000_000_000)
        self.assertEqual(self.start_of(client.frames[1]), 1_800_000_000_000)
        warnings = [r for r in self.records if r.levelno == logging.WARNING and "unknown" in r.getMessage()]
        self.assertEqual(len(warnings), 1, [r.getMessage() for r in self.records])

    def test_state_write_failure_is_logged(self) -> None:
        blocker = self.dir / "not-a-directory"
        blocker.write_text("x", encoding="utf-8")
        runner = self.make_runner(None)
        runner.state_path = blocker / "state.json"
        runner.write_state(True)
        runner.write_state(True)
        warnings = [r for r in self.records if r.levelno == logging.WARNING and "cannot write" in r.getMessage()]
        self.assertEqual(len(warnings), 1, [r.getMessage() for r in self.records])

    @staticmethod
    def odd_window(class_name: str = "newGameClass", exe_name: str = "larp.exe") -> detect.WindowInfo:
        return detect.WindowInfo(
            hwnd=5,
            class_name=class_name,
            title="Grand Theft Auto VI",
            pid=4243,
            visible=True,
            width=1920,
            height=1080,
            exe_path=f"C:/Games/{exe_name}",
            exe_name=exe_name,
            created_ms=1_765_000_000_000,
        )

    def test_exe_only_match_is_logged_once_and_still_works(self) -> None:
        runner = self.make_runner(None)
        runner.dry_run = True
        del runner.find_window  # use the real method on the class
        odd = self.odd_window()
        runner.log = mock.MagicMock()
        with mock.patch.object(bridge.detect, "collect_windows", lambda visible_only=False: [odd]):
            self.assertIsNotNone(runner.find_window(), "an allowed exe must match even with an unlisted class")
            self.assertIsNotNone(runner.find_window())
        notes = [call.args for call in runner.log.info.call_args_list if "not in detection.window_class" in str(call.args[0])]
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("newGameClass", str(notes[0]))

    def test_unmatched_game_like_window_is_logged_once(self) -> None:
        runner = self.make_runner(None)
        runner.dry_run = True
        del runner.find_window
        odd = self.odd_window(exe_name="brandnew.exe")
        with mock.patch.object(bridge.detect, "collect_windows", lambda visible_only=False: [odd]):
            self.assertIsNone(runner.find_window())
            self.assertIsNone(runner.find_window())
        warnings = [r for r in self.records if r.levelno == logging.WARNING and "unmatched game-like" in r.getMessage()]
        self.assertEqual(len(warnings), 1, [r.getMessage() for r in self.records])
        self.assertIn("newGameClass", warnings[0].getMessage())


class DryRunStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def status_after_dry_run(self) -> str:
        state_path = self.dir / "state.json"
        logger = logging.getLogger("test.bridge.dryrun-status")
        logger.addHandler(logging.NullHandler())
        runner = bridge.Bridge(
            own_config(),
            dry_run=True,
            once=True,
            pretend=True,
            state_path=state_path,
            stop_path=self.dir / "stop.flag",
            logger=logger,
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(runner.run(), 0)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(bridge.cmd_status(state_path), 0)
        return out.getvalue()

    def test_status_after_dry_run_claims_no_handshake(self) -> None:
        text = self.status_after_dry_run()
        self.assertIn("handshake: dry-run", text)
        self.assertNotIn("handshake: ok", text)

    def test_status_after_exit_says_game_none_detected(self) -> None:
        self.assertIn("game: none detected", self.status_after_dry_run())


class BridgeIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.state = self.dir / "state.json"
        self.stop = self.dir / "stop.flag"

    def write_state(self, pid: int, created_ms: int | None, running: bool = True) -> None:
        data: dict = {"running": running, "pid": pid, "started_at": "2026-01-01T00:00:00"}
        if created_ms is not None:
            data["pid_created_ms"] = created_ms
        self.state.write_text(json.dumps(data), encoding="utf-8")

    def status(self) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(bridge.cmd_status(self.state), 0)
        return out.getvalue()

    def own_created_ms(self) -> int:
        created = detect.process_creation_ms(os.getpid())
        self.assertIsNotNone(created)
        return created  # type: ignore[return-value]

    def test_stop_never_kills_a_reused_pid(self) -> None:
        self.write_state(os.getpid(), self.own_created_ms() + 12345)
        out = io.StringIO()
        with mock.patch.object(bridge.subprocess, "run") as run, mock.patch.object(
            bridge, "STOP_TIMEOUT_SECONDS", 0.3
        ), contextlib.redirect_stdout(out):
            code = bridge.cmd_stop(self.state, self.stop)
        run.assert_not_called()
        self.assertEqual(code, 0)
        self.assertFalse(self.stop.exists(), "a stop flag was left behind")
        self.assertIn("not running", out.getvalue())

    def test_status_reports_a_reused_pid_as_stale(self) -> None:
        self.write_state(os.getpid(), self.own_created_ms() + 12345)
        text = self.status()
        self.assertIn("stale", text)
        self.assertNotIn("bridge: running", text)

    def test_old_state_without_creation_time_is_stale(self) -> None:
        self.write_state(os.getpid(), None)
        text = self.status()
        self.assertIn("stale", text)
        self.assertNotIn("bridge: running", text)

    def test_status_reports_running_only_for_the_recorded_bridge(self) -> None:
        self.write_state(os.getpid(), self.own_created_ms())
        self.assertIn("bridge: running", self.status())

    def test_stop_kills_only_the_recorded_bridge(self) -> None:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            created = detect.process_creation_ms(child.pid)
            self.assertIsNotNone(created)
            self.write_state(child.pid, created)
            with mock.patch.object(bridge, "STOP_TIMEOUT_SECONDS", 1.0), contextlib.redirect_stdout(io.StringIO()):
                code = bridge.cmd_stop(self.state, self.stop)
            self.assertEqual(code, 0)
            child.wait(timeout=5)
            self.assertFalse(self.stop.exists(), "a stop flag was left behind")
        finally:
            if child.poll() is None:
                child.kill()
            child.wait()


def probe_window(
    class_name: str,
    exe_name: str | None = "larp.exe",
    width: int = 1920,
    height: int = 1080,
    visible: bool = True,
    hwnd: int = 123456,
    title: str = "title",
) -> detect.WindowInfo:
    return detect.WindowInfo(
        hwnd=hwnd,
        class_name=class_name,
        title=title,
        pid=4242,
        visible=visible,
        width=width,
        height=height,
        exe_path=f"C:\\Games\\{exe_name}" if exe_name else None,
        exe_name=exe_name,
        created_ms=1,
    )


class ProbeSignalTests(unittest.TestCase):
    """--probe says which signal matched, and names a game-like window it could not match."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.config_path = self.dir / "config.json"
        self.config_path.write_text("{}", encoding="utf-8")

    def probe(self, windows: list[detect.WindowInfo]) -> list[str]:
        def collect(visible_only: bool = False) -> list[detect.WindowInfo]:
            return [w for w in windows if w.visible or not visible_only]

        out = io.StringIO()
        with mock.patch.object(bridge.detect, "collect_windows", collect), contextlib.redirect_stdout(out):
            code = bridge.cmd_probe(self.config_path)
        self.assertEqual(code, 0)
        return out.getvalue().splitlines()

    @staticmethod
    def exe_only(lines: list[str]) -> list[str]:
        return [line for line in lines if line.startswith("-- exe-only match:")]

    @staticmethod
    def unmatched(lines: list[str]) -> list[str]:
        return [line for line in lines if line.startswith("-- unmatched game-like window:")]

    def test_probe_selects_an_exe_only_match_and_names_the_class(self) -> None:
        lines = self.probe([probe_window("SomeNewClass")])
        self.assertTrue(any(line.startswith("-- selected (exe):") for line in lines), lines)
        self.assertEqual(
            self.exe_only(lines), ["-- exe-only match: class 'SomeNewClass' exe=larp.exe 1920x1080 hwnd=123456"]
        )
        self.assertIn('   add "SomeNewClass" to detection.window_class and this match becomes exact', lines)

    def test_probe_names_a_window_that_matches_neither_signal(self) -> None:
        lines = self.probe(
            [probe_window("SomeNewClass", exe_name="brandnew.exe", title="Americas | larp 18 fps")]
        )
        self.assertIn("-- no window matches the detection config", lines)
        self.assertEqual(
            self.unmatched(lines),
            [
                "-- unmatched game-like window: class 'SomeNewClass' exe=brandnew.exe 1920x1080 "
                "hwnd=123456 title='Americas | larp 18 fps'"
            ],
        )
        self.assertIn("   add its class to detection.window_class, or its exe to detection.exe_allow", lines)

    def test_probe_does_not_select_a_denied_exe(self) -> None:
        lines = self.probe([probe_window("SomeNewClass", exe_name="larp-launcher.exe")])
        self.assertIn("-- no window matches the detection config", lines)
        self.assertEqual(self.exe_only(lines), [])
        self.assertFalse(any(line.startswith("-- selected") for line in lines), lines)

    def test_probe_reports_a_listed_class_as_an_exact_match(self) -> None:
        lines = self.probe([probe_window("sgaWindowClass")])
        self.assertTrue(any(line.startswith("-- selected (class+exe):") for line in lines), lines)
        self.assertEqual(self.exe_only(lines), [])

    def test_probe_leaves_a_too_small_window_out(self) -> None:
        lines = self.probe([probe_window("SomeNewClass", width=300, height=200)])
        self.assertEqual(self.exe_only(lines), [])
        self.assertFalse(any(line.startswith("-- selected") for line in lines), lines)

    def test_probe_leaves_hidden_windows_out(self) -> None:
        self.assertEqual(self.exe_only(self.probe([probe_window("SomeNewClass", visible=False)])), [])

    def test_probe_output_is_unchanged_without_signal_notes(self) -> None:
        lines = self.probe([probe_window("Notepad", exe_name="notepad.exe")])
        self.assertEqual(
            lines,
            [
                "123456 | Notepad | 4242 | C:\\Games\\notepad.exe | 1920x1080 | title",
                "-- 1 visible window(s)",
                "-- no window matches the detection config",
            ],
        )


class BaseDirTests(unittest.TestCase):
    """A frozen exe must keep config.json and logs next to the exe, not in the PyInstaller temp folder."""

    def test_frozen_uses_the_executable_folder(self) -> None:
        root = os.path.abspath(os.sep)
        exe = os.path.join(root, "Apps", "GTA6Presence", "GTA6Presence.exe")
        module = os.path.join(root, "src", "presence", "bridge.py")
        self.assertEqual(bridge._base_dir(True, exe, module), Path(exe).parent)

    def test_source_uses_the_module_folder(self) -> None:
        root = os.path.abspath(os.sep)
        exe = os.path.join(root, "Programs", "Python313", "python.exe")
        module = os.path.join(root, "src", "presence", "bridge.py")
        self.assertEqual(bridge._base_dir(False, exe, module), Path(module).parent)


class DefaultProfileTests(unittest.TestCase):
    """No config.json must still be a valid install: the official profile asks nothing of the user."""

    def test_a_missing_config_file_is_not_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = bridge.load_config(Path(tmp) / "config.json")
        self.assertEqual(cfg["profile"], "official")

    def test_the_default_payload_sends_no_name_and_no_assets(self) -> None:
        activity = bridge.build_activity(copy.deepcopy(bridge.CONFIG_DEFAULTS), 1765000000000)
        self.assertNotIn("name", activity)
        self.assertNotIn("assets", activity)

    def test_the_shipped_example_matches_the_built_in_default(self) -> None:
        example = json.loads((Path(bridge.HERE) / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(example["profile"], bridge.CONFIG_DEFAULTS["profile"])
        self.assertEqual(example["detection"]["window_class"], bridge.CONFIG_DEFAULTS["detection"]["window_class"])


if __name__ == "__main__":
    unittest.main()
