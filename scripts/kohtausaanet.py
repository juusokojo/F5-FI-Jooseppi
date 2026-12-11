"""Scene audio for a video from a speech plan (JSON): one wav per scene, loudness-normalized, and trigger times from
Whisper's word timestamps.

    .venv/bin/python -I scripts/kohtausaanet.py kokonaisuus2_puhe.json --out <kansio>

The plan has "kohtaukset", each with "id", "tts_teksti", "laukaisut" ([{merkinta, ankkuri, esiintyma}]) and optionally
"tauko_jalkeen_s". Steps:

1. Synthesis, on Lehmus's speech service when it can be reached and locally otherwise (palvelu.py, --paikallinen).
   Each scene's tts_teksti is split into sentences, each sentence is synthesized on its own (f5fi's text fixes are
   tuned for single lines, as in read_text.py) with Whisper choosing the best of --candidates takes, and the
   sentences are joined with SENTENCE_PAUSE_S of silence. Raw takes go to <out>/aani/raaka/ and are reused on a rerun
   unless --force, so steps 2-4 can be rerun without the model.
2. Loudness. Every scene is set to the same integrated loudness (ITU-R BS.1770, gated), TARGET_LUFS, or lower for all
   if one scene would then peak over PEAK_DBFS. Written to <out>/aani/<id>.wav.
3. Timing. Whisper (word timestamps) transcribes each normalized scene. The heard words are aligned to the words of
   tts_teksti; a trigger's time is the start of the heard word aligned to the n-th occurrence (esiintyma) of its
   anchor in tts_teksti. tauko_jalkeen_s of silence is then added to the end of the scene's wav and to its length.
4. Missing anchors are not guessed: a trigger whose anchor Whisper did not hear in its place (same word, or a close
   spelling of it such as "REC-painike" for "rek-painike") gets "aika_s": null and "tila": "puuttuu", and is listed.

Result: <out>/ajoitus.json with each scene's length and trigger times in seconds.
"""
import argparse
import difflib
import json
import os
import re
import sys
import unicodedata

import numpy as np
import soundfile as sf

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPTS)
# Justiina2's narrator line ("Tässä harjoituksessa tutustutaan…"): the calm instructional style of a teaching video.
DEFAULT_REF = os.path.join(ROOT, "data", "viite", "justiina2", "tunne_kertoja_b.wav")

SENTENCE_PAUSE_S = 0.3  # as read_text.py
TARGET_LUFS = -16.0  # spoken word for web video
PEAK_DBFS = -1.0
CLOSE_RATIO = 0.75  # how alike a heard word must be to the anchor to count as it ("rec painike" ~ "rek painike")

FOUND, CHECK, MISSING = "löytyi", "löytyi, tarkista", "puuttuu"

# split after . ! ? when the next sentence starts with a capital (as read_text.py)
SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÅÄÖ])")


def sentences(text):
    return [s.strip() for s in SPLIT.split(" ".join(text.split())) if s.strip()]


def tokens(text):
    """Lowercase words without punctuation; a hyphen splits ("rek-painike" -> rek, painike). Same as f5fi._plain."""
    text = re.sub(r"[^\w\s]", " ", unicodedata.normalize("NFC", text).lower())
    return text.split()


# ---- loudness (ITU-R BS.1770-4) -----------------------------------------------------------------------------------

def _biquad(kind, fc, q, sr, gain_db=0.0):
    from math import cos, pi, sin, sqrt
    w0 = 2 * pi * fc / sr
    alpha = sin(w0) / (2 * q)
    if kind == "shelf":
        A = 10 ** (gain_db / 40)
        b = [A * ((A + 1) + (A - 1) * cos(w0) + 2 * sqrt(A) * alpha), -2 * A * ((A - 1) + (A + 1) * cos(w0)),
             A * ((A + 1) + (A - 1) * cos(w0) - 2 * sqrt(A) * alpha)]
        a = [(A + 1) - (A - 1) * cos(w0) + 2 * sqrt(A) * alpha, 2 * ((A - 1) - (A + 1) * cos(w0)),
             (A + 1) - (A - 1) * cos(w0) - 2 * sqrt(A) * alpha]
    else:  # high pass
        b = [(1 + cos(w0)) / 2, -(1 + cos(w0)), (1 + cos(w0)) / 2]
        a = [1 + alpha, -2 * cos(w0), 1 - alpha]
    return np.array(b) / a[0], np.array(a) / a[0]


