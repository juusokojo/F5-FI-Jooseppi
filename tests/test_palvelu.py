"""Tests for the service-or-local choice (scripts/palvelu.py). No SSH, no network, no model, no Whisper.

    .venv/bin/python -m unittest tests.test_palvelu
"""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import f5fi  # noqa: E402
import palvelu  # noqa: E402

SECRET = "salainen-avain-1234567890"


def wav_bytes(seconds=0.5, sr=24000, freq=220.0):
    t = np.arange(int(seconds * sr)) / sr
    buf = io.BytesIO()
    sf.write(buf, (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32), sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


class FakeRemote:
    """Lehmus as seen through ssh: squeue, osoite.json, sbatch and the key."""

    def __init__(self, jobs=("RUNNING",), url="http://lehmus-cn6:41234", appear_after=0):
        self.jobs, self.url, self.appear_after = list(jobs), url, appear_after
        self.calls, self.address_reads = [], 0

    def __call__(self, host, command, timeout=60):
        self.calls.append(command)
        if command.startswith("squeue"):
            return "\n".join(self.jobs) + "\n"
        if "osoite.json" in command:
            self.address_reads += 1
            if not self.jobs or self.address_reads <= self.appear_after:
                return ""
            return json.dumps({"url": self.url, "job": 1, "started": "x"})
        if "sbatch" in command:
            self.jobs = ["PENDING"]
            return "777\n"
        if "avaimet.json" in command:
            return SECRET + "\n"
        raise AssertionError(f"odottamaton komento: {command}")


class FakeProc:
    def __init__(self):
        self.terminated = False

    def poll(self):
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True


class FakeHTTP:
    """The service behind the tunnel. `script` is a list of responses for /synthesize: bytes, or an exception."""

    def __init__(self, voices=None, script=None):
        self.voices = voices or {"jooseppi": {"emotions": ["viite_selitys_2"]},
                                 "justiina2": {"emotions": ["neutraali", "tunne_kertoja_b"]}}
        self.script = list(script or [])
        self.requests = []

    def open(self, req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/health"):
            return io.BytesIO(json.dumps({"ok": True, "voices": list(self.voices), "queue": 0}).encode())
        self.requests.append(req)
        assert req.get_header("Authorization") == f"Bearer {SECRET}"
        if url.endswith("/voices"):
            return io.BytesIO(json.dumps(self.voices).encode())
        r = self.script.pop(0) if self.script else wav_bytes()
        if isinstance(r, Exception):
            raise r
        return io.BytesIO(r)


def http_error(code, retry_after=None, msg="x"):
    hdrs = {"Retry-After": str(retry_after)} if retry_after else {}
    return urllib.error.HTTPError("http://x", code, "err", hdrs, io.BytesIO(json.dumps({"error": msg}).encode()))


def make(remote=None, http=None, start=True, logs=None):
    remote = remote or FakeRemote()
    http = http or FakeHTTP()
    tunnels = []

    def tunnel(host, node, port):
        tunnels.append((node, port))
        return f"http://127.0.0.1:{9000 + len(tunnels)}", FakeProc()

    y = palvelu.Yhteys(host="lehmus", ssh=remote, tunnel=tunnel, opener=http, start=start, sleep=lambda s: None,
                       log=(logs.append if logs is not None else lambda m: None))
    return y, remote, http, tunnels


class Connect(unittest.TestCase):
    def test_running_service(self):
        logs = []
        y, remote, http, tunnels = make(logs=logs)
        y.connect()
        self.assertEqual(tunnels, [("lehmus-cn6", 41234)])
        self.assertFalse(any("sbatch" in c for c in remote.calls))
        self.assertNotIn(SECRET, " ".join(logs))

    def test_starts_service_when_none_and_waits(self):
        logs = []
        y, remote, _, tunnels = make(remote=FakeRemote(jobs=(), appear_after=3), logs=logs)
        y.connect()
        sb = [c for c in remote.calls if "sbatch" in c]
        self.assertEqual(len(sb), 1)
        self.assertIn("--reservation=rooliharjoittelu-sovellus", sb[0])
        self.assertEqual(tunnels, [("lehmus-cn6", 41234)])
        self.assertTrue(any("777" in m for m in logs))

    def test_never_stops_or_cancels(self):
        y, remote, _, _ = make(remote=FakeRemote(jobs=()))
        y.connect()
        y.close()
        self.assertFalse(any(w in c for c in remote.calls for w in ("scancel", "stop.sh")))

    def test_start_not_allowed(self):
        y, *_ = make(remote=FakeRemote(jobs=()), start=False)
        with self.assertRaises(palvelu.EiSaatavilla):
            y.connect()

    def test_job_ends_before_ready(self):
        remote = FakeRemote(jobs=(), appear_after=10**6)
        y, *_ = make(remote=remote)
        orig = remote.__call__

        def ssh(host, cmd, timeout=60):
            out = orig(host, cmd, timeout)
            if cmd.startswith("squeue") and remote.address_reads >= 2:
                remote.jobs = []
            return out
        y.ssh = ssh
        with self.assertRaises(palvelu.EiSaatavilla):
            y.connect()

    def test_ssh_failure(self):
        def ssh(host, cmd, timeout=60):
            raise palvelu.EiSaatavilla("ssh lehmus: Permission denied")
        y, *_ = make()
        y.ssh = ssh
        with self.assertRaises(palvelu.EiSaatavilla):
            y.connect()

    def test_key_not_on_command_lines(self):
        """The key is only read from ssh's output; no command sent anywhere contains it."""
        y, remote, http, _ = make()
        y.connect()
        y.synth("jooseppi", "viite_selitys_2", "Hei.", 1)
        self.assertFalse(any(SECRET in c for c in remote.calls))


class Requests(unittest.TestCase):
    def test_synth_body_and_wave(self):
        y, _, http, _ = make()
        y.connect()
        wave, sr = y.synth("justiina2", "neutraali", "Tämä on koe.", 4)
        self.assertEqual(sr, 24000)
        self.assertGreater(len(wave), 1000)
        body = json.loads(http.requests[-1].data)
        self.assertEqual(body, {"voice": "justiina2", "clip": "neutraali", "text": "Tämä on koe.", "seed": 4})

    def test_busy_waits_and_retries(self):
        y, _, http, _ = make(http=FakeHTTP(script=[http_error(503, 2), wav_bytes()]))
        y.connect()
        y.synth("jooseppi", "viite_selitys_2", "Hei.", 1)

    def test_refused_key_reads_again_once(self):
        remote = FakeRemote()
        y, _, http, tunnels = make(remote=remote, http=FakeHTTP(script=[http_error(401), wav_bytes()]))
        y.connect()
        y.synth("jooseppi", "viite_selitys_2", "Hei.", 1)
        self.assertEqual(sum("avaimet.json" in c for c in remote.calls), 2)

    def test_dropped_connection_reopens_tunnel_to_new_address(self):
        remote = FakeRemote()
        y, _, http, tunnels = make(remote=remote, http=FakeHTTP(script=[urllib.error.URLError("down"), wav_bytes()]))
        y.connect()
        remote.url = "http://lehmus-cn3:5000"
        y.synth("jooseppi", "viite_selitys_2", "Hei.", 1)
        self.assertEqual(tunnels[-1], ("lehmus-cn3", 5000))

    def test_dropped_twice_is_unavailable(self):
        err = urllib.error.URLError("down")
        y, *_ = make(http=FakeHTTP(script=[err, err]))
        y.connect()
        with self.assertRaises(palvelu.EiSaatavilla):
            y.synth("jooseppi", "viite_selitys_2", "Hei.", 1)

    def test_bad_request_is_value_error(self):
        y, *_ = make(http=FakeHTTP(script=[http_error(400, msg="tuntematon viite")]))
        y.connect()
        with self.assertRaises(ValueError):
            y.synth("jooseppi", "x", "Hei.", 1)


class Choice(unittest.TestCase):
    def test_service_when_clip_found(self):
        y, *_ = make()
        t = palvelu.valitse_tausta(f5fi.DEFAULT_REF, yhteys=y, log=lambda m: None)
        self.assertIsInstance(t, palvelu.PalveluTausta)
        self.assertEqual((t.voice, t.clip), ("jooseppi", "viite_selitys_2"))

    def test_local_when_clip_missing(self):
        y, *_ = make()
        logs = []
        t = palvelu.valitse_tausta("/x/data/viite/oma.wav", yhteys=y, log=logs.append)
        self.assertIsInstance(t, palvelu.PaikallinenTausta)
        self.assertIn("oma", logs[-1])

    def test_local_when_unreachable(self):
        y, *_ = make()
        y.ssh = mock.Mock(side_effect=palvelu.EiSaatavilla("ssh: Permission denied"))
        logs = []
        t = palvelu.valitse_tausta(f5fi.DEFAULT_REF, yhteys=y, log=logs.append)
        self.assertIsInstance(t, palvelu.PaikallinenTausta)
        self.assertIn("yhteyttä", logs[-1])

    def test_local_on_request_reason_or_ckpt(self):
        y = mock.Mock()
        for kw in ({"paikallinen": True}, {"syy": "--seeds"}, {"ckpt": "base"}):
            t = palvelu.valitse_tausta(f5fi.DEFAULT_REF, yhteys=y, log=lambda m: None, **kw)
            self.assertIsInstance(t, palvelu.PaikallinenTausta)
        y.connect.assert_not_called()

    def test_env_forces_local(self):
        y = mock.Mock()
        with mock.patch.dict(os.environ, {"F5_PAIKALLINEN": "1"}):
            t = palvelu.valitse_tausta(f5fi.DEFAULT_REF, yhteys=y, log=lambda m: None)
        self.assertIsInstance(t, palvelu.PaikallinenTausta)

    def test_find_voice_needs_one_match(self):
        self.assertEqual(palvelu.find_voice({"a": ["x"], "b": ["y"]}, "y"), "b")
        self.assertIsNone(palvelu.find_voice({"a": ["x"], "b": ["x"]}, "x"))
        self.assertIsNone(palvelu.find_voice({"a": ["x"]}, "z"))
        self.assertEqual(palvelu.find_voice({"a": ["x"], "b": ["x"]}, "x", hint="B"), "b")
        self.assertIsNone(palvelu.find_voice({"a": ["x"], "b": ["x"]}, "x", hint="v3"))

    def test_folder_picks_voice(self):
        y, *_ = make(http=FakeHTTP(voices={"jooseppi": {"emotions": ["tunne_kertoja_b"]},
                                           "justiina2": {"emotions": ["tunne_kertoja_b"]}}))
        t = palvelu.valitse_tausta("/x/data/viite/justiina2/tunne_kertoja_b.wav", yhteys=y, log=lambda m: None)
        self.assertEqual((t.voice, t.clip), ("justiina2", "tunne_kertoja_b"))


class ServiceBackend(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.out = os.path.join(self.dir, "puhe.wav")

    def backend(self, script=None, varalla=None, logs=None):
        y, _, http, _ = make(http=FakeHTTP(script=script))
        y.connect()
        return palvelu.PalveluTausta(y, "jooseppi", "viite_selitys_2", varalla=varalla,
                                     log=(logs.append if logs is not None else lambda m: None)), http

    def test_one_take(self):
        t, http = self.backend()
        res = t.synthesize("ref.wav", "viite", "Tämä on koe.", self.out, seed=5)
        self.assertEqual((res.seed, res.takes), (5, []))
        self.assertTrue(os.path.exists(self.out))
        self.assertEqual(len(http.requests), 1)

    def test_candidates_pick_best_by_whisper(self):
        t, http = self.backend()
        heard = iter(["väärin kuultu", "tämä on koe", "tämä on"])
        with mock.patch.object(f5fi, "transcribe", side_effect=lambda w, sr: next(heard)):
            res = t.synthesize("ref.wav", "viite", "Tämä on koe.", self.out, seed=3, candidates=3)
        self.assertEqual(res.seed, 4)
        self.assertEqual([s for s, _, _ in res.takes], [3, 4])  # a perfect take stops early
        seeds = [json.loads(r.data)["seed"] for r in http.requests if r.full_url.endswith("/synthesize")]
        self.assertEqual(seeds, [3, 4])

    def test_short_line_one_take(self):
        t, http = self.backend()
        with mock.patch.object(f5fi, "transcribe") as tr:
            res = t.synthesize("ref.wav", "viite", "Joo.", self.out, candidates=3)
        tr.assert_not_called()
        self.assertEqual(res.takes, [])

    def test_max_pause_applied(self):
        t, _ = self.backend()
        with mock.patch.object(f5fi, "cap_pauses", side_effect=lambda w, sr, a, b: w) as cap:
            t.synthesize("ref.wav", "viite", "Tämä on koe.", self.out, max_pause=0.15, longest_pause=0.25)
        self.assertEqual(cap.call_args[0][2:], (0.15, 0.25))

    def test_unsupported_setting_is_an_error(self):
        t, _ = self.backend()
        with self.assertRaises(TypeError):
            t.synthesize("ref.wav", "viite", "Tämä on koe.", self.out, nfe=16)

    def test_falls_back_to_local_for_the_rest(self):
        err = urllib.error.URLError("down")
        local = mock.Mock()
        local.synthesize.return_value = f5fi.Result("x", 1, [])
        logs = []
        t, _ = self.backend(script=[err, err], varalla=local, logs=logs)
        t.yhteys.ssh = mock.Mock(side_effect=palvelu.EiSaatavilla("ssh"))
        t.synthesize("ref.wav", "viite", "Yksi lause.", self.out)
        t.synthesize("ref.wav", "viite", "Toinen lause.", self.out)
        self.assertEqual(local.synthesize.call_count, 2)
        self.assertTrue(any("paikallisesti" in m for m in logs))



class Tunnel(unittest.TestCase):
    """open_tunnel with a fake ssh process; the port check is the real one, so a test server listens on it."""

    class Proc:
        def __init__(self, exits, code=0, err=""):
            self.exits, self.returncode, self.stderr = exits, code, io.StringIO(err)
            self.terminated = False

        def poll(self):
            return self.returncode if self.exits else None

        def terminate(self):
            self.terminated = True

    def test_own_connection_not_the_shared_master(self):
        calls = []

        def popen(argv, **kw):
            calls.append(argv)
            return self.Proc(exits=True, code=255, err="channel 0: open failed")
        with self.assertRaises(palvelu.EiSaatavilla) as e:
            palvelu.open_tunnel("lehmus", "cn6", 4000, wait_s=1, popen=popen, sleep=lambda s: None)
        self.assertEqual(len(calls), palvelu.TUNNEL_TRIES)
        argv = " ".join(calls[0])
        self.assertIn("ControlMaster=no", argv)
        self.assertIn("ControlPath=none", argv)
        self.assertIn("open failed", str(e.exception))

    def test_retries_and_succeeds(self):
        import socket
        procs = [self.Proc(exits=True, code=0), None]
        server = []

        def popen(argv, **kw):
            p = procs.pop(0)
            if p is None:  # second try: the "tunnel" listens on the asked port
                port = int(argv[argv.index("-L") + 1].split(":")[1])
                srv = socket.socket()
                srv.bind(("127.0.0.1", port))
                srv.listen()
                server.append(srv)
                p = self.Proc(exits=False)
            return p
        try:
            url, proc = palvelu.open_tunnel("lehmus", "cn6", 4000, wait_s=2, popen=popen, sleep=lambda s: None)
        finally:
            for srv in server:
                srv.close()
        self.assertTrue(url.startswith("http://127.0.0.1:"))
        self.assertFalse(proc.exits)

if __name__ == "__main__":
    unittest.main()
