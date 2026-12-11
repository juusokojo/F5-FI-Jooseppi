"""Scripts use the service-or-local backend (palvelu.valitse_tausta) instead of loading the model themselves.

No model, no SSH, no Whisper: the backend is a fake that writes a short tone.

    .venv/bin/python -m unittest tests.test_liitokset
"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
import soundfile as sf

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

import f5fi  # noqa: E402
import palvelu  # noqa: E402


class FakeTausta:
    nimi = "palvelu"
    laite = "Lehmus (puhepalvelu)"

    def __init__(self):
        self.calls = []

    def synthesize(self, ref, ref_text, text, out, **kw):
        self.calls.append((ref, ref_text, text, out, kw))
        sr = 24000
        sf.write(out, (0.2 * np.sin(np.arange(sr // 4) / 10)).astype(np.float32), sr)
        return f5fi.Result(text, kw.get("seed", 1), [])


def temp_ref(folder):
    ref = os.path.join(folder, "viite_selitys_2.wav")
    sf.write(ref, np.zeros(2400, np.float32), 24000)
    with open(os.path.join(folder, "viite_selitys_2.txt"), "w", encoding="utf-8") as f:
        f.write("Viitteen sanat.")
    return ref


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ref = temp_ref(self.dir)
        self.fake = FakeTausta()
        self.choose = mock.patch.object(palvelu, "valitse_tausta", return_value=self.fake).start()
        self.load = mock.patch.object(f5fi, "load_model", side_effect=AssertionError("load_model kutsuttiin")).start()
        self.addCleanup(mock.patch.stopall)

    def run_main(self, module, argv):
        with mock.patch.object(sys, "argv", argv):
            module.main()


class Speak(Base):
    def setUp(self):
        super().setUp()
        import speak
        self.speak = speak

    def test_uses_backend_with_candidates(self):
        out = os.path.join(self.dir, "puhe.wav")
        self.run_main(self.speak, ["speak.py", "Tämä on koe.", "--ref", self.ref, "--out", out, "--candidates", "3",
                                   "--seed", "2", "--max-pause", "0.15"])
        args, kw = self.choose.call_args
        self.assertEqual(args[0] if args else kw["ref"], self.ref)
        self.assertFalse(kw.get("paikallinen"))
        self.assertFalse(kw.get("syy"))
        (ref, ref_text, text, o, skw), = self.fake.calls
        self.assertEqual((ref, ref_text, text, o), (self.ref, "Viitteen sanat.", "Tämä on koe.", out))
        self.assertEqual((skw["candidates"], skw["seed"], skw["max_pause"]), (3, 2, 0.15))
        self.assertTrue(os.path.exists(out))

    def test_paikallinen_flag(self):
        out = os.path.join(self.dir, "puhe.wav")
        self.run_main(self.speak, ["speak.py", "Koe.", "--ref", self.ref, "--out", out, "--paikallinen"])
        self.assertTrue(self.choose.call_args.kwargs.get("paikallinen"))

    def test_unsupported_settings_give_a_reason(self):
        for extra, word in ((["--nfe", "16"], "--nfe"), (["--raw"], "--raw"), (["--speed", "0.9"], "--speed"),
                            (["--ref-text", "Muuta."], "--ref-text")):
            self.choose.reset_mock()
            out = os.path.join(self.dir, "puhe.wav")
            self.run_main(self.speak, ["speak.py", "Koe.", "--ref", self.ref, "--out", out] + extra)
            self.assertIn(word, self.choose.call_args.kwargs.get("syy") or "", extra)


class ReadText(Base):
    def setUp(self):
        super().setUp()
        import read_text
        self.read_text = read_text

    def test_reads_through_backend(self):
        text = os.path.join(self.dir, "teksti.txt")
        with open(text, "w", encoding="utf-8") as f:
            f.write("Ensimmäinen lause. Toinen lause.\n\nKolmas lause.\n")
        out = os.path.join(self.dir, "luku")
        self.run_main(self.read_text, ["read_text.py", text, "--ref", self.ref, "--out", out])
        self.assertEqual([c[2] for c in self.fake.calls], ["Ensimmäinen lause.", "Toinen lause.", "Kolmas lause."])
        self.assertTrue(all(c[4]["candidates"] == 3 for c in self.fake.calls))
        self.assertTrue(os.path.exists(os.path.join(out, "lukeminen.wav")))
        with open(os.path.join(out, "asetukset.json"), encoding="utf-8") as f:
            settings = json.load(f)
        self.assertEqual(settings["tausta"], "palvelu")
        self.assertEqual(len(settings["sentences"]), 3)

    def test_paikallinen_flag(self):
        text = os.path.join(self.dir, "teksti.txt")
        with open(text, "w", encoding="utf-8") as f:
            f.write("Lause.\n")
        self.run_main(self.read_text, ["read_text.py", text, "--ref", self.ref, "--out",
                                       os.path.join(self.dir, "l2"), "--paikallinen"])
        self.assertTrue(self.choose.call_args.kwargs.get("paikallinen"))


class Kohtausaanet(Base):
    def setUp(self):
        super().setUp()
        import kohtausaanet
        self.k = kohtausaanet

    def test_load_tts_returns_backend(self):
        args = SimpleNamespace(ref=self.ref, ckpt=None, paikallinen=False, candidates=3, seed=1)
        tausta, ref_text = self.k.load_tts(f5fi, args)
        self.assertIs(tausta, self.fake)
        self.assertEqual(ref_text, "Viitteen sanat.")
        self.assertEqual(self.choose.call_args.args[0] if self.choose.call_args.args
                         else self.choose.call_args.kwargs["ref"], self.ref)

    def test_load_tts_paikallinen(self):
        args = SimpleNamespace(ref=self.ref, ckpt=None, paikallinen=True, candidates=3, seed=1)
        self.k.load_tts(f5fi, args)
        self.assertTrue(self.choose.call_args.kwargs.get("paikallinen"))

    def test_synthesize_scene_through_backend(self):
        raw = os.path.join(self.dir, "raaka")
        os.makedirs(raw)
        wave, sr, rows = self.k.synthesize_scene(self.fake, self.ref, "Viitteen sanat.",
                                                 "Yksi lause. Toinen lause.", raw, "K1", 3, 2)
        self.assertEqual([c[2] for c in self.fake.calls], ["Yksi lause.", "Toinen lause."])
        self.assertTrue(all(c[4]["candidates"] == 3 and c[4]["seed"] == 2 for c in self.fake.calls))
        self.assertEqual(len(wave), 2 * (24000 // 4) + int(self.k.SENTENCE_PAUSE_S * sr))
        self.assertEqual(len(rows), 2)

    def test_parser_has_paikallinen(self):
        src = open(os.path.join(SCRIPTS, "kohtausaanet.py"), encoding="utf-8").read()
        self.assertIn("lisaa_valitsin", src)
        self.assertNotIn("load_model(", src)


if __name__ == "__main__":
    unittest.main()
