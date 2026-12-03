"""Run with:  QT_QPA_PLATFORM=offscreen python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ["SS_USERDATA"] = TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import numpy as np
import soundfile as sf
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from scripts import custom_processing_dialog as dialog
from scripts import mastering as m
from scripts.presets import platform_presets
from scripts.recommender import recommend_gain
from scripts.utils import analyze_loudness
from ui_main import MasteringApp

APP = QApplication.instance() or QApplication([])


def signal(rate, seconds=4):
    rng = np.random.default_rng(1)
    t = np.arange(int(rate * seconds)) / rate
    x = 0.25 * np.sin(2 * np.pi * 110 * t) + 0.1 * np.sin(2 * np.pi * 997 * t)
    x = np.stack([x, 0.8 * x], axis=1) + rng.normal(0, 0.03, (len(t), 2))
    x[:: rate // 3] = 0.98                      # sharp transients
    return np.clip(x, -1, 1)


def wav(name, subtype="PCM_16", rate=44100, data=None):
    path = os.path.join(TMP, name + ".wav")
    sf.write(path, signal(rate) if data is None else data, rate, subtype=subtype)
    return path


def run(path, platform, fx=True, gain=0.0, comp=False):
    return m.master_audio(path, gain, fx, fx, fx, platform, lambda v: None, use_compressor=comp)


class ChainTest(unittest.TestCase):
    def test_all_inputs_and_presets(self):
        for subtype in ("PCM_16", "PCM_24", "PCM_32", "FLOAT"):
            for rate in (44100, 48000, 96000):
                src = wav(f"{subtype}_{rate}", subtype, rate)
                for name, preset in platform_presets.items():
                    for amount in (-10, 10):
                        with self.subTest(subtype=subtype, rate=rate, preset=name, amount=amount):
                            dialog.save_settings_to_file(dict(eq=amount, width=amount, saturation=amount))
                            _, out, _ = run(src, name, comp=amount > 0)
                            self.assertEqual(out.rate, preset["sample_rate"])
                            self.assertAlmostEqual(len(out.data) / out.rate, 4, delta=0.01)
                            for fmt in ("wav", "flac"):
                                path = os.path.join(TMP, "out." + fmt)
                                m.export_audio(out, path, fmt)
                                self.assertEqual(sf.info(path).subtype, f"PCM_{preset['bit_depth']}")
                            data, sr = sf.read(path, dtype="float64")
                            self.assertLessEqual(m.true_peak_db(data), -0.99)
                            self.assertAlmostEqual(analyze_loudness(data, sr), preset["target_lufs"], delta=0.5)

    def test_no_wraparound(self):
        dialog.save_settings_to_file(dict(eq=0, width=0, saturation=0))
        for subtype in ("PCM_16", "PCM_24", "PCM_32"):
            x = signal(44100)
            _, out, _ = run(wav("wrap", subtype, data=x), "Apple Music", fx=False)
            loud = np.abs(x[:, 0]) > 0.5
            self.assertTrue(np.all(np.sign(out.data[loud, 0]) == np.sign(x[loud, 0])))

    def test_compressor_is_optional(self):
        t = np.arange(44100 * 8) / 44100
        x = np.sin(2 * np.pi * 220 * t) * np.where(t < 4, 0.03, 0.3)
        path = wav("comp", data=np.stack([x, x], axis=1))
        def step(**kw):
            out = m.master_audio(path, 0.0, False, False, False, "Spotify", lambda v: None, **kw)[1]
            half = len(out.data) // 2
            return 20 * np.log10(out.data[half:].std() / out.data[:half].std())
        self.assertAlmostEqual(step(), 20.0, delta=0.5)                 # default: dynamics kept
        self.assertLess(step(use_compressor=True), 12.0)

    def test_mp3(self):
        _, out, _ = run(wav("mp3src"), "Spotify")
        path = os.path.join(TMP, "out.mp3")
        m.export_audio(out, path, "mp3")
        self.assertGreater(os.path.getsize(path), 10000)

    def test_dither(self):
        q = m.quantize(np.full((10000, 2), 0.3 / 32768), 16, seed=1)
        self.assertGreater(len(np.unique(q)), 1)
        self.assertAlmostEqual(q.mean() * 32768, 0.3, delta=0.05)

    def test_bad_input(self):
        cases = {
            "mono": np.zeros(44100) + 0.1,
            "silent": np.zeros((44100, 2)),
            "short": signal(44100, 0.1),
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                run(wav(name, data=data), "Spotify")

    def test_recommend_uses_file_rate(self):
        path = wav("rec", "PCM_24", 96000)
        data, sr = sf.read(path)
        self.assertAlmostEqual(recommend_gain(path, "Spotify")["current_lufs"],
                               analyze_loudness(data, sr), places=4)

    def test_broken_settings(self):
        for text in ("not json", "[1]", '{"eq": 99}', '{"eq": "x"}'):
            with open(dialog.CUSTOM_FILE, "w") as f:
                f.write(text)
            s = dialog.load_settings_from_file()
            self.assertEqual(set(s), {"eq", "width", "saturation"})
            self.assertLessEqual(abs(s["eq"]), 10)


def wait(condition, timeout=60):
    end = time.time() + timeout
    while not condition():
        APP.processEvents()
        time.sleep(0.01)
        if time.time() > end:
            raise AssertionError("timeout")


class UiTest(unittest.TestCase):
    def setUp(self):
        dialog.save_settings_to_file(dict(eq=2, width=2, saturation=2))
        self.win = MasteringApp()

    def tearDown(self):
        self.win.close()

    def test_master_preview_and_save(self):
        self.win.entry_file.setText(wav("ui", "PCM_24", 48000))
        self.win.apply_recommended_gain()
        self.win.entry_gain.setText("0")
        self.win.platform_selector.setCurrentText("Apple Music")
        self.win.process_audio()
        wait(lambda: self.win.button_save.isEnabled() and self.win.button_browse.isEnabled())
        self.assertIn("Perfect", self.win.hint_label.text())
        player = self.win._comparison_player
        self.assertAlmostEqual(len(player._orig), len(player._mast), delta=2)
        out = os.path.join(TMP, "saved.wav")
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(out, "")):
            self.win.save_output()
        wait(lambda: "Saved!" in self.win.button_save.text())
        with open(os.path.join(TMP, "saved_metadata.json")) as f:
            meta = json.load(f)
        self.assertEqual(meta["platform"], "Apple Music")
        self.assertFalse(meta["compressor"])
        self.assertLess(meta["peak_before"], 0.1)
        self.assertLessEqual(meta["true_peak_after"], -0.99)

    def test_compressor_controls_gain(self):
        w = self.win
        self.assertFalse(w.cb_comp.isChecked())
        self.assertFalse(w.entry_gain.isEnabled())
        w.set_inputs_enabled(False)
        w.set_inputs_enabled(True)
        self.assertFalse(w.button_auto.isEnabled())
        w.cb_comp.setChecked(True)
        self.assertTrue(w.entry_gain.isEnabled() and w.button_auto.isEnabled())

    def test_error_popup(self):
        self.win.entry_file.setText(wav("uimono", data=np.zeros(44100) + 0.1))
        with mock.patch.object(QMessageBox, "critical") as popup:
            self.win.process_audio()
            wait(lambda: popup.called and self.win.button_browse.isEnabled())
        self.assertIn("stereo", popup.call_args[0][2])
        with mock.patch.object(QMessageBox, "critical") as popup:
            self.win.apply_recommended_gain()
        self.assertTrue(popup.called)

    def test_language_and_dialog(self):
        self.win.combo_lang.setCurrentIndex(1)
        self.win.combo_lang.setCurrentIndex(0)
        d = dialog.CustomSettingsPopup()
        d.slider_eq.setValue(4)
        d.save_and_close()
        self.assertEqual(dialog.load_settings_from_file()["eq"], 4)


if __name__ == "__main__":
    unittest.main()
