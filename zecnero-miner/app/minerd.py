#!/usr/bin/env python3
"""Miner-bewaker: het enige proces in de container 'miner'.

- Leest de opdracht van het dashboard uit /control (alleen-lezen) en start of
  stopt xmrig-zecnero als kindproces. Geen docker socket, geen netwerkpoort.
- Na het opstarten van de Umbrel gebeurt er 3 minuten niets.
- De miner draait op de laagste prioriteit (nice 19 en SCHED_IDLE) en op een
  vast aantal processorkernen. Lukt dat instellen niet, dan start hij niet.
- De statuspagina van de miner (XMRig HTTP API) luistert alleen op 127.0.0.1
  binnen deze container. De bewaker leest hem uit en schrijft een samenvatting
  naar /status, die het dashboard alleen kan lezen.

De miner zelf is code van een derde en wordt niet vertrouwd: alles wat hij
teruggeeft wordt gecontroleerd en ingekort.
"""

import collections
import os
import secrets
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # nodig met python3 -I

import address as addr
import control
import sources
from util import clean_line, host_uptime, write_json

MINER_BIN = "/usr/local/bin/xmrig-zecnero"
CONTROL_DIR = "/control"
STATUS_DIR = "/status"
STATUS_FILE = "status.json"
BOOT_GRACE_S = 3 * 60
ALGO = "rx/zecnero2"
API_HOST = "127.0.0.1"
API_PORT = 18650
TICK_S = 2
STATUS_EVERY_S = 5
API_EVERY_S = 5
BACKOFF_FIRST_S = 30
BACKOFF_MAX_S = 600
STABLE_AFTER_S = 600
LOG_LINES = 40
BRIDGE_ERROR_EVERY_S = 300

try:                                    # alleen op Linux; op een Mac (tests) niet
    import ctypes as _ctypes
    _LIBC = _ctypes.CDLL("libc.so.6", use_errno=True)
except Exception:
    _LIBC = None


def _pool_args(url, user, tls, fingerprint):
    """Eén pool op de opdrachtregel. De miner hangt -u, -p, --keepalive, --tls
    en --tls-fingerprint aan de laatst genoemde -o; daarom staan ze direct erna."""
    args = ["-o", url, "-u", user, "-p", "x", "--keepalive"]
    if tls:
        args.append("--tls")
        if fingerprint:
            args.append(f"--tls-fingerprint={fingerprint}")
    return args


def build_argv(miner_bin, job, token, api_port=API_PORT, extra=()):
    """De opdrachtregel van de miner. job komt uit control.read en is dus al
    gecontroleerd; pool en adres kunnen geen losse optie zijn.

    Solo: eerst de brug van de eigen node, daarna de pool als reserve. Lukt de
    brug vijf keer niet (de node is nog niet klaar of is uitgezet), dan gaat de
    miner naar de pool, en zodra de brug weer werk heeft terug. Beide minen
    dezelfde keten, dus het rekengeheugen hoeft niet opnieuw opgebouwd."""
    argv = [
        miner_bin,
        "--no-color",
        "--donate-level=0",                 # geen dev fee
        "-a", ALGO,
    ]
    if job.get("mode") == "solo":
        # De brug negeert de gebruikersnaam: de node betaalt zelf naar het adres.
        argv += _pool_args(control.SOLO_BRIDGE, control.WORKER_NAME, False, "")
    argv += _pool_args(job["pool"], f"{job['address']}.{control.WORKER_NAME}", job["tls"], job["fingerprint"])
    argv += [
        f"--threads={job['threads']}",
        f"--randomx-init={job['threads']}",
        "--cpu-priority=0",                 # 0 = laagste (idle)
        "--randomx-wrmsr=-1",               # geen MSR-mod
        "--randomx-no-rdmsr",
        f"--http-host={API_HOST}",          # status alleen binnen deze container
        f"--http-port={api_port}",
        f"--http-access-token={token}",
        "--print-time=60",
        "--retries=5",
        "--retry-pause=10",
    ]
    argv.extend(extra)
    return argv