def loudness(wave, sr):
    """Integrated loudness (LUFS) of a mono signal: K-weighting, 400 ms blocks with 75 % overlap, absolute gate
    -70 LUFS and relative gate -10 LU."""
    from scipy.signal import lfilter
    x = np.asarray(wave, dtype=np.float64)
    for b, a in (_biquad("shelf", 1500.0, 2 ** -0.5, sr, 4.0), _biquad("hp", 38.0, 0.5, sr)):
        x = lfilter(b, a, x)
    block, step = int(0.4 * sr), int(0.1 * sr)
    if len(x) < block:
        return float("-inf")
    z = np.array([np.mean(x[i:i + block] ** 2) for i in range(0, len(x) - block + 1, step)])
    lk = lambda m: -0.691 + 10 * np.log10(m)  # noqa: E731
    with np.errstate(divide="ignore"):
        z = z[lk(z) > -70]
        if not len(z):
            return float("-inf")
        z = z[lk(z) > lk(z.mean()) - 10]
    return float(lk(z.mean()))


def common_gains(waves, sr, target=TARGET_LUFS, peak_dbfs=PEAK_DBFS):
    """Gains (linear) that bring every wave to the same loudness: target, or lower for all if any wave would peak
    over peak_dbfs. Returns (gains, level_lufs)."""
    louds = [loudness(w, sr) for w in waves]
    level = target
    for w, L in zip(waves, louds):
        peak_db = 20 * np.log10(max(float(np.max(np.abs(w))), 1e-9))
        level = min(level, L + (peak_dbfs - peak_db))  # the loudest this wave can be without passing the peak
    level = float(level)
    return [float(10 ** ((level - L) / 20)) for L in louds], level


