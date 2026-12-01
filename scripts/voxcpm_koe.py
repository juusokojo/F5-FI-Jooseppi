"""Kuuntelukoe: samat repliikit F5:llä (puhepalvelun polku) ja VoxCPM2:lla samoilla viiteäänitteillä GPU:lla.

    .env-lehmus/bin/python scripts/voxcpm_koe.py --engines f5 --out ~/voxcpm/tulokset/<koe>
    ~/voxcpm/env/bin/python scripts/voxcpm_koe.py --engines voxcpm-viite voxcpm-jatko --model ~/voxcpm/VoxCPM2 \
        --out ~/voxcpm/tulokset/<koe>

slurm/voxcpm-koe.sbatch ajaa molemmat. Repliikit ovat tiedostossa slurm/voxcpm-koe-repliikit.json: jokaisella on ääni,
viite (sama nimi, jonka Rooliharjoittelu lähettää palvelulle "clip"-kenttänä) ja lauseet. Viitteet luetaan
puhepalvelun äänirekisteristä (slurm/voices.json), joten molemmat mallit kuulevat täsmälleen samat viiteäänitteet.

Kuten palvelussa, jokainen lause tuotetaan erikseen ja lauseiden väliin tulee 0,3 s taukoa. Ensimmäisen lauseen
laskenta-aika on keskustelun viive. F5 käyttää palvelun omaa koodia (serve.F5Backend: tekstin esikäsittely, NFE 32).
VoxCPM2 saa tekstin sellaisenaan, kahdella tavalla:
  voxcpm-viite  viite vain äänen mallina (reference_wav_path)
  voxcpm-jatko  viite myös jatkettavana (prompt_wav_path + prompt_text), mallin "Ultimate Cloning" -tila

Valmiit repliikit tasataan samaan äänenvoimakkuuteen (RMS -20 dBFS), jotta kuuntelija ei valitse kovempaa.
Jokainen moottori kirjoittaa kansion <out>/<moottori>/: WAV-tiedostot ja tulos.json (ajat ja asetukset).
Rooliharjoittelun tools/kuuntelukoe.py tekee niistä kuuntelusivun.
"""
from __future__ import annotations

import argparse
import functools
import json
import os
import platform
import sys
import time

import numpy as np
import soundfile as sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SENTENCE_PAUSE_S = 0.3  # as serve.SENTENCE_PAUSE_S
F5_NFE = 32             # the service's default
TARGET_RMS_DB = -20.0
PEAK_MAX = 0.89         # about -1 dBFS
WARMUP_TEXT = "Hei, tämä on koe."


# ---------------------------------------------------------------- input

def load_lines(path: str) -> list[dict]:
    """The lines file: {"repliikit": [{"id", "aani", "viite", "lauseet": [...]}, ...]}."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    lines, seen = [], set()
    for i, r in enumerate(data["repliikit"]):
        for key in ("id", "aani", "viite", "lauseet"):
            if not r.get(key):
                raise SystemExit(f"repliikki {i + 1}: kenttä {key!r} puuttuu")
        if r["id"] in seen:
            raise SystemExit(f"tunniste {r['id']!r} on kahdesti")
        if not isinstance(r["lauseet"], list) or not all(isinstance(s, str) and s.strip() for s in r["lauseet"]):
            raise SystemExit(f"{r['id']}: lauseet pitää antaa listana")
        seen.add(r["id"])
        lines.append({"id": r["id"], "aani": r["aani"].lower(), "viite": r["viite"].lower(),
                      "lauseet": [s.strip() for s in r["lauseet"]], "kuvaus": r.get("kuvaus", "")})
    return lines


def _path(p: str) -> str:
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


def load_refs(voices_path: str, lines: list[dict]) -> dict[tuple[str, str], tuple[str, str]]:
    """(voice, clip) -> (reference wav, its words) for every clip the lines use, from the service's registry."""
    with open(voices_path, encoding="utf-8") as f:
        voices = {k.lower(): v for k, v in json.load(f)["voices"].items()}
    refs = {}
    for r in lines:
        key = (r["aani"], r["viite"])
        if key in refs:
            continue
        v = voices.get(r["aani"])
        if v is None:
            raise SystemExit(f"{r['id']}: ääntä {r['aani']!r} ei ole rekisterissä {voices_path} (on: {sorted(voices)})")
        clips = {k.lower(): e for k, e in v["emotions"].items()}
        e = clips.get(r["viite"])
        if e is None:
            raise SystemExit(f"{r['id']}: äänellä {r['aani']} ei ole viitettä {r['viite']!r} (on: {sorted(clips)})")
        ref = _path(e["ref"])
        if not os.path.exists(ref):
            raise SystemExit(f"{r['id']}: viiteäänitettä ei ole: {ref}")
        text = e.get("ref_text")
        if text is None:
            with open(os.path.splitext(ref)[0] + ".txt", encoding="utf-8") as f:
                text = f.read().strip()
        refs[key] = (ref, text)
    return refs