def read_topology(cpus, base="/sys/devices/system/cpu"):
    """Welke logische processor hoort bij welke fysieke kern?"""
    core_of = {}
    for c in cpus:
        try:
            with open(f"{base}/cpu{c}/topology/physical_package_id") as f:
                pkg = int(f.read().strip())
            with open(f"{base}/cpu{c}/topology/core_id") as f:
                core = int(f.read().strip())
            core_of[c] = (pkg, core)
        except (OSError, ValueError):
            pass
    return core_of


def pick_cpus(allowed, core_of, n):
    """Kies n logische processors, zo veel mogelijk op verschillende fysieke
    kernen, te beginnen bij de hoogste. Kern 0 blijft zo lang mogelijk vrij voor
    de rest van het systeem."""
    allowed = sorted(set(allowed))
    if n >= len(allowed):
        return allowed
    groups = {}
    for c in allowed:
        groups.setdefault(core_of.get(c, ("?", c)), []).append(c)
    cores = sorted(groups.values(), key=lambda g: g[0])
    picked, level = [], 0
    while len(picked) < n:
        added = False
        for g in reversed(cores):
            if level < len(g) and len(picked) < n:
                picked.append(g[level])
                added = True
        if not added:
            break
        level += 1
    return sorted(picked)


def low_priority_setup(cpus):
    """Geeft de functie die in het kindproces draait, vlak voor de miner start.
    Een fout hier laat het starten mislukken: nooit minen op gewone prioriteit."""
    def setup():
        if _LIBC is not None:
            _LIBC.prctl(1, signal.SIGKILL)          # PR_SET_PDEATHSIG: sterft de bewaker, dan de miner ook
        os.setpriority(os.PRIO_PROCESS, 0, 19)
        os.sched_setscheduler(0, os.SCHED_IDLE, os.sched_param(0))
        if cpus:
            os.sched_setaffinity(0, cpus)
    return setup


def default_child_setup(threads):
    if not hasattr(os, "sched_setscheduler"):       # geen Linux: alleen in tests
        return None
    allowed = os.sched_getaffinity(0)
    return low_priority_setup(pick_cpus(allowed, read_topology(allowed), threads))


def fetch_summary(port, token):
    obj = sources.http_get_json(f"http://{API_HOST}:{port}/2/summary", timeout=3, max_bytes=256_000,
                                headers={"Authorization": f"Bearer {token}"})
    return sources.parse_xmrig_summary(obj)


def miner_version(miner_bin):
    """Proefstart: alleen het versienummer opvragen. Er wordt niet gemined."""
    try:
        r = subprocess.run([miner_bin, "--version"], capture_output=True, timeout=15,
                           stdin=subprocess.DEVNULL, env={"HOME": "/tmp", "PATH": "/usr/bin:/bin"})
    except Exception as e:
        return None, f"miner start niet ({type(e).__name__})"
    if r.returncode != 0:
        return None, f"miner gaf code {r.returncode} bij de proefstart"
    first = clean_line((r.stdout or b"").split(b"\n", 1)[0])
    return first or None, ""


