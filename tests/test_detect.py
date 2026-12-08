"""Matcher table for detect.py -- no game window required."""

from __future__ import annotations

import os
import sys
import time
import unittest
from dataclasses import replace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import detect  # noqa: E402

LIVE_TITLE = "Americas | larp 27 fps 36.6 ms/frame 12 draws/frame"


def win(**overrides) -> detect.WindowInfo:
    """A plausible game window; each test overrides the field it exercises."""
    base = dict(
        hwnd=100,
        class_name="larp",
        title=LIVE_TITLE,
        pid=4321,
        visible=True,
        width=1920,
        height=1080,
        exe_path=r"C:\games\larp\bin\larp.exe",
        exe_name="larp.exe",
        created_ms=1_700_000_000_000,
    )
    base.update(overrides)
    return detect.WindowInfo(**base)


class MatcherTable(unittest.TestCase):
    def setUp(self) -> None:
        self.config = dict(detect.DETECTION_DEFAULTS)

    def test_live_window_class_is_accepted(self) -> None:
        # Observed on 2026-12-08: the running build exposes sgaWindowClass, not larp.
        window = win(class_name="sgaWindowClass", width=2560, height=1439)
        self.assertIsNone(detect.evaluate(window, self.config))

    def test_launcher_is_denied(self) -> None:
        window = win(exe_name="larp-launcher.exe")
        self.assertEqual(detect.evaluate(window, self.config), "exe_denied")
        self.assertIsNone(detect.select_window([window], self.config).window)

    def test_small_window_is_skipped(self) -> None:
        self.assertEqual(detect.evaluate(win(width=639, height=360), self.config), "too_small(639x360)")
        self.assertEqual(detect.evaluate(win(width=640, height=359), self.config), "too_small(640x359)")
        self.assertIsNone(detect.evaluate(win(width=640, height=360), self.config))

    def test_largest_of_two_wins(self) -> None:
        small = win(hwnd=1, width=1280, height=720)
        large = win(hwnd=2, width=2560, height=1440)
        selection = detect.select_window([small, large], self.config)
        self.assertIs(selection.window, large)
        self.assertEqual(selection.matched, [large, small])

    def test_class_and_exe_both_unknown_is_rejected(self) -> None:
        window = win(class_name="Chrome_WidgetWin_1", exe_name="chrome.exe")
        self.assertEqual(detect.evaluate(window, self.config), "class_and_exe")

    def test_unlisted_class_matches_on_the_exe_signal(self) -> None:
        # The oceandrive tree ships victory.exe and OceanDrive.exe (EVIDENCE row 35);
        # a fork with its own class must still work without a config edit.
        window = win(class_name="SomeForkClass", exe_name="victory.exe")
        self.assertIsNone(detect.evaluate(window, self.config))
        self.assertEqual(detect.match_reason(window, self.config), "exe")

    def test_unlisted_exe_matches_on_the_class_signal(self) -> None:
        # A renamed binary under the engine class: no config edit needed either.
        window = win(class_name="sgaWindowClass", exe_name="whatever.exe")
        self.assertIsNone(detect.evaluate(window, self.config))
        self.assertEqual(detect.match_reason(window, self.config), "class")

    def test_match_reason_names_the_signal(self) -> None:
        self.assertEqual(detect.match_reason(win(), self.config), "class+exe")
        self.assertEqual(detect.match_reason(win(class_name="X"), self.config), "exe")
        self.assertEqual(detect.match_reason(win(exe_name="foo.exe"), self.config), "class")
        self.assertIsNone(detect.match_reason(win(class_name="X", exe_name="foo.exe"), self.config))

    def test_stem_match_allows_forks_and_rejects_lookalikes(self) -> None:
        neutral = "SomeForkClass"
        self.assertIsNone(detect.evaluate(win(class_name=neutral, exe_name="larp-g1.exe"), self.config))
        self.assertIsNone(detect.evaluate(win(class_name=neutral, exe_name="LARP.EXE"), self.config))
        self.assertEqual(detect.evaluate(win(class_name=neutral, exe_name="notlarp.exe"), self.config), "class_and_exe")
        self.assertEqual(detect.evaluate(win(class_name=neutral, exe_name="larp.exe.bak"), self.config), "class_and_exe")

    def test_deny_list_beats_a_class_match(self) -> None:
        window = win(class_name="sgaWindowClass", exe_name="larp-launcher.exe")
        self.assertEqual(detect.evaluate(window, self.config), "exe_denied")

    def test_hidden_window_is_skipped(self) -> None:
        self.assertEqual(detect.evaluate(win(visible=False), self.config), "not_visible")

    def test_unknown_executable_is_not_trusted(self) -> None:
        self.assertEqual(detect.evaluate(win(exe_name=None, exe_path=None), self.config), "exe_unknown")

    def test_caption_regex_is_opt_in(self) -> None:
        self.assertIsNone(detect.evaluate(win(title="something else"), self.config))
        strict = dict(self.config, caption_regex="Grand Theft Auto|GTA")
        self.assertEqual(detect.evaluate(win(title="Americas | larp 27 fps"), strict), "caption_mismatch")
        self.assertIsNone(detect.evaluate(win(title="Grand Theft Auto VI"), strict))

    def test_string_window_class_is_still_accepted(self) -> None:
        legacy = dict(self.config, window_class="larp")
        self.assertIsNone(detect.evaluate(win(class_name="larp"), legacy))
        # sgaWindowClass is not in the legacy list, but the exe signal still matches.
        self.assertIsNone(detect.evaluate(win(class_name="sgaWindowClass"), legacy))
        self.assertEqual(
            detect.evaluate(win(class_name="sgaWindowClass", exe_name="unknown.exe"), legacy), "class_and_exe"
        )

    def test_selection_reports_rejections(self) -> None:
        selection = detect.select_window([win(class_name="IME", width=0, height=0), win()], self.config)
        self.assertIsNotNone(selection.window)
        self.assertEqual(selection.rejected[0][1], "too_small(0x0)")


