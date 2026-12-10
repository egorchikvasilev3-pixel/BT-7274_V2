"""Тесты самодиагностики и отчёта о проблеме."""

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import diagnostics  # noqa: E402


class DiagnosticsTest(unittest.TestCase):
    def _fixture(self, base: Path) -> None:
        (base / "logs").mkdir(parents=True)
        (base / "data").mkdir(parents=True)
        (base / "logs" / "bt7274.log").write_text("log line\n", encoding="utf-8")
        (base / "logs" / "voice_server.log").write_text("voice line\n", encoding="utf-8")
        (base / "data" / "settings.json").write_text(
            json.dumps({"hotkey": "f1"}), encoding="utf-8"
        )
        # Приватные данные, которые НЕ должны попасть в отчёт.
        (base / "chat_history.txt").write_text("ПИЛОТ: секрет\n", encoding="utf-8")
        (base / "data" / "notes.txt").write_text("личная заметка\n", encoding="utf-8")

    def test_report_contains_logs_and_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._fixture(base)
            target = diagnostics.build_report(
                base_dir=base,
                report_dir=base / "reports",
                report=diagnostics.Report(checks=[]),
            )
            self.assertTrue(target.exists())
            with zipfile.ZipFile(target) as archive:
                names = set(archive.namelist())
                self.assertIn("summary.json", names)
                self.assertIn("logs/bt7274.log", names)
                self.assertIn("logs/voice_server.log", names)
                self.assertIn("data/settings.json", names)
                summary = json.loads(archive.read("summary.json").decode("utf-8"))
                self.assertIn("system", summary)
                self.assertIn("checks", summary)

    def test_report_excludes_private_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._fixture(base)
            target = diagnostics.build_report(
                base_dir=base,
                report_dir=base / "reports",
                report=diagnostics.Report(checks=[]),
            )
            with zipfile.ZipFile(target) as archive:
                names = " ".join(archive.namelist())
                self.assertNotIn("chat_history", names)
                self.assertNotIn("notes.txt", names)

    def test_asr_detects_local_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            weights = base / "models" / "whisper" / "models--Systran--faster-whisper-small" / "snapshots" / "abc" / "model.bin"
            weights.parent.mkdir(parents=True)
            with weights.open("wb") as handle:
                handle.seek(11 * 1024 * 1024)
                handle.write(b"\0")
            check = diagnostics.check_asr(base)
            self.assertTrue(check.ok, check.detail)
            self.assertIn("МБ", check.detail)

    def test_asr_missing_model_reports_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            check = diagnostics.check_asr(Path(tmp))
            self.assertFalse(check.ok)
            self.assertTrue(check.hint)

    def test_corrupted_settings_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "data").mkdir()
            (base / "data" / "settings.json").write_text("{ broken", encoding="utf-8")
            check = diagnostics.check_settings_file(base)
            self.assertFalse(check.ok)
            self.assertIn("повреждён", check.detail)

    def test_report_ok_property(self):
        report = diagnostics.Report(
            checks=[
                diagnostics.Check("a", "A", True, "ok"),
                diagnostics.Check("b", "B", False, "bad"),
            ]
        )
        self.assertFalse(report.ok)
        self.assertEqual(len(report.failed), 1)


if __name__ == "__main__":
    unittest.main()
