"""Tests for scene audio timing (scripts/kohtausaanet.py). No model, no Whisper: heard words are made up.

    .venv/bin/python -m unittest discover tests
"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import kohtausaanet as k  # noqa: E402


def heard(text, word_s=0.5, start=0.2):
    """Whisper-like words for `text`, one every word_s seconds."""
    return [{"word": w, "start": round(start + n * word_s, 3), "end": round(start + (n + 1) * word_s, 3)}
            for n, w in enumerate(text.split())]


class Anchors(unittest.TestCase):
    def test_exact(self):
        text = "Tässä videossa otat käyttöön kameran. Opit painikkeiden logiikan."
        r = k.find_anchor(text, "Opit", 1, heard(text))
        self.assertEqual((r["tila"], r["aika_s"]), (k.FOUND, 0.2 + 5 * 0.5))

    def test_occurrence(self):
        text = "Kun laite on valmis, paina. Kun valo palaa, odota."
        r = k.find_anchor(text, "Kun", 2, heard(text))
        self.assertEqual(r["aika_s"], 0.2 + 5 * 0.5)

    def test_spelling_written_for_the_model(self):
        # the model is given "rek-painike", Whisper writes "REC-painike"
        text = "Alarivin keskimmäinen painike on rek-painike. Painike aloittaa tallennuksen."
        r = k.find_anchor(text, "rek-painike", 1, heard("Alarivin keskimmäinen painike on REC-painike. Painike "
                                                        "aloittaa tallennuksen."))
        self.assertEqual((r["tila"], r["aika_s"], r["kuultu"]), (k.CHECK, 0.2 + 4 * 0.5, "REC-painike."))

    def test_split_differently(self):
        text = "Oikeanpuoleinen setting-eksit-painike avaa asetukset."
        r = k.find_anchor(text, "setting-eksit-painike", 1, heard("Oikeanpuoleinen Setting Exit -painike avaa "
                                                                   "asetukset."))
        self.assertEqual((r["tila"], r["aika_s"]), (k.CHECK, 0.7))

    def test_joined_by_whisper(self):
        text = "Rek-painike poistaa kortilta kaiken."
        r = k.find_anchor(text, "Rek-painike", 1, heard("Rekpainike poistaa kortilta kaiken."))
        self.assertEqual((r["tila"], r["aika_s"]), (k.CHECK, 0.2))

    def test_misheard_is_missing(self):
        text = "Valitse ylimmällä painikkeella käyttämäsi paristotyyppi."
        r = k.find_anchor(text, "käyttämäsi", 1, heard("Valitse ylimmällä painikkeella omasi paristotyyppi."))
        self.assertEqual((r["tila"], r["aika_s"]), (k.MISSING, None))

    def test_dropped_is_missing(self):
        text = "Aseta aika huolella, sillä laite merkitsee ajan."
        r = k.find_anchor(text, "laite", 1, heard("Aseta aika huolella, sillä merkitsee ajan."))
        self.assertEqual((r["tila"], r["aika_s"]), (k.MISSING, None))

    def test_not_in_text(self):
        r = k.find_anchor("Kun valo palaa.", "Kun", 2, heard("Kun valo palaa."))
        self.assertEqual(r["tila"], k.MISSING)


class Loudness(unittest.TestCase):
    SR = 24000

    def sine(self, amp, s=3.0, f=997.0):
        t = np.arange(int(s * self.SR)) / self.SR
        return amp * np.sin(2 * np.pi * f * t)

    def test_reference_tone(self):
        # BS.1770: a 997 Hz sine at 0 dBFS peak reads -3.01 LUFS
        self.assertAlmostEqual(k.loudness(self.sine(1.0), self.SR), -3.01, delta=0.1)  # the filter is specified at 48 kHz; at 24 kHz it reads ~0.05 dB lower

    def test_silence_is_gated(self):
        quiet = np.concatenate([self.sine(0.1), np.zeros(self.SR * 8)])
        self.assertAlmostEqual(k.loudness(quiet, self.SR), k.loudness(self.sine(0.1), self.SR), delta=0.3)  # blocks across the edge

    def test_common_level(self):
        waves = [self.sine(0.05), self.sine(0.3)]
        gains, level = k.common_gains(waves, self.SR)
        after = [k.loudness(w * g, self.SR) for w, g in zip(waves, gains)]
        self.assertAlmostEqual(after[0], after[1], delta=0.01)
        self.assertAlmostEqual(level, k.TARGET_LUFS, delta=0.01)

    def test_peak_lowers_all(self):
        spiky = self.sine(0.01)
        spiky[100] = 1.0  # one loud click: it may not pass PEAK_DBFS
        gains, level = k.common_gains([spiky, self.sine(0.3)], self.SR)
        self.assertLess(level, k.TARGET_LUFS)
        self.assertLessEqual(20 * np.log10(np.max(np.abs(spiky * gains[0]))), k.PEAK_DBFS + 1e-6)


class Json(unittest.TestCase):
    def test_numpy_numbers(self):
        import json
        data = {"a": np.float32(-16.5), "b": [np.float64(1.25), {"c": np.int64(3)}], "d": np.bool_(True),
                "e": np.arange(2, dtype=np.int64), "f": (np.float32(0.5),), "g": "teksti", "h": None}
        out = json.loads(json.dumps(k.to_json(data)))
        self.assertEqual(out, {"a": -16.5, "b": [1.25, {"c": 3}], "d": True, "e": [0, 1], "f": [0.5], "g": "teksti",
                               "h": None})

    def test_peak_limited_level_is_plain(self):
        # the run that crashed: float32 audio, level set by a peak
        sr = 24000
        t = np.arange(sr * 2) / sr
        spiky = (0.01 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
        spiky[100] = 1.0
        gains, level = k.common_gains([spiky], sr)
        self.assertLess(level, k.TARGET_LUFS)
        self.assertIs(type(level), float)
        self.assertTrue(all(type(g) is float for g in gains))


class Sentences(unittest.TestCase):
    def test_split(self):
        self.assertEqual(k.sentences("Valitse äs-dee formät -toiminto. Rek-painike poistaa kaiken. Kun näytöllä "
                                     "lukee dan, kortti on valmis."),
                         ["Valitse äs-dee formät -toiminto.", "Rek-painike poistaa kaiken.",
                          "Kun näytöllä lukee dan, kortti on valmis."])


if __name__ == "__main__":
    unittest.main()