class MinerDaemon:
    def __init__(self, control_dir=CONTROL_DIR, status_dir=STATUS_DIR, miner_bin=MINER_BIN,
                 boot_grace_s=BOOT_GRACE_S, uptime_fn=host_uptime, clock=time.time,
                 child_setup_factory=default_child_setup, api_port=API_PORT,
                 fetch=fetch_summary, popen=subprocess.Popen):
        self.desired_path = os.path.join(control_dir, control.DESIRED_FILE)
        self.status_path = os.path.join(status_dir, STATUS_FILE)
        self.miner_bin = miner_bin
        self.boot_grace_s = boot_grace_s
        self.uptime_fn = uptime_fn
        self.clock = clock
        self.child_setup_factory = child_setup_factory
        self.api_port = api_port
        self.fetch = fetch
        self.popen = popen

        self.t0 = clock()
        self.proc = None
        self.job = None
        self.token = ""
        self.started = None
        self.fails = 0
        self.next_try = 0.0
        self.last_exit = None
        self.summary = None
        self.last_api = 0.0
        self.last_status = 0.0
        self.last_state = None
        self.state = "GESTOPT"
        self.reason = ""
        self.version = None
        self.version_error = ""
        self.log = collections.deque(maxlen=LOG_LINES)
        self._log_lock = threading.Lock()

    # ------------------------------------------------------------ hulpjes
    def note(self, text):
        with self._log_lock:
            self.log.append(time.strftime("%H:%M:%S ") + "[bewaker] " + text[:280])

    def _reader(self, proc, secret):
        last_bridge_error = 0.0
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = clean_line(raw, secret)
                if not line:
                    continue
                # Zolang de eigen node niet klaar is, probeert de miner elke 10 s
                # de brug. Eén regel per 5 minuten is genoeg.
                if f"[{control.SOLO_BRIDGE}]" in line and "error" in line:
                    now = time.monotonic()
                    if now - last_bridge_error < BRIDGE_ERROR_EVERY_S:
                        continue
                    last_bridge_error = now
                    line += "  (de eigen node is nog niet klaar; de miner werkt zolang via de pool)"
                with self._log_lock:
                    self.log.append(line)
        except Exception:
            pass

    def grace_left(self, now):
        up = self.uptime_fn()
        if up is None:                       # uptime onleesbaar: tel vanaf onze eigen start
            up = now - self.t0
        return max(0.0, self.boot_grace_s - up)

    # ------------------------------------------------------- start en stop
    def _start(self, job, now):
        self.token = secrets.token_hex(16)
        argv = build_argv(self.miner_bin, job, self.token, self.api_port)
        try:
            setup = self.child_setup_factory(job["threads"]) if self.child_setup_factory else None
            self.proc = self.popen(
                argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                cwd="/tmp", env={"HOME": "/tmp", "PATH": "/usr/bin:/bin"},
                preexec_fn=setup, close_fds=True)
        except Exception as e:
            self.proc = None
            self._failed(now, f"De miner kon niet starten ({type(e).__name__}: {str(e)[:120]}).")
            return
        self.job = dict(job)
        self.started = now
        self.summary = None
        self.last_api = now
        where = (f"de eigen node (reserve: {job['pool']})" if job.get("mode") == "solo" else job["pool"])
        self.note(f"Miner gestart met {job['threads']} threads op {where}.")
        threading.Thread(target=self._reader, args=(self.proc, self.token), daemon=True).start()

    def _stop(self, why):
        proc = self.proc
        if proc is None:
            return
        self.note(f"Miner stoppen: {why}")
        try:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        except Exception:
            pass
        self._close(proc)
        self.proc = None
        self.job = None
        self.started = None
        self.summary = None
        self.token = ""

    @staticmethod
    def _close(proc):
        try:
            if proc.stdout:
                proc.stdout.close()
        except Exception:
            pass

    def _failed(self, now, text):
        self.fails += 1
        delay = min(BACKOFF_FIRST_S * (2 ** (self.fails - 1)), BACKOFF_MAX_S)
        self.next_try = now + delay
        self.last_exit = text
        self.note(f"{text} Nieuwe poging over {int(delay)} s.")

    # ------------------------------------------------------------- één ronde
    def tick(self):
        now = self.clock()
        desired = control.read(self.desired_path)
        grace = self.grace_left(now)

        if self.proc is not None and self.proc.poll() is not None:
            rc = self.proc.returncode
            self._close(self.proc)
            self.proc = None
            self.job = None
            self.started = None
            self.summary = None
            self._failed(now, f"De miner stopte onverwacht (code {rc}).")

        want = desired["run"] and grace <= 0

        if not desired["run"]:
            self.fails = 0
            self.next_try = 0.0

        if self.proc is not None:
            if not desired["run"]:
                self._stop(desired["reason"] or "gestopt")
            elif grace > 0:
                self._stop("wachttijd na opstarten")
            elif not control.same_job(self.job, desired):
                self._stop("instellingen gewijzigd")

        started_now = False
        if want and self.proc is None and now >= self.next_try:
            self._start(desired, now)
            started_now = True

        if self.proc is not None:
            if now - self.last_api >= API_EVERY_S:
                self.last_api = now
                try:
                    self.summary = self.fetch(self.api_port, self.token)
                except Exception:
                    self.summary = None
            if self.fails and self.started is not None and now - self.started >= STABLE_AFTER_S:
                self.fails = 0

        # toestand voor het dashboard
        if not desired["run"]:
            self.state, self.reason = "GESTOPT", desired["reason"]
        elif grace > 0:
            self.state = "WACHT_OPSTART"
            self.reason = (f"De Umbrel is net opgestart. Minen begint over {int(grace // 60) + 1} min, "
                           f"zodat je andere apps eerst rustig kunnen starten.")
        elif self.proc is not None:
            hr = self.summary["hashrate"] if self.summary else None
            if hr and any(v is not None for v in hr):
                self.state, self.reason = "DRAAIT", ""
            else:
                self.state = "START"
                self.reason = "De miner start. Het opbouwen van het rekengeheugen duurt een paar minuten."
        else:
            self.state = "WACHT_NA_FOUT"
            wait = max(0, int(self.next_try - now))
            self.reason = f"{self.last_exit or 'De miner draait niet.'} Nieuwe poging over {wait} s."

        # Na een (her)start meteen: dan ziet het dashboard de nieuwe stand (pool of solo) direct.
        if started_now or self.state != self.last_state or now - self.last_status >= STATUS_EVERY_S:
            self.write_status(now, desired, grace)
        return self.state

    def write_status(self, now, desired, grace):
        up = self.uptime_fn()
        with self._log_lock:
            log = list(self.log)
        status = {
            "v": 1,
            "ts": int(now),
            "state": self.state,
            "reason": self.reason,
            "desired_run": bool(desired["run"]),
            "grace_left_s": int(grace),
            "host_uptime_s": int(up) if up is not None else None,
            "threads": self.job["threads"] if self.job else None,
            "mode": self.job.get("mode", "pool") if self.job else None,
            "pool": self.job["pool"] if self.job else None,
            "tls": self.job["tls"] if self.job else None,
            "running": self.proc is not None,
            "started_ts": int(self.started) if self.started else None,
            "fails": self.fails,
            "miner": self.summary,
            "miner_version": self.version,
            "miner_version_error": self.version_error,
            "log": log,
        }
        try:
            write_json(self.status_path, status, sync=False)
            self.last_status = now
            self.last_state = self.state
        except OSError:
            pass

    # ------------------------------------------------------------ hoofdlus
    def run(self, stop_event):
        self.version, self.version_error = miner_version(self.miner_bin)
        self.note(f"Bewaker gestart. Miner: {self.version or self.version_error}.")
        while not stop_event.is_set():
            try:
                self.tick()
            except Exception as e:            # de bewaker mag nooit omvallen
                self.note(f"Fout in de bewaker: {type(e).__name__}: {str(e)[:160]}")
            stop_event.wait(TICK_S)
        self._stop("container stopt")
        self.state, self.reason = "GESTOPT", "De app is gestopt."
        self.write_status(self.clock(), control.stopped("De app is gestopt."), 0)