# ---------------------------------------------------------------- engines

class FakeEngine:
    """For tests: a tone whose length follows the text."""
    label = "Testiääni"

    def __init__(self, args):
        self.settings = {}

    def load(self):
        pass

    def synth(self, voice, clip, ref, ref_text, text, seed):
        sr = 24000
        t = np.arange(int(sr * 0.02 * len(text))) / sr
        return (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), sr


class F5Engine:
    """The speech service's own worker code, so the sound is what the practice app gets."""
    label = "F5-TTS (nykyinen palvelu)"

    def __init__(self, args):
        self.voices_path = args.voices
        self.settings = {"nfe": F5_NFE, "koodi": "serve.F5Backend", "esikasittely": "kyllä (kuten palvelussa)"}

    def load(self):
        import serve
        self.backend = serve.F5Backend(self.voices_path)
        self.backend.load()

    def synth(self, voice, clip, ref, ref_text, text, seed):
        return self.backend.synth(voice, clip, text, seed, F5_NFE)


@functools.lru_cache(maxsize=None)
def _voxcpm_model(model_dir: str, optimize: bool):
    import torch
    from voxcpm import VoxCPM
    device = "cuda" if torch.cuda.is_available() else "cpu"
    return VoxCPM.from_pretrained(model_dir, load_denoiser=False, device=device, optimize=optimize)


class VoxCPMEngine:
    def __init__(self, args, continuation: bool):
        self.model_dir, self.optimize = args.model, args.optimize
        self.continuation = continuation
        self.cfg, self.steps = args.cfg, args.steps
        self.label = "VoxCPM2, viite jatkettavana" if continuation else "VoxCPM2, viite äänen mallina"
        self.settings = {"malli": os.path.basename(os.path.normpath(args.model or "")), "cfg_value": args.cfg,
                         "inference_timesteps": args.steps, "optimize": args.optimize, "esikasittely": "ei",
                         "tila": "prompt + reference" if continuation else "reference"}

    def load(self):
        if not self.model_dir:
            raise SystemExit("anna --model (VoxCPM2:n painojen kansio)")
        self.model = _voxcpm_model(self.model_dir, self.optimize)
        from importlib.metadata import version
        self.settings["voxcpm"] = version("voxcpm")

    def synth(self, voice, clip, ref, ref_text, text, seed):
        import torch
        torch.manual_seed(seed)
        kw = {"reference_wav_path": ref}
        if self.continuation:
            kw.update(prompt_wav_path=ref, prompt_text=ref_text)
        wav = self.model.generate(text=text, cfg_value=self.cfg, inference_timesteps=self.steps, **kw)
        return np.asarray(wav, np.float32), self.model.tts_model.sample_rate


ENGINES = {
    "f5": F5Engine,
    "voxcpm-viite": lambda a: VoxCPMEngine(a, continuation=False),
    "voxcpm-jatko": lambda a: VoxCPMEngine(a, continuation=True),
    "fake": FakeEngine,
}


# ---------------------------------------------------------------- run

