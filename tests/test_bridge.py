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
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bridge  # noqa: E402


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
        self.assertIsNotNone(state["game"])
        self.assertEqual(state["game"]["pid"], frames[0]["args"]["pid"])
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


if __name__ == "__main__":
    unittest.main()
