"""Тесты настроек пилота: клавиша рации и авто-стоп записи."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import preferences  # noqa: E402


class SettingsTest(unittest.TestCase):
    def test_hotkey_normalization(self):
        self.assertEqual(preferences.normalize_hotkey("F2"), "f2")
        self.assertEqual(preferences.normalize_hotkey("  Caps   Lock "), "caps lock")
        self.assertEqual(preferences.normalize_hotkey(""), "f1")
        self.assertEqual(preferences.normalize_hotkey("q"), "f1")
        self.assertEqual(preferences.hotkey_label("page up"), "Page Up")

    def test_vad_silence_normalization(self):
        self.assertEqual(preferences.normalize_vad_silence("1,5"), "1.5")
        self.assertEqual(preferences.normalize_vad_silence("OFF"), "off")
        self.assertEqual(preferences.normalize_vad_silence("7"), "1.5")
        self.assertEqual(preferences.vad_silence_seconds("off"), 0.0)
        self.assertEqual(preferences.vad_silence_seconds("2.5"), 2.5)

    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            preferences.save_settings(
                {
                    "browser": "chrome",
                    "hotkey": "f9",
                    "vad_silence": "2.5",
                    "microphone": "auto",
                },
                tmp,
            )
            loaded = preferences.load_settings(tmp)
            self.assertEqual(loaded["hotkey"], "f9")
            self.assertEqual(loaded["vad_silence"], "2.5")
            self.assertEqual(loaded["browser"], "chrome")
            payload = json.loads(
                (Path(tmp) / "data" / "settings.json").read_text(encoding="utf-8")
            )
            self.assertEqual(payload["hotkey"], "f9")
            self.assertIn("vad_silence", payload)

    def test_invalid_values_fall_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            preferences.save_settings({"hotkey": "ctrl+q", "vad_silence": "9"}, tmp)
            loaded = preferences.load_settings(tmp)
            self.assertEqual(loaded["hotkey"], "f1")
            self.assertEqual(loaded["vad_silence"], "1.5")

    def test_reads_file_with_bom(self):
        """Блокнот сохраняет JSON с BOM — настройки не должны откатываться к дефолтам."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data" / "settings.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"hotkey": "f7", "wake_word": "on", "festive_theme": "on"}
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8-sig")
            loaded = preferences.load_settings(tmp)
            self.assertEqual(loaded["hotkey"], "f7")
            self.assertEqual(loaded["wake_word"], "on")
            self.assertEqual(loaded["festive_theme"], "on")

    def test_new_keys_are_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            preferences.save_settings(
                {"wake_sensitivity": "quiet", "festive_theme": "off"}, tmp
            )
            loaded = preferences.load_settings(tmp)
            self.assertEqual(loaded["wake_sensitivity"], "quiet")
            self.assertEqual(loaded["festive_theme"], "off")


if __name__ == "__main__":
    unittest.main()
