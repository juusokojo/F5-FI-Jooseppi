"""Tests for scripts/voxcpm_koe.py with the fake engine: no model, no GPU."""
import json
import os
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import voxcpm_koe as koe  # noqa: E402

LINES_FILE = os.path.join(koe.ROOT, "slurm", "voxcpm-koe-repliikit.json")


def write(path, data):
    with open(path, "w", encoding="utf-8") as f:
        f.write(data if isinstance(data, str) else json.dumps(data))


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        for name in ("a.wav", "b.wav"):
            write(os.path.join(self.d, name), "x")
        write(os.path.join(self.d, "a.txt"), "Viitteen sanat.")
        self.voices = os.path.join(self.d, "voices.json")
        write(self.voices, {"voices": {"Justiina": {"emotions": {
            "k3_a": {"ref": os.path.join(self.d, "a.wav")},
            "K6_a": {"ref": os.path.join(self.d, "b.wav"), "ref_text": "Annettu teksti."}}}}})
        self.lines_path = os.path.join(self.d, "lines.json")

    def tearDown(self):
        self.tmp.cleanup()

    def lines(self, rows):
        write(self.lines_path, {"repliikit": rows})
        return koe.load_lines(self.lines_path)


class TestInput(Setup):
    def test_shipped_lines_are_valid(self):
        lines = koe.load_lines(LINES_FILE)
        self.assertEqual({r["aani"] for r in lines}, {"justiina", "valdemar"})
        self.assertTrue(all(r["lauseet"] for r in lines))

    def test_refs_come_from_registry_with_text_from_file_or_field(self):
        lines = self.lines([{"id": "x", "aani": "Justiina", "viite": "k3_a", "lauseet": ["Hei."]},
                            {"id": "y", "aani": "justiina", "viite": "k6_a", "lauseet": ["Moi."]}])
        refs = koe.load_refs(self.voices, lines)
        self.assertEqual(refs[("justiina", "k3_a")][1], "Viitteen sanat.")
        self.assertEqual(refs[("justiina", "k6_a")][1], "Annettu teksti.")

    def test_unknown_clip_names_the_available_ones(self):
        lines = self.lines([{"id": "x", "aani": "justiina", "viite": "k9_a", "lauseet": ["Hei."]}])
        with self.assertRaises(SystemExit) as cm:
            koe.load_refs(self.voices, lines)
        self.assertIn("k3_a", str(cm.exception))

    def test_duplicate_id_and_bad_sentences_fail(self):
        with self.assertRaises(SystemExit):
            self.lines([{"id": "x", "aani": "a", "viite": "b", "lauseet": ["Hei."]}] * 2)
        with self.assertRaises(SystemExit):
            self.lines([{"id": "x", "aani": "a", "viite": "b", "lauseet": "Hei."}])


class TestRun(Setup):
    def test_fake_run_writes_wavs_and_summary(self):
        lines = self.lines([{"id": "x", "aani": "justiina", "viite": "k3_a", "lauseet": ["Hei.", "Mitä kuuluu?"]}])
        refs = koe.load_refs(self.voices, lines)
        out = os.path.join(self.d, "out")
        summary = koe.run_engine("fake", koe.FakeEngine(None), lines, refs, out, log=lambda m: None)
        wave, sr = sf.read(os.path.join(out, "fake", "x.wav"))
        expected = 0.02 * (len("Hei.") + len("Mitä kuuluu?")) + koe.SENTENCE_PAUSE_S
        self.assertAlmostEqual(len(wave) / sr, expected, places=2)
        with open(os.path.join(out, "fake", "tulos.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual(saved["tulokset"]["x"]["wav"], "fake/x.wav")
        self.assertEqual(len(saved["tulokset"]["x"]["lauseet_s"]), 2)
        self.assertEqual(saved["repliikit"], summary["repliikit"])
        self.assertLessEqual(saved["alku"], saved["loppu"])

    def test_level_matches_loudness_and_caps_peak(self):
        quiet = 0.01 * np.sin(np.linspace(0, 200, 24000)).astype(np.float32)
        out = koe.level(quiet)
        self.assertAlmostEqual(20 * np.log10(np.sqrt(np.mean(out ** 2))), koe.TARGET_RMS_DB, places=1)
        spiky = np.zeros(24000, np.float32)
        spiky[100] = 0.001
        self.assertLessEqual(np.max(np.abs(koe.level(spiky))), koe.PEAK_MAX + 1e-6)
        self.assertEqual(koe.level(np.zeros(10, np.float32)).tolist(), [0.0] * 10)


if __name__ == "__main__":
    unittest.main()
