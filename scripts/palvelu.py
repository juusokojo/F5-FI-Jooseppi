"""Speech from the F5 speech service on Lehmus when it can be reached, from the local model otherwise.

The owner's rule (11.12.2026, docs/aanitteet-palvelussa.md): every recording is made on the service whenever there
is a connection; local synthesis on the Mac is the fallback. Scripts ask for a backend and use it like f5fi:

    import palvelu
    tausta = palvelu.valitse_tausta(ref)                    # the service if it can be reached, else the local model
    res = tausta.synthesize(ref, ref_text, "Tekstiä.", "puhe.wav", seed=1, candidates=3)

Over SSH (BatchMode, one shared master connection) the Mac checks for the service job, starts it in the GPU
reservation when there is none (allowed since 11.12.2026), waits for ~/.f5-palvelu/osoite.json, opens a tunnel to
the node and reads the key into memory. The batch key (avaimet.json) is used when it exists, so Rooliharjoittelu's
real-time lines go first in the queue. The key is never printed, logged, written to a file or put on a command line.
The service is never stopped from here: it is shared with Rooliharjoittelu and stops itself when idle.

Candidates (--candidates N): the service makes N takes with seeds seed..seed+N-1 and local Whisper keeps the one
closest to the text, as f5fi.synthesize does locally. max_pause / longest_pause are applied on the Mac.

A reference is used on the service when a voice there has a clip of the same name; the reference's folder picks the
voice when several have it (data/viite/justiina2/tunne_kertoja_b.wav -> voice justiina2, clip tunne_kertoja_b). Otherwise, and with an explicit model (--ckpt) or anything else the service does not do,
the caller asks for local synthesis and says why. A model other than f5fi.FINETUNED_CKPT means local synthesis.

Environment: F5_LEHMUS (SSH host, default lehmus-login1.oulu.fi), F5_PAIKALLINEN=1 (always local).
"""
import atexit
import io
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import f5fi  # noqa: E402

HOST = os.environ.get("F5_LEHMUS", "lehmus-login1.oulu.fi")
JOB_NAME = "f5fi-puhe"
STATE = "$HOME/.f5-palvelu"
# the same job as Rooliharjoittelu's start button (Rooliharjoittelu docs/palvelin.md, 6.2)
START = ("cd $HOME/F5-FI-Jooseppi && sbatch --parsable --reservation=rooliharjoittelu-sovellus --partition=normal "
         "--time=08:00:00 --cpus-per-task=2 --mem=16G slurm/serve.sbatch")
# batch key if there is one, else Rooliharjoittelu's key; printed only into this process's pipe
READ_KEY = ("python3 -c \"import json,os; d=os.path.expanduser('~/.f5-palvelu'); p=os.path.join(d,'avaimet.json'); "
            "k=json.load(open(p)).get('batch') if os.path.exists(p) else None; "
            "print(k or open(os.path.join(d,'avain')).read().strip())\"")
SSH_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ControlMaster=auto",
            "-o", "ControlPath=~/.ssh/f5-palvelu-%C", "-o", "ControlPersist=10m"]
START_WAIT_S = 20 * 60  # job start + model loading and warm-up
POLL_S = 10
HTTP_TIMEOUT_S = 600  # batch lines wait behind real-time lines without a deadline
BUSY_RETRIES = 60


class EiSaatavilla(Exception):
    """The service cannot be used now (no SSH, no job, no tunnel, refused): synthesize locally."""


def _log(msg):
    print(f"[puhepalvelu] {msg}", file=sys.stderr, flush=True)


def run_ssh(host, command, timeout=60):
    """Run `command` on `host` and return its stdout. Raises EiSaatavilla if SSH or the command fails."""
    try:
        r = subprocess.run(["ssh", *SSH_OPTS, host, command], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise EiSaatavilla(f"ssh {host}: {type(e).__name__}") from None
    if r.returncode != 0:
        err = (r.stderr.strip().splitlines() or [f"koodi {r.returncode}"])[-1]
        raise EiSaatavilla(f"ssh {host}: {err}")
    return r.stdout


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# The tunnel is its own SSH connection, never a client of the shared master: a client of a running master hands the
# forward to the master and exits at once (code 0), which looked like a failed tunnel (bug report 14.12.2026), and the
# forward would then outlive this process.
TUNNEL_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ControlMaster=no", "-o", "ControlPath=none",
               "-o", "ServerAliveInterval=30", "-o", "ExitOnForwardFailure=yes"]