def level(wave: np.ndarray) -> np.ndarray:
    """Scale to TARGET_RMS_DB, but keep the peak under PEAK_MAX."""
    wave = np.asarray(wave, np.float32)
    rms = float(np.sqrt(np.mean(wave ** 2))) if wave.size else 0.0
    if rms <= 1e-6:
        return wave
    gain = 10 ** (TARGET_RMS_DB / 20) / rms
    peak = float(np.max(np.abs(wave))) * gain
    if peak > PEAK_MAX:
        gain *= PEAK_MAX / peak
    return (wave * gain).astype(np.float32)


def _gpu_name():
    try:
        import torch
        if torch.cuda.is_available():
            return torch.cuda.get_device_name(0)
    except Exception:
        pass
    return "ei GPU:ta"


def run_engine(name, engine, lines, refs, out, seed=1, log=print):
    folder = os.path.join(out, name)
    os.makedirs(folder, exist_ok=True)
    started = time.time()
    t = time.monotonic()
    engine.load()
    load_s = time.monotonic() - t
    first = lines[0]
    ref, ref_text = refs[(first["aani"], first["viite"])]
    t = time.monotonic()
    engine.synth(first["aani"], first["viite"], ref, ref_text, WARMUP_TEXT, seed)  # GPU kernels warm, not timed
    warmup_s = time.monotonic() - t
    log(f"{name}: malli ladattu {load_s:.0f} s, lämmitys {warmup_s:.1f} s")
    results = {}
    for r in lines:
        ref, ref_text = refs[(r["aani"], r["viite"])]
        pieces, times, sr = [], [], None
        for i, sentence in enumerate(r["lauseet"]):
            t = time.monotonic()
            wave, sr_i = engine.synth(r["aani"], r["viite"], ref, ref_text, sentence, seed)
            times.append(time.monotonic() - t)
            if sr is not None and sr_i != sr:
                raise RuntimeError(f"näytteenottotaajuus vaihtui kesken repliikin: {sr} -> {sr_i}")
            sr = sr_i
            if i:
                pieces.append(np.zeros(int(SENTENCE_PAUSE_S * sr), np.float32))
            pieces.append(np.asarray(wave, np.float32))
        audio = level(np.concatenate(pieces))
        wav_name = f"{r['id']}.wav"
        sf.write(os.path.join(folder, wav_name), audio, sr)
        results[r["id"]] = {"wav": f"{name}/{wav_name}", "aani_s": round(len(audio) / sr, 2),
                            "ensimmainen_lause_s": round(times[0], 2), "laskenta_s": round(sum(times), 2),
                            "lauseet_s": [round(x, 2) for x in times]}
        log(f"{name} {r['id']}: {len(audio) / sr:4.1f} s ääntä, ensimmäinen lause {times[0]:4.1f} s, "
            f"yhteensä {sum(times):5.1f} s")
    summary = {"moottori": name, "nimi": engine.label, "asetukset": engine.settings, "siemen": seed,
               "gpu": _gpu_name(), "kone": platform.node(), "lataus_s": round(load_s, 1),
               "lammitys_s": round(warmup_s, 2), "alku": started, "loppu": time.time(),
               "naytteenotto_hz": sr, "repliikit": lines, "tulokset": results}
    with open(os.path.join(folder, "tulos.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--engines", nargs="+", required=True, choices=sorted(ENGINES))
    ap.add_argument("--out", required=True)
    ap.add_argument("--lines", default=os.path.join(ROOT, "slurm", "voxcpm-koe-repliikit.json"))
    ap.add_argument("--voices", default=os.path.join(ROOT, "slurm", "voices.json"))
    ap.add_argument("--model", help="VoxCPM2:n painojen kansio")
    ap.add_argument("--cfg", type=float, default=2.0)
    ap.add_argument("--steps", type=int, default=10)
    ap.add_argument("--optimize", action="store_true", help="VoxCPM:n torch.compile (hidas käynnistys, nopeampi ajo)")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args(argv)
    lines = load_lines(a.lines)
    refs = load_refs(a.voices, lines)
    for name in a.engines:
        run_engine(name, ENGINES[name](a), lines, refs, os.path.expanduser(a.out), a.seed,
                   log=lambda m: print(m, flush=True))


if __name__ == "__main__":
    main()