def dry_run_check(miner_bin=MINER_BIN):
    """Proefstart voor de containertest: de echte opdrachtregels (pool en solo)
    met --dry-run. De miner controleert dan alleen of hij de opties begrijpt en
    stopt meteen. Er wordt geen verbinding gemaakt en niet gemined."""
    fake_address = addr.bech32m_encode(addr.ADDRESS_HRP, [0] * 98)
    worst = 0
    for mode in ("pool", "solo"):
        job = {"mode": mode, "address": fake_address, "pool": addr.OFFICIAL_POOL, "tls": True,
               "fingerprint": addr.OFFICIAL_FINGERPRINT, "threads": 1}
        argv = build_argv(miner_bin, job, secrets.token_hex(16), extra=("--dry-run",))
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=60, cwd="/tmp", env={"HOME": "/tmp", "PATH": "/usr/bin:/bin"})
        out = r.stdout or b""
        print(f"--- proefstart {mode}: code {r.returncode}")
        for raw in out.splitlines()[-25:]:
            print(clean_line(raw))
        rc = r.returncode
        # De miner moet in de solo-stand twee pools zien, de brug eerst.
        if rc == 0 and mode == "solo" and not (b"POOL #2" in out and control.SOLO_BRIDGE.encode() in out):
            print("FOUT: de solo-opdrachtregel geeft niet de brug én de pool")
            rc = 1
        worst = worst or rc
    return worst


def main(argv):
    if len(argv) > 1 and argv[1] == "--proefstart":
        return dry_run_check()
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    MinerDaemon().run(stop)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
