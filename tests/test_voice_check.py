"""Тесты tools/voice_check.py: разбор форматов WAV и устойчивость к битым файлам."""

import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
for folder in (ROOT, TOOLS):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import voice_check  # noqa: E402


def write_wav(path: Path, samples: np.ndarray, rate: int, width: int = 2, channels: int = 1) -> None:
    if channels > 1:
        samples = np.repeat(samples, channels)
    if width == 2:
        payload = np.clip(samples * 32767, -32768, 32767).astype(np.int16).tobytes()
    elif width == 3:
        ints = np.clip(samples * 8388607, -8388608, 8388607).astype(np.int32)
        raw = ints.astype("<i4").tobytes()
        payload = b"".join(raw[i : i + 3] for i in range(0, len(raw), 4))
    else:
        raise ValueError(width)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(width)
        handle.setframerate(rate)
        handle.writeframes(payload)


class LoadWavTest(unittest.TestCase):
    def test_mono_pcm16(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mono.wav"
            t = np.linspace(0, 0.5, 11025, endpoint=False)
            write_wav(path, 0.5 * np.sin(2 * np.pi * 220 * t), 22050)
            samples, rate = voice_check.load_wav(path)
            self.assertEqual(rate, 22050)
            self.assertEqual(samples.size, 11025)
            self.assertAlmostEqual(float(np.abs(samples).max()), 0.5, delta=0.01)

    def test_pcm24_is_scaled_correctly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wide.wav"
            t = np.linspace(0, 0.5, 11025, endpoint=False)
            write_wav(path, 0.5 * np.sin(2 * np.pi * 220 * t), 22050, width=3)
            samples, _ = voice_check.load_wav(path)
            self.assertAlmostEqual(float(np.abs(samples).max()), 0.5, delta=0.01)
            self.assertLess(float(np.sqrt(np.mean(samples**2))), 0.5)

    def test_stereo_is_downmixed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "stereo.wav"
            t = np.linspace(0, 1.0, 22050, endpoint=False)
            write_wav(path, 0.6 * np.sin(2 * np.pi * 150 * t), 22050, channels=2)
            samples, rate = voice_check.load_wav(path)
            self.assertEqual(samples.size, 22050)
            # Без сведения каналов F0 удваивался бы (чередование семплов).
            self.assertAlmostEqual(voice_check.median_f0(samples, rate), 150.0, delta=6.0)


class RobustnessTest(unittest.TestCase):
    def test_empty_file_does_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.wav"
            write_wav(path, np.zeros(0, dtype=np.float32), 22050)
            data = voice_check.check(path, None, False)
            self.assertEqual(float(data["duration"]), 0.0)  # type: ignore[arg-type]
            self.assertEqual(float(data["f0"]), 0.0)  # type: ignore[arg-type]
            self.assertEqual(data["bands"], (0.0, 0.0, 0.0, 0.0, 0.0))  # type: ignore[comparison-overlap]

    def test_corrupt_file_raises_readable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.wav"
            path.write_bytes(b"not a riff file at all")
            with self.assertRaises(Exception):
                voice_check.check(path, None, False)

    def test_main_survives_corrupt_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.wav"
            t = np.linspace(0, 0.3, 6615, endpoint=False)
            write_wav(good, 0.4 * np.sin(2 * np.pi * 200 * t), 22050)
            bad = Path(tmp) / "bad.wav"
            bad.write_bytes(b"broken")
            code = voice_check.main(["--no-asr", str(good), str(bad)])
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
