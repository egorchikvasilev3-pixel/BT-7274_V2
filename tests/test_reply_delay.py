"""Тесты паузы перед ответом БТ."""

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import main  # noqa: E402
import preferences  # noqa: E402


class ReplyDelaySettingsTest(unittest.TestCase):
    def test_defaults_and_ranges(self):
        self.assertEqual(preferences.reply_delay_range("auto"), (1.0, 2.5))
        self.assertIsNone(preferences.reply_delay_range("off"))
        self.assertEqual(preferences.reply_delay_range("1.5"), (1.5, 1.5))
        self.assertEqual(preferences.reply_delay_range("2.5"), (2.5, 2.5))

    def test_invalid_falls_back_to_auto(self):
        self.assertEqual(preferences.normalize_reply_delay("что-то"), "auto")
        self.assertEqual(preferences.reply_delay_range("что-то"), (1.0, 2.5))
        self.assertEqual(preferences.normalize_reply_delay("OFF"), "off")

    def test_labels(self):
        self.assertIn("1.0–2.5", preferences.reply_delay_label("auto"))


class ReplyDelayRuntimeTest(unittest.TestCase):
    def test_auto_sampling_within_bounds(self):
        with mock.patch.object(
            main.preferences, "load_settings", return_value={"reply_delay": "auto"}
        ):
            for _ in range(30):
                delay = main.BT7274Controller._reply_delay_seconds(None)
                self.assertGreaterEqual(delay, 1.0)
                self.assertLessEqual(delay, 2.5)

    def test_fixed_value_and_off(self):
        with mock.patch.object(
            main.preferences, "load_settings", return_value={"reply_delay": "1.5"}
        ):
            self.assertEqual(main.BT7274Controller._reply_delay_seconds(None), 1.5)
        with mock.patch.object(
            main.preferences, "load_settings", return_value={"reply_delay": "off"}
        ):
            self.assertEqual(main.BT7274Controller._reply_delay_seconds(None), 0.0)

    def test_pause_waits(self):
        class Fake:
            _closing = False
            _state = main.AgentState.IDLE

        started = time.monotonic()
        self.assertTrue(main.BT7274Controller._await_reply_pause(Fake(), 0.15))
        self.assertGreaterEqual(time.monotonic() - started, 0.13)

    def test_pause_interrupted_by_listening(self):
        class Fake:
            _closing = False
            _state = main.AgentState.LISTENING

        started = time.monotonic()
        self.assertFalse(main.BT7274Controller._await_reply_pause(Fake(), 1.5))
        self.assertLess(time.monotonic() - started, 0.5)

    def test_zero_delay_skips(self):
        self.assertTrue(main.BT7274Controller._await_reply_pause(object(), 0.0))


if __name__ == "__main__":
    unittest.main()