TUNNEL_TRIES = 3


def open_tunnel(host, node, port, wait_s=30, tries=TUNNEL_TRIES, popen=subprocess.Popen, sleep=time.sleep):
    """ssh -N -L to node:port through the login node, tried `tries` times. Returns (local url, process)."""
    why = ""
    for attempt in range(tries):
        if attempt:
            sleep(2)
        local = _free_port()
        proc = popen(["ssh", *TUNNEL_OPTS, "-N", "-L", f"127.0.0.1:{local}:{node}:{port}", host],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            if proc.poll() is not None:
                err = (proc.stderr.read() if proc.stderr else "").strip().splitlines()
                why = f"ssh poistui koodilla {proc.returncode}" + (f": {err[-1]}" if err else "")
                break
            try:
                socket.create_connection(("127.0.0.1", local), timeout=1).close()
                return f"http://127.0.0.1:{local}", proc
            except OSError:
                sleep(0.2)
        else:
            proc.terminate()
            why = f"portti ei avautunut {wait_s} sekunnissa"
    raise EiSaatavilla(f"tunneli ei auennut {tries} yrityksellä ({why})")


class Yhteys:
    """The service as seen from the Mac: job, address, tunnel and key. ssh, tunnel and http are injectable."""

    def __init__(self, host=HOST, ssh=run_ssh, tunnel=open_tunnel, opener=None, start=True, sleep=time.sleep,
                 log=_log, start_wait_s=START_WAIT_S):
        self.host, self.ssh, self.tunnel, self.sleep, self.log = host, ssh, tunnel, sleep, log
        self.start_allowed, self.start_wait_s = start, start_wait_s
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.remote_url = self.url = self.proc = None
        self._key = None

    # -- set-up

    def _jobs(self):
        out = self.ssh(self.host, f"squeue -h -u $USER --name={JOB_NAME} -o %T")
        return [s.strip() for s in out.splitlines() if s.strip()]

    def _address(self):
        out = self.ssh(self.host, f"cat {STATE}/osoite.json 2>/dev/null || true").strip()
        if not out:
            return None
        try:
            return json.loads(out)["url"]
        except (ValueError, KeyError, TypeError):
            return None

    def connect(self):
        """Make sure a service is running (start one if allowed), tunnel to it and read the key."""
        jobs = self._jobs()
        url = self._address() if jobs else None
        if not jobs:
            if not self.start_allowed:
                raise EiSaatavilla("palvelu ei ole käynnissä")
            job = self.ssh(self.host, START).strip()
            self.log(f"palvelu ei ollut käynnissä; käynnistettiin työ {job} GPU-varaukseen, odotetaan valmistumista")
        if url is None:
            url = self._wait_address()
        self._open(url)
        self._key = self.ssh(self.host, READ_KEY).strip()
        if not self._key:
            raise EiSaatavilla("avainta ei saatu")
        if not self.health():
            raise EiSaatavilla("palvelu ei ole valmis (/health)")
        return self

    def _wait_address(self):
        end = time.monotonic() + self.start_wait_s
        while True:
            url = self._address()
            if url:
                return url
            if not self._jobs():
                raise EiSaatavilla("palvelun työ päättyi ennen kuin se oli valmis (katso f5fi-puhe-<työ>.log)")
            if time.monotonic() > end:
                raise EiSaatavilla("palvelu ei valmistunut ajassa")
            self.sleep(POLL_S)

    def _open(self, remote_url):
        if remote_url == self.remote_url and self.proc is not None and self.proc.poll() is None:
            return
        self.close()
        hostport = remote_url.split("://", 1)[-1].rstrip("/")
        node, port = hostport.rsplit(":", 1)
        self.url, self.proc = self.tunnel(self.host, node, int(port))
        self.remote_url = remote_url
        atexit.register(self.close)

    def close(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None

    def refresh(self):
        """After a dropped connection or a refused key: read the address and the key again (the job may have been
        replaced) and reopen the tunnel."""
        url = self._address()
        if not url:
            raise EiSaatavilla("palvelu ei ole enää käynnissä")
        self._open(url)
        self._key = self.ssh(self.host, READ_KEY).strip()

    # -- requests

    def health(self):
        try:
            with self.opener.open(self.url + "/health", timeout=10) as r:
                return bool(json.load(r).get("ok"))
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def voices(self):
        """{voice: [clip, ...]} from GET /voices."""
        data = self._request("GET", "/voices")
        return {v: list(d.get("emotions", [])) for v, d in json.loads(data).items()}

    def synth(self, voice, clip, text, seed):
        """One request; returns (wave float32, sr)."""
        body = json.dumps({"voice": voice, "clip": clip, "text": text, "seed": seed}).encode("utf-8")
        data = self._request("POST", "/synthesize", body)
        wave, sr = sf.read(io.BytesIO(data), dtype="float32")
        return wave, sr

    def _request(self, method, path, body=None):
        refreshed, busy = False, 0
        while True:
            req = urllib.request.Request(self.url + path, data=body, method=method,
                                         headers={"Authorization": f"Bearer {self._key}",
                                                  "Content-Type": "application/json"})
            try:
                with self.opener.open(req, timeout=HTTP_TIMEOUT_S) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                msg = _error_text(e)
                if e.code == 503 and busy < BUSY_RETRIES:
                    busy += 1
                    self.sleep(float(e.headers.get("Retry-After") or 5))
                    continue
                if e.code == 401 and not refreshed:
                    refreshed = True
                    self.refresh()
                    continue
                if e.code == 400:
                    raise ValueError(f"palvelu hylkäsi pyynnön: {msg}") from None
                raise EiSaatavilla(f"palvelu vastasi {e.code}: {msg}") from None
            except (urllib.error.URLError, OSError) as e:
                if refreshed:
                    raise EiSaatavilla(f"yhteys katkesi: {type(e).__name__}") from None
                refreshed = True
                self.refresh()


def _error_text(e):
    try:
        return json.loads(e.read()).get("error", "")
    except (ValueError, AttributeError, OSError):
        return ""


# ---------------------------------------------------------------- backends

class PaikallinenTausta:
    """The local model, loaded on first use. Any f5fi.synthesize keyword works."""

    nimi = "paikallinen"

    def __init__(self, ckpt=None, ref_pad_ms=f5fi.REF_PAD_MS):
        self.ckpt, self.ref_pad_ms, self._tts = ckpt, ref_pad_ms, None

    @property
    def tts(self):
        if self._tts is None:
            self._tts = f5fi.load_model(f5fi.resolve_ckpt(self.ckpt), ref_pad_ms=self.ref_pad_ms)
        return self._tts

    @property
    def laite(self):
        return str(self.tts.device)

    def synthesize(self, ref, ref_text, text, out, **kw):
        return f5fi.synthesize(self.tts, ref, ref_text, text, out, **kw)


class PalveluTausta:
    """The service, with the local model as fallback if the connection is lost on the way."""

    nimi = "palvelu"
    laite = "Lehmus (puhepalvelu)"

    def __init__(self, yhteys, voice, clip, varalla=None, log=_log):
        self.yhteys, self.voice, self.clip, self.varalla, self.log = yhteys, voice, clip, varalla, log
        self._lost = False

    def synthesize(self, ref, ref_text, text, out, seed=1, candidates=1, max_pause=None, longest_pause=None, **kw):
        if kw:
            raise TypeError(f"palvelu ei tue asetuksia {', '.join(sorted(kw))}: käytä paikallista synteesiä")
        if not self._lost:
            try:
                return self._synthesize(text, out, seed, candidates, max_pause, longest_pause)
            except EiSaatavilla as e:
                if self.varalla is None:
                    raise
                self._lost = True
                self.log(f"palveluun ei saada enää yhteyttä ({e}); loput tuotetaan paikallisesti")
        return self.varalla.synthesize(ref, ref_text, text, out, seed=seed, candidates=candidates,
                                       max_pause=max_pause, longest_pause=longest_pause)

    def _synthesize(self, text, out, seed, candidates, max_pause, longest_pause):
        if len(text.encode("utf-8")) < f5fi.SHORT_BYTES:
            candidates = 1  # as f5fi: Whisper hears one-word lines wrong even when they are right
        takes, best = [], None
        for s in range(seed, seed + max(1, candidates)):
            wave, sr = self.yhteys.synth(self.voice, self.clip, text, s)
            if candidates <= 1:
                best = (None, s, wave, sr)
                break
            heard = f5fi.transcribe(wave, sr)
            sc = f5fi.score(text, heard)
            takes.append((s, sc, heard))
            if best is None or sc > best[0]:
                best = (sc, s, wave, sr)
            if sc >= 1.0:
                break
        _, s, wave, sr = best
        sf.write(out, f5fi.cap_pauses(wave, sr, max_pause, longest_pause), sr)
        return f5fi.Result(text, s, takes)


def clip_of(ref):
    """Service clip name for a local reference file: its name without .wav."""
    return os.path.splitext(os.path.basename(ref))[0].lower()


def find_voice(voices, clip, hint=None):
    """The voice that has `clip`: `hint` (the reference's folder, e.g. justiina2) if that voice has it, else the one
    voice that has it, or None if none or several have it (tunne_kertoja_b is in more than one voice)."""
    hits = [v for v, clips in voices.items() if clip in [c.lower() for c in clips]]
    if hint and hint.lower() in hits:
        return hint.lower()
    return hits[0] if len(hits) == 1 else None


def valitse_tausta(ref, paikallinen=False, syy=None, ckpt=None, ref_pad_ms=f5fi.REF_PAD_MS, yhteys=None, log=_log):
    """The backend to use for `ref`: the service whenever it can be reached and has this reference, else local.

    paikallinen=True (or F5_PAIKALLINEN=1) asks for local synthesis; syy is the reason the caller needs it (a setting
    the service does not support), printed so the user knows why. ckpt other than the default means local too."""
    local = PaikallinenTausta(ckpt, ref_pad_ms)
    if paikallinen or os.environ.get("F5_PAIKALLINEN") == "1":
        log("paikallinen synteesi (pyydetty)")
        return local
    if syy:
        log(f"paikallinen synteesi: {syy}")
        return local
    if ckpt and os.path.abspath(f5fi.resolve_ckpt(ckpt)) != os.path.abspath(f5fi.FINETUNED_CKPT):
        log("paikallinen synteesi: palvelu käyttää omia mallejaan, ei valittua --ckpt-mallia")
        return local
    try:
        y = (yhteys or Yhteys(log=log)).connect()
        clip = clip_of(ref)
        voice = find_voice(y.voices(), clip, hint=os.path.basename(os.path.dirname(os.path.abspath(ref))))
    except (EiSaatavilla, ValueError) as e:
        log(f"paikallinen synteesi: palveluun ei saada yhteyttä ({e})")
        return local
    if voice is None:
        y.close()
        log(f"paikallinen synteesi: palvelussa ei ole viitettä {clip} (lisää se rekisteriin, katso "
            "docs/aanitteet-palvelussa.md)")
        return local
    log(f"puhepalvelu: ääni {voice}, viite {clip}")
    return PalveluTausta(y, voice, clip, varalla=local, log=log)


def lisaa_valitsin(ap):
    """--paikallinen for a script's argparse."""
    ap.add_argument("--paikallinen", action="store_true",
                    help="tuota paikallisesti Macilla, vaikka puhepalveluun saataisiin yhteys")


if __name__ == "__main__":  # quick check: python scripts/palvelu.py
    t = valitse_tausta(f5fi.DEFAULT_REF)
    print(t.nimi, t.laite if t.nimi == "palvelu" else "")
    if isinstance(t, PalveluTausta):
        print(json.dumps(t.yhteys.voices(), ensure_ascii=False))
        t.yhteys.close()