class GameLikeUnmatched(unittest.TestCase):
    """Reporting only: a game-looking window that matches neither signal."""

    def setUp(self) -> None:
        self.config = dict(detect.DETECTION_DEFAULTS)

    def test_names_a_game_like_window_that_matches_neither_signal(self) -> None:
        wanted = win(hwnd=1, class_name="newGameClass", exe_name="newgame.exe")
        bigger = win(hwnd=2, class_name="otherNewClass", exe_name="other.exe", width=2560, height=1440)
        windows = [
            wanted,
            bigger,
            win(hwnd=3, class_name="newGameClass", exe_name="larp-launcher.exe"),
            win(hwnd=4, class_name="newGameClass", exe_name="notepad.exe", title="Untitled - Notepad"),
            win(hwnd=5, class_name="newGameClass", exe_name="newgame.exe", width=300, height=200),
            win(hwnd=6, class_name="newGameClass", exe_name="newgame.exe", visible=False),
            win(hwnd=7, class_name="larp", exe_name="larp.exe"),  # matches: excluded
            win(hwnd=8, class_name="newGameClass", exe_name=None, exe_path=None),
        ]
        result = detect.game_like_unmatched(windows, self.config)
        self.assertEqual(result, [bigger, wanted])

    def test_a_window_that_matches_a_signal_is_not_reported(self) -> None:
        windows = [win(class_name="sgaWindowClass", exe_name="weird.exe"), win(class_name="X", exe_name="victory.exe")]
        self.assertEqual(detect.game_like_unmatched(windows, self.config), [])

    def test_a_non_game_title_is_not_reported(self) -> None:
        window = win(title="Untitled - Notepad", class_name="Notepad", exe_name="notepad.exe")
        self.assertEqual(detect.game_like_unmatched([window], self.config), [])


class ProcessFacts(unittest.TestCase):
    """Reads the live process table: these are observations, not fixtures."""

    def test_own_image_path(self) -> None:
        path = detect.process_image_path(os.getpid())
        self.assertIsNotNone(path)
        self.assertTrue(os.path.basename(path).lower().startswith("python"))

    def test_own_creation_time_is_plausible(self) -> None:
        created = detect.process_creation_ms(os.getpid())
        self.assertIsInstance(created, int)
        now = int(time.time() * 1000)
        self.assertLessEqual(created, now)
        self.assertGreater(created, 1_500_000_000_000)  # after 2017-07

    def test_unknown_pid_returns_none(self) -> None:
        self.assertIsNone(detect.process_image_path(0xFFFF_FFF0))

    def test_collect_windows_returns_dataclasses(self) -> None:
        windows = detect.collect_windows(visible_only=True)
        self.assertIsInstance(windows, list)
        self.assertTrue(all(isinstance(item, detect.WindowInfo) for item in windows))


class ProbeFormat(unittest.TestCase):
    def test_probe_line_has_six_fields(self) -> None:
        # The live title contains " | " itself, so the title must stay verbatim
        # in the last field instead of being split apart.
        lines = detect.probe_lines([win()])
        self.assertEqual(len(lines), 1)
        parts = lines[0].split(" | ", 5)
        self.assertEqual(len(parts), 6)
        self.assertEqual(parts[0], "100")
        self.assertEqual(parts[1], "larp")
        self.assertEqual(parts[3], r"C:\games\larp\bin\larp.exe")
        self.assertEqual(parts[4], "1920x1080")
        self.assertEqual(parts[5], LIVE_TITLE)

    def test_describe_is_single_line(self) -> None:
        self.assertNotIn("\n", detect.describe(win()))


if __name__ == "__main__":
    unittest.main()