def to_json(obj):
    """obj with numpy numbers and arrays (float32, float64, int64, bool_, ndarray) turned into plain Python ones, in
    every nested dict and list, so json.dump takes it."""
    if isinstance(obj, dict):
        return {str(k): to_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_json(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return to_json(obj.tolist())
    if isinstance(obj, np.generic):
        return obj.item()
    return obj


# ---- anchors ------------------------------------------------------------------------------------------------------

def link_words(written, heard):
    """For each written token the index of the heard token said in its place, or None. Same words are linked; in a
    replaced stretch of equal length the words are linked pairwise, and in one of unequal length (Whisper joined or
    split a word) only the first words, and only if the stretches are alike."""
    out = [None] * len(written)
    sm = difflib.SequenceMatcher(None, written, heard, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal" or (op == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                out[i1 + k] = j1 + k
        elif op == "replace":
            if difflib.SequenceMatcher(None, "".join(written[i1:i2]), "".join(heard[j1:j2])).ratio() >= CLOSE_RATIO:
                out[i1] = j1
    return out


def find_anchor(text, anchor, occurrence, words):
    """Where the `occurrence`-th (from 1) anchor of `text` was heard. `words` are Whisper's words
    [{word, start, end}]. Returns {aika_s, tila, kuultu} or, if not heard in its place, aika_s None with a reason."""
    written, a = tokens(text), tokens(anchor)
    places = [i for i in range(len(written) - len(a) + 1) if a and written[i:i + len(a)] == a]
    if len(places) < occurrence:
        return {"aika_s": None, "tila": MISSING,
                "syy": f"ankkuri esiintyy tts_tekstissä {len(places)} kertaa, haettiin {occurrence}. esiintymää"}
    pos = places[occurrence - 1]
    heard_tok, tok_word = [], []
    for k, w in enumerate(words):
        for t in tokens(w["word"]):
            heard_tok.append(t)
            tok_word.append(k)
    links = link_words(written, heard_tok)
    first = links[pos]
    if first is None:
        return {"aika_s": None, "tila": MISSING, "syy": "Whisper ei kuullut ankkuria sen kohdalla"}
    last = max(j for j in links[pos:pos + len(a)] if j is not None)
    span = heard_tok[first:last + 1]
    heard = " ".join(words[k]["word"] for k in sorted({tok_word[j] for j in range(first, last + 1)}))
    if span == a:
        tila = FOUND
    elif difflib.SequenceMatcher(None, "".join(a), "".join(span)).ratio() >= CLOSE_RATIO:
        tila = CHECK
    else:
        return {"aika_s": None, "tila": MISSING, "syy": f"ankkurin kohdalla kuului \"{heard}\"", "kuultu": heard}
    return {"aika_s": round(float(words[tok_word[first]]["start"]), 3), "tila": tila, "kuultu": heard}


# ---- steps --------------------------------------------------------------------------------------------------------

def synthesize_scene(tausta, ref, ref_text, text, raw_dir, scene_id, candidates, seed):
    pieces, sr, rows = [], None, []
    for n, s in enumerate(sentences(text), 1):
        path = os.path.join(raw_dir, f"{scene_id}_{n}.wav")
        res = tausta.synthesize(ref, ref_text, s, path, candidates=candidates, seed=seed)
        wave, sr = sf.read(path, dtype="float32")
        if pieces:
            pieces.append(np.zeros(int(SENTENCE_PAUSE_S * sr), np.float32))
        pieces.append(wave)
        rows.append({"lause": s, "mallille": res.text, "siemen": res.seed})
    return np.concatenate(pieces), sr, rows


def transcribe_words(wave, sr, model):
    import mlx_whisper
    from scipy.signal import resample_poly
    g = np.gcd(int(sr), 16000)
    audio = resample_poly(wave, 16000 // g, int(sr) // g).astype(np.float32)
    res = mlx_whisper.transcribe(audio, path_or_hf_repo=model, language="fi", word_timestamps=True,
                                 condition_on_previous_text=False)
    words = [{"word": w["word"].strip(), "start": round(w["start"], 3), "end": round(w["end"], 3)}
             for seg in res["segments"] for w in seg.get("words", [])]
    return words, res["text"].strip()


def scene_triggers(sc, words):
    """Trigger rows of a scene and the missing ones."""
    triggers, missing = [], []
    for t in sc.get("laukaisut", []):
        hit = find_anchor(sc["tts_teksti"], t["ankkuri"], t.get("esiintyma", 1), words)
        triggers.append({"merkinta": t["merkinta"], "ankkuri": t["ankkuri"], "esiintyma": t.get("esiintyma", 1), **hit})
        if hit["tila"] == MISSING:
            missing.append({"kohtaus": sc["id"], "merkinta": t["merkinta"], "ankkuri": t["ankkuri"],
                            "esiintyma": t.get("esiintyma", 1), "syy": hit["syy"]})
    return triggers, missing


def pause_of(sc):
    return float(sc.get("tauko_jalkeen_s", 0) or 0)


def with_pause(speech, pause_s, sr):
    return np.concatenate([speech, np.zeros(int(round(pause_s * sr)), np.float32)])


def timeline(rows):
    """Sets each row's start in the whole (alku_kokonaisuudessa_s) from the lengths before it; returns the total."""
    total = 0.0
    for r in rows:
        r["alku_kokonaisuudessa_s"] = round(total, 3)
        total += r["kesto_s"]
    return round(total, 3)


def load_tts(f5fi, args):
    if not os.path.exists(args.ref):
        folder = os.path.dirname(args.ref)
        have = sorted(f for f in os.listdir(folder) if f.endswith(".wav")) if os.path.isdir(folder) else []
        sys.exit(f"viitettä {args.ref} ei ole. Kansiossa {folder}: {', '.join(have) or 'ei wav-tiedostoja'}")
    ref_text = open(os.path.splitext(args.ref)[0] + ".txt", encoding="utf-8").read().strip()
    sys.path.insert(0, SCRIPTS)
    import palvelu

    return palvelu.valitse_tausta(args.ref, paikallinen=args.paikallinen, ckpt=args.ckpt), ref_text


def report(rows, total, missing, level, path, notes=()):
    print(f"\nÄänenvoimakkuus: {level:.1f} LUFS\n")
    print(f"{'kohtaus':8}{'kesto':>9}  Whisper  laukaisut")
    for r in rows:
        trig = ", ".join(f"{t['merkinta']} {t['aika_s']:.2f}" if t["aika_s"] is not None else f"{t['merkinta']} PUUTTUU"
                         for t in r["laukaisut"])
        extra = f" (sis. {r['tauko_jalkeen_s']:g} s tauon)" if r["tauko_jalkeen_s"] else ""
        print(f"{r['id']:8}{r['kesto_s']:8.2f}s  {r['whisper_pisteet']:.2f}     {trig}{extra}")
    m, s = divmod(total, 60)
    print(f"\nKokonaiskesto: {total:.2f} s ({int(m)} min {s:.1f} s)")
    for n in notes:
        print(n)
    checks = [(r["id"], t) for r in rows for t in r["laukaisut"] if t["tila"] == CHECK]
    if checks:
        print("\nLöytyi eri kirjoitusasulla (tarkista):")
        for i, t in checks:
            print(f"  {i} {t['merkinta']}: ankkuri \"{t['ankkuri']}\", kuultu \"{t['kuultu']}\"")
    print("\nPuuttuvat laukaisut:" if missing else "\nKaikki ankkurit löytyivät.")
    for p in missing:
        print(f"  {p['kohtaus']} {p['merkinta']}: \"{p['ankkuri']}\" ({p['esiintyma']}.) – {p['syy']}")
    print(f"\n{path}")


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(to_json(data), f, ensure_ascii=False, indent=2)


def update(args, plan, out, f5fi):
    """--update: regenerate only the named scenes, normalized to the level already in ajoitus.json, and refit the
    pause after every scene whose tauko_jalkeen_s changed. Other wavs are not written."""
    aani, raw_dir = os.path.join(out, "aani"), os.path.join(out, "aani", "raaka")
    path = os.path.join(out, "ajoitus.json")
    if not os.path.exists(path):
        sys.exit(f"--update tarvitsee aiemman ajon tiedoston {path}")
    old = json.load(open(path, encoding="utf-8"))
    level = float(old["aanenvoimakkuus_lufs"])
    scenes = {sc["id"]: sc for sc in plan["kohtaukset"]}
    old_rows = {r["id"]: r for r in old["kohtaukset"]}
    if [sc["id"] for sc in plan["kohtaukset"]] != [r["id"] for r in old["kohtaukset"]]:
        sys.exit("suunnitelman kohtaukset eivät ole samat kuin ajoitus.json:ssa; aja koko suunnitelma uudelleen")
    ids = [i.strip() for i in args.update.split(",") if i.strip()]
    unknown = [i for i in ids if i not in scenes]
    if unknown:
        sys.exit(f"tuntemattomia kohtauksia: {', '.join(unknown)}")
    notes, written = [], []

    tausta, ref_text = load_tts(f5fi, args)
    for i in ids:
        sc = scenes[i]
        raw_path = os.path.join(raw_dir, f"{i}.wav")
        backup = os.path.join(raw_dir, f"{i}.edellinen.wav")
        if os.path.exists(raw_path) and not os.path.exists(backup):  # the first take is kept over later updates
            os.replace(raw_path, backup)
        print(f"{i}: tuotetaan …", flush=True)
        wave, sr, synth = synthesize_scene(tausta, args.ref, ref_text, sc["tts_teksti"], raw_dir, i,
                                           args.candidates, args.seed)
        sf.write(raw_path, wave, sr)
        L = loudness(wave, sr)
        gain = 10 ** ((level - L) / 20)
        peak = float(np.max(np.abs(wave))) * gain
        if 20 * np.log10(max(peak, 1e-9)) > PEAK_DBFS:  # cannot reach the level of the others without clipping
            gain *= 10 ** (PEAK_DBFS / 20) / peak
            notes.append(f"HUOM: {i} jäi tasolle {loudness(wave * gain, sr):.1f} LUFS, koska huippu olisi ylittänyt "
                         f"{PEAK_DBFS:g} dBFS")
        speech = (wave * gain).astype(np.float32)
        print(f"{i}: Whisper …", flush=True)
        words, heard = transcribe_words(speech, sr, f5fi.WHISPER)
        full = with_pause(speech, pause_of(sc), sr)
        sf.write(os.path.join(aani, f"{i}.wav"), full, sr)
        written.append(i)
        triggers, _ = scene_triggers(sc, words)
        old_rows[i] = {"id": i, "tiedosto": os.path.relpath(os.path.join(aani, f"{i}.wav"), out),
                       "kesto_s": round(len(full) / sr, 3), "puheen_kesto_s": round(len(speech) / sr, 3),
                       "tauko_jalkeen_s": pause_of(sc), "laukaisut": triggers, "whisper": heard,
                       "whisper_pisteet": round(f5fi.score(sc["tts_teksti"], heard), 3), "whisper_sanat": words,
                       "lauseet": synth, "aanenvoimakkuus_lufs": round(loudness(speech, sr), 2),
                       "huippu_dbfs": round(20 * np.log10(max(float(np.max(np.abs(speech))), 1e-9)), 2)}

    for i, sc in scenes.items():  # pauses that changed in the plan
        r = old_rows[i]
        if i in ids or abs(pause_of(sc) - float(r.get("tauko_jalkeen_s", 0) or 0)) < 1e-9:
            continue
        wav_path = os.path.join(out, r["tiedosto"])
        data, sr = sf.read(wav_path, dtype="float32")
        speech = data[:int(round(r["puheen_kesto_s"] * sr))]  # the speech without the old pause
        full = with_pause(speech, pause_of(sc), sr)
        sf.write(wav_path, full, sr)
        written.append(i)
        notes.append(f"{i}: tauko {r.get('tauko_jalkeen_s', 0):g} s -> {pause_of(sc):g} s, puhe ennallaan")
        r["tauko_jalkeen_s"], r["kesto_s"] = pause_of(sc), round(len(full) / sr, 3)

    rows = [old_rows[sc["id"]] for sc in plan["kohtaukset"]]
    total = timeline(rows)
    missing = [{"kohtaus": r["id"], "merkinta": t["merkinta"], "ankkuri": t["ankkuri"], "esiintyma": t["esiintyma"],
                "syy": t.get("syy")} for r in rows for t in r["laukaisut"] if t["tila"] == MISSING]
    os.replace(path, os.path.join(out, "ajoitus.edellinen.json"))
    old.update({"lahde": os.path.basename(args.plan), "kokonaiskesto_s": total, "kohtaukset": rows,
                "puuttuvat": missing})
    old.setdefault("paivitykset", []).append({"tuotettu_uudelleen": ids, "kirjoitetut_aanet": written})
    write_json(path, old)
    notes.append(f"Kirjoitetut äänitiedostot: {', '.join(written) or 'ei mitään'}; muihin ei koskettu.")
    report(rows, total, missing, level, path, notes)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("plan", help="puhesuunnitelma (json)")
    ap.add_argument("--out", help="kansio, johon aani/ ja ajoitus.json tulevat; oletus: suunnitelman kansio")
    ap.add_argument("--ref", default=DEFAULT_REF, help="viiteäänite; sen sanat samannimisessä .txt-tiedostossa")
    ap.add_argument("--ckpt", help="oletus: suositeltu hienosäädetty malli (f5fi.FINETUNED_CKPT)")
    ap.add_argument("--candidates", type=int, default=3)
    palvelu.lisaa_valitsin(ap)
    ap.add_argument("--seed", type=int, default=1)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--force", action="store_true", help="tuota raakaotot uudelleen, vaikka ne ovat jo olemassa")
    g.add_argument("--no-synth", action="store_true",
                   help="älä tuota ääntä: käytä raakaottoja (aani/raaka/), ja pysähdy, jos yksikin puuttuu")
    g.add_argument("--update", metavar="K10[,K11]",
                   help="tuota vain nämä kohtaukset uudelleen aiemman ajoitus.json:n tasolle ja päivitä muuttuneet "
                        "tauot; muihin äänitiedostoihin ei kosketa")
    args = ap.parse_args()

    plan = json.load(open(args.plan, encoding="utf-8"))
    scenes = plan["kohtaukset"]
    out = os.path.abspath(args.out or os.path.dirname(os.path.abspath(args.plan)))
    aani, raw_dir = os.path.join(out, "aani"), os.path.join(out, "aani", "raaka")
    os.makedirs(raw_dir, exist_ok=True)

    sys.path.insert(0, SCRIPTS)
    import f5fi
    import palvelu

    if args.update:
        return update(args, plan, out, f5fi)

    have = [sc["id"] for sc in scenes if os.path.exists(os.path.join(raw_dir, f"{sc['id']}.wav"))]
    lacking = [sc["id"] for sc in scenes if sc["id"] not in have]
    print(f"Raakaotot kansiossa {raw_dir}: {len(have)}/{len(scenes)}" + (f", puuttuu {', '.join(lacking)}" if lacking else ""))
    if args.no_synth and lacking:
        sys.exit("--no-synth: raakaottoja puuttuu, mitään ei tuotettu eikä tallennettu")

    # 1. synthesis
    raw, sr, synth_rows, tausta, ref_text = {}, None, {}, None, None
    for sc in scenes:
        path = os.path.join(raw_dir, f"{sc['id']}.wav")
        if os.path.exists(path) and not args.force:
            raw[sc["id"]], sr = sf.read(path, dtype="float32")
            print(f"{sc['id']}: raakaotto on jo olemassa, käytetään sitä")
            continue
        if tausta is None:
            tausta, ref_text = load_tts(f5fi, args)
        print(f"{sc['id']}: tuotetaan …", flush=True)
        wave, sr, rows = synthesize_scene(tausta, args.ref, ref_text, sc["tts_teksti"], raw_dir, sc["id"],
                                          args.candidates, args.seed)
        sf.write(path, wave, sr)
        raw[sc["id"]], synth_rows[sc["id"]] = wave, rows

    # 2. loudness
    ids = [sc["id"] for sc in scenes]
    gains, level = common_gains([raw[i] for i in ids], sr)
    norm = {i: (raw[i] * g).astype(np.float32) for i, g in zip(ids, gains)}

    # 3.-4. timing, pause after, files
    rows, missing = [], []
    for sc in scenes:
        i = sc["id"]
        print(f"{i}: Whisper …", flush=True)
        words, heard = transcribe_words(norm[i], sr, f5fi.WHISPER)
        wave = with_pause(norm[i], pause_of(sc), sr)
        sf.write(os.path.join(aani, f"{i}.wav"), wave, sr)
        triggers, miss = scene_triggers(sc, words)
        missing += miss
        row = {"id": i, "tiedosto": os.path.relpath(os.path.join(aani, f"{i}.wav"), out),
               "kesto_s": round(len(wave) / sr, 3), "puheen_kesto_s": round(len(norm[i]) / sr, 3),
               "tauko_jalkeen_s": pause_of(sc), "laukaisut": triggers,
               "whisper": heard, "whisper_pisteet": round(f5fi.score(sc["tts_teksti"], heard), 3),
               "whisper_sanat": words}
        if i in synth_rows:
            row["lauseet"] = synth_rows[i]
        rows.append(row)
    total = timeline(rows)

    data = {"lahde": os.path.basename(args.plan), "video": plan.get("video"), "aani": plan.get("aani"),
            "viite": os.path.relpath(args.ref, ROOT),
            "malli": os.path.relpath(f5fi.resolve_ckpt(args.ckpt), ROOT),
            "ehdokkaita": args.candidates, "siemen": args.seed, "lauseiden_tauko_s": SENTENCE_PAUSE_S,
            "aanenvoimakkuus_lufs": round(level, 2), "huippu_enintaan_dbfs": PEAK_DBFS,
            "aikaleima": "ankkurisanan alku Whisperin sanatason aikaleimoista, sekunteina kohtauksen alusta",
            "kokonaiskesto_s": total, "kohtaukset": rows, "puuttuvat": missing}
    if tausta is not None:  # synthesis was done in this run: which backend it was
        data["tausta"] = tausta.nimi
    path = os.path.join(out, "ajoitus.json")
    write_json(path, data)
    report(rows, total, missing, level, path)


if __name__ == "__main__":
    main()
