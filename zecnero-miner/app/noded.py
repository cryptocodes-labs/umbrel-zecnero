#!/usr/bin/env python3
"""Node-bewaker: het enige proces in de container 'node'. Doet alleen iets in de
solo-stand.

- Leest de opdracht van het dashboard uit /control (alleen-lezen). Staat de stand
  op solo en heeft het adres een Orchard-ontvanger, dan start hij zecnerod, de
  eigen Zecnero-node. In de pool-stand draait hier niets.
- De node bewaart de keten in /node, een eigen map onder de app-data. De
  instellingen van node en brug en het RPC-wachtwoord (cookie) staan in /tmp,
  in het geheugen, en worden bij elke start opnieuw gemaakt uit de opdracht. Zo
  kan geen ander programma het uitbetaaladres van de node veranderen.
- De RPC van de node luistert alleen op 127.0.0.1 binnen deze container.
- Pas als de node bij is, genoeg verbindingen heeft, met de explorer overeenkomt
  en de brug een blok kan samenstellen dat de node goedkeurt, start hij de brug
  (zecnero-bridge). De miner vindt die vanzelf. Gaat er iets mis, dan stopt de
  brug en mint de miner via de pool verder.
- Schrijft een samenvatting naar /node/noded-status.json voor het dashboard, en
  gevonden blokken naar /node/blokken.json.

zecnerod en zecnero-bridge zijn code van een derde en worden niet vertrouwd:
alles wat ze teruggeven wordt gecontroleerd en ingekort.
"""

import base64
import collections
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # nodig met python3 -I

import control
import sources
from util import clean_line, is_num, read_json, write_json

ZECNEROD = "/usr/local/bin/zecnerod"
BRIDGE = "/usr/local/bin/zecnero-bridge"
NODE_DIR = "/node"
CONTROL_DIR = "/control"
RUN_DIR = "/tmp/run"
STATUS_FILE = "noded-status.json"
BLOCKS_FILE = "blokken.json"
CHAIN_SUBDIR = "zecnerod"
RPC_PORT = 8732
P2P_PORT = 8733
TICK_S = 5
CHECK_EVERY_S = 30
EXPLORER_EVERY_S = 300
STATUS_EVERY_S = 5
MIN_PEERS = 2
MAX_TIP_AGE_S = 20 * 60
MAX_BEHIND = 3
EXPLORER_STALE_BLOCKS = 30
FAILS_BEFORE_STOP = 2
TEMPLATE_TIMEOUT_S = 300
TEMPLATE_RETRY_S = 300
RPC_GRACE_S = 15 * 60
BACKOFF_FIRST_S = 30
BACKOFF_MAX_S = 900
EOS_RETRY_S = 6 * 3600
STOP_WAIT_S = 30
BRIDGE_STOP_WAIT_S = 5
MATURITY = 100
MAX_BLOCKS = 200
LOG_LINES = 40
NICE = 10
# Een share per ~15 s bij 3,7 kH/s: genoeg om te zien dat de brug werkt, en de
# brug hoeft er weinig na te rekenen.
SHARE_DIFFICULTY = 50_000
# zecnerod 1.0.0 stopt 105 dagen aan blokken na de lancering (einde
# ondersteuning, zebrad/src/components/sync/end_of_support.rs): hoogte 0 plus
# 105 x 1152. Daarna is een nieuwe versie van de node nodig.
BLOCKS_PER_DAY = 1152
EOS_HEIGHT = 105 * BLOCKS_PER_DAY
EOS_WARN_DAYS = 14

CHILD_ENV = {"HOME": "/tmp", "PATH": "/usr/bin:/bin", "NO_COLOR": "1"}
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")

try:                                    # alleen op Linux; op een Mac (tests) niet
    import ctypes as _ctypes
    _LIBC = _ctypes.CDLL("libc.so.6", use_errno=True)
except Exception:
    _LIBC = None


# ------------------------------------------------------------- instellingen

def toml_str(value) -> str:
    """Een TOML-tekst. Een JSON-tekst met alleen ASCII is ook geldige TOML."""
    return json.dumps(str(value), ensure_ascii=True)


def node_config(address, state_dir, cookie_dir, network="Mainnet", rpc_addr=f"127.0.0.1:{RPC_PORT}",
                p2p_addr=f"0.0.0.0:{P2P_PORT}", network_cache=True, ephemeral=False) -> str:
    """zecnerod.toml. Alles wat niet genoemd wordt blijft op de standaard van de
    node (onder meer de seed-nodes van Zecnero). De ingebouwde miner staat uit
    en zit ook niet in het programma."""
    cache = toml_str(os.path.join(state_dir, "network")) if network_cache else "false"
    return "\n".join([
        "# Gemaakt door Zecnero Miner bij elke start. Wijzigingen gaan verloren.",
        "[network]",
        f"network = {toml_str(network)}",
        f"listen_addr = {toml_str(p2p_addr)}",
        f"cache_dir = {cache}",
        "",
        "[state]",
        f"cache_dir = {toml_str(state_dir)}",
        f"ephemeral = {'true' if ephemeral else 'false'}",
        "",
        "[rpc]",
        f"listen_addr = {toml_str(rpc_addr)}",
        f"cookie_dir = {toml_str(cookie_dir)}",
        "enable_cookie_auth = true",
        "",
        "[mining]",
        f"miner_address = {toml_str(address)}",
        "internal_miner = false",
        "",
        "[tracing]",
        "use_color = false",
        "force_use_color = false",
        "",
    ])


def bridge_config(rpc_addr, cookie_path, network="Mainnet",
                  listen_addr=f"0.0.0.0:{control.SOLO_BRIDGE_PORT}") -> str:
    """zecnero-bridge.toml. De brug heeft geen wachtwoord: alleen de miner van
    deze app hoort hem te gebruiken, en hij is niet buiten de Umbrel bereikbaar."""
    return "\n".join([
        "# Gemaakt door Zecnero Miner bij elke start. Wijzigingen gaan verloren.",
        "[node]",
        f"rpc_url = {toml_str('http://' + rpc_addr)}",
        f"cookie_path = {toml_str(cookie_path)}",
        f"network = {toml_str(network)}",
        "",
        "[mining]",
        "long_poll = true",
        "",
        "[stratum]",
        f"listen_addr = {toml_str(listen_addr)}",
        "max_connections = 4",
        "max_connections_per_address = 2",
        f"share_difficulty = {SHARE_DIFFICULTY}",
        "",
    ])


# ---------------------------------------------------------------------- RPC

class RpcError(Exception):
    pass


class Rpc:
    """JSON-RPC naar zecnerod op 127.0.0.1, met het wachtwoord uit de cookie."""

    def __init__(self, rpc_addr, cookie_path, timeout=10):
        if not rpc_addr.startswith("127.0.0.1:"):
            raise ValueError("de RPC van de node hoort alleen op 127.0.0.1")
        self.url = f"http://{rpc_addr}"
        self.cookie_path = cookie_path
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self, method, params=None):
        try:
            with open(self.cookie_path, "rb") as f:
                cookie = f.read(512).strip()
        except OSError:
            raise RpcError("de node heeft nog geen RPC-cookie geschreven") from None
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}).encode()
        req = urllib.request.Request(self.url, data=body, method="POST", headers={
            "Content-Type": "application/json",
            "Authorization": "Basic " + base64.b64encode(cookie).decode("ascii")})
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                raw = r.read(4_000_001)
        except urllib.error.HTTPError as e:
            raw = e.read(64_000)
            if not raw:
                raise RpcError(f"antwoord {e.code}") from None
        except Exception as e:
            raise RpcError(f"geen verbinding ({type(e).__name__})") from None
        if len(raw) > 4_000_000:
            raise RpcError("antwoord te groot")
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise RpcError("antwoord is geen JSON") from None
        if not isinstance(obj, dict):
            raise RpcError("onverwacht antwoord")
        err = obj.get("error")
        if err:
            msg = err.get("message") if isinstance(err, dict) else err
            raise RpcError(clean_line(str(msg).encode())[:160])
        return obj.get("result")


# -------------------------------------------------------- uitvoer van de brug

_FIELD_HEIGHT = re.compile(r"\bheight=(\d{1,9})\b")
_FIELD_BLOCK = re.compile(r"\bblock=([0-9a-f]{64})\b")


def parse_bridge_line(line):
    """Herken de regels van de brug die ertoe doen. Geeft (soort, gegevens) of None.
    De tekst komt uit zecnero-bridge 0.2.0 (src/stratum.rs en src/lib.rs)."""
    h = _FIELD_HEIGHT.search(line)
    height = int(h.group(1)) if h else None
    b = _FIELD_BLOCK.search(line)
    block = b.group(1) if b else None
    if "share meets the network target, submitting the block" in line:
        return "found", {"height": height, "hash": block}
    if "the node accepted the block" in line:
        return "accepted", {"height": height, "hash": block}
    if "the node rejected the block" in line:
        return "rejected", {"height": height, "hash": block}
    # "did not take" (bijvoorbeeld 'inconclusive') en "could not submit": de
    # uitkomst is onzeker. Het blok blijft 'ingediend'; de keten beslist.
    if "share accepted" in line:
        return "share", {}
    if "miner logged in" in line:
        return "login", {"height": height}
    if "new work" in line and "no new work" not in line and height is not None:
        return "work", {"height": height}
    m = re.search(r"serving work at height (\d{1,9})", line)
    if m:
        return "work", {"height": int(m.group(1))}
    return None


def load_blocks(path):
    raw = read_json(path, max_bytes=512_000)
    out = []
    if isinstance(raw, dict) and isinstance(raw.get("blocks"), list):
        for b in raw["blocks"][-MAX_BLOCKS:]:
            if not isinstance(b, dict):
                continue
            height = b.get("height")
            if not (isinstance(height, int) and not isinstance(height, bool) and 0 <= height < 10 ** 9):
                continue
            h = b.get("hash") if isinstance(b.get("hash"), str) and _HASH_RE.match(b["hash"]) else None
            status = b.get("status") if b.get("status") in BLOCK_STATES else "ingediend"
            out.append({"height": height, "hash": h, "status": status,
                        "ts": int(b["ts"]) if is_num(b.get("ts")) else 0,
                        "conf": int(b["conf"]) if is_num(b.get("conf")) and b["conf"] >= 0 else None})
    return out


# Wat er met een gevonden blok gebeurde, van onzeker naar zeker.
BLOCK_STATES = ("ingediend", "geweigerd", "in de keten", "verweesd", "rijp")


# ------------------------------------------------------------ de bewaker

def _child_setup():
    if _LIBC is not None:
        _LIBC.prctl(1, signal.SIGKILL)              # PR_SET_PDEATHSIG: sterft de bewaker, dan dit ook
    os.setpriority(os.PRIO_PROCESS, 0, NICE)        # boven de miner (die draait op 'idle'), onder de rest


def default_child_setup():
    return _child_setup if hasattr(os, "sched_setscheduler") else None


class NodeDaemon:
    def __init__(self, node_dir=NODE_DIR, control_dir=CONTROL_DIR, run_dir=RUN_DIR,
                 zecnerod=ZECNEROD, bridge=BRIDGE, clock=time.time, popen=subprocess.Popen,
                 run=None, rpc_factory=Rpc, explorer=sources.fetch_explorer_tip,
                 child_setup=None, rpc_addr=f"127.0.0.1:{RPC_PORT}"):
        self.node_dir = node_dir
        self.desired_path = os.path.join(control_dir, control.DESIRED_FILE)
        self.run_dir = run_dir
        self.zecnerod = zecnerod
        self.bridge_bin = bridge
        self.clock = clock
        self.popen = popen
        self.run_cmd = run or self._run_stoppable
        self.stop_event = threading.Event()
        self.explorer = explorer
        self.child_setup = child_setup if child_setup is not None else default_child_setup()
        self.rpc_addr = rpc_addr
        self.cookie_dir = os.path.join(run_dir, "rpc")
        self.rpc = rpc_factory(rpc_addr, os.path.join(self.cookie_dir, ".cookie"))
        self.status_path = os.path.join(node_dir, STATUS_FILE)
        self.blocks_path = os.path.join(node_dir, BLOCKS_FILE)
        self.node_cfg = os.path.join(run_dir, "zecnerod.toml")
        self.bridge_cfg = os.path.join(run_dir, "zecnero-bridge.toml")

        self.lock = threading.Lock()
        self.node = None
        self.node_address = ""
        self.want_address = ""
        self.node_started = None
        self.bridge = None
        self.bridge_started = None
        self.fails = 0
        self.next_try = 0.0
        self.next_check = 0.0
        self.next_template = 0.0
        self.gate_fails = 0
        self.eos = False
        self.state = "UIT"
        self.reason = ""
        self.last_status = 0.0
        self.last_state = None
        self.info = {}
        self.explorer_info = {"ok": None, "height": None, "ts": 0, "note": ""}
        self.explorer_next = 0.0
        self.template_s = None
        self.template_ts = None
        self.template_note = ""
        self.shares = 0
        self.last_login = None
        self.last_work = None
        self.work_height = None
        self.node_version = None
        self.bridge_version = None
        self.node_log = collections.deque(maxlen=LOG_LINES)
        self.bridge_log = collections.deque(maxlen=LOG_LINES)
        self.blocks = load_blocks(self.blocks_path)

    # ------------------------------------------------------------ hulpjes
    def note(self, text):
        with self.lock:
            self.node_log.append(time.strftime("%H:%M:%S ") + "[bewaker] " + text[:280])

    def _set(self, state, reason):
        self.state, self.reason = state, reason

    def dir_writable(self):
        test = os.path.join(self.node_dir, ".schrijftest")
        try:
            with open(test, "w") as f:
                f.write("ok")
            os.unlink(test)
            return True
        except OSError:
            return False

    def _spawn(self, argv):
        return self.popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          cwd="/tmp", env=dict(CHILD_ENV), preexec_fn=self.child_setup, close_fds=True)

    def _run_stoppable(self, argv, capture_output=True, timeout=60, stdin=None, env=None):
        """Als subprocess.run, maar stopt meteen als de container stopt. Anders
        kan een proef van 5 minuten het netjes afsluiten van de node in de weg
        zitten."""
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                cwd="/tmp", env=env, preexec_fn=self.child_setup, close_fds=True)
        end = time.monotonic() + timeout
        while True:
            try:
                out, err = proc.communicate(timeout=0.5)
                return subprocess.CompletedProcess(argv, proc.returncode, out, err)
            except subprocess.TimeoutExpired:
                if self.stop_event.is_set() or time.monotonic() > end:
                    proc.kill()
                    proc.communicate()
                    raise subprocess.TimeoutExpired(argv, timeout) from None

    @staticmethod
    def _stop_proc(proc, wait=STOP_WAIT_S):
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)         # zecnerod sluit dan netjes af
                try:
                    proc.wait(timeout=wait)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
        except Exception:
            pass
        try:
            if proc.stdout:
                proc.stdout.close()
        except Exception:
            pass

    def version_of(self, binary):
        try:
            r = self.run_cmd([binary, "--version"], capture_output=True, timeout=15,
                             stdin=subprocess.DEVNULL, env=dict(CHILD_ENV))
        except Exception as e:
            return f"start niet ({type(e).__name__})"
        line = clean_line((r.stdout or b"").split(b"\n", 1)[0])
        return line or f"code {r.returncode}"

    # ------------------------------------------------------------ lezers
    def _node_reader(self, proc):
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = clean_line(raw)
                if not line:
                    continue
                with self.lock:
                    self.node_log.append(line)
                    if "release is too old and refuses to run" in line:
                        self.eos = True
        except Exception:
            pass

    def _bridge_reader(self, proc):
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = clean_line(raw)
                if not line:
                    continue
                event = parse_bridge_line(line)
                with self.lock:
                    if event is None or event[0] not in ("share", "work"):
                        self.bridge_log.append(line)        # shares en nieuw werk zijn te talrijk
                    if event:
                        self._on_bridge_event(*event)
        except Exception:
            pass

    def _on_bridge_event(self, kind, data):
        """Onder self.lock."""
        now = int(self.clock())
        if kind == "share":
            self.shares += 1
        elif kind == "login":
            self.last_login = now
        elif kind == "work":
            self.last_work = now
            if data.get("height") is not None:
                self.work_height = data["height"]
        elif kind in ("found", "accepted", "rejected") and data.get("height") is not None:
            for b in self.blocks:
                if b["height"] == data["height"] and (not data["hash"] or not b["hash"] or b["hash"] == data["hash"]):
                    b["hash"] = b["hash"] or data["hash"]
                    if kind == "rejected":
                        b["status"] = "geweigerd"
                    break
            else:
                self.blocks.append({"height": data["height"], "hash": data["hash"],
                                    "status": "geweigerd" if kind == "rejected" else "ingediend",
                                    "ts": now, "conf": None})
                self.blocks = self.blocks[-MAX_BLOCKS:]
            self._save_blocks()

    def _save_blocks(self):
        try:
            write_json(self.blocks_path, {"v": 1, "blocks": self.blocks})
        except OSError:
            pass

    # ----------------------------------------------------- start en stop
    def write_configs(self, address):
        os.makedirs(self.cookie_dir, mode=0o700, exist_ok=True)
        chain = os.path.join(self.node_dir, CHAIN_SUBDIR)
        os.makedirs(chain, mode=0o700, exist_ok=True)
        for path, text in ((self.node_cfg, node_config(address, chain, self.cookie_dir, rpc_addr=self.rpc_addr)),
                           (self.bridge_cfg, bridge_config(self.rpc_addr, os.path.join(self.cookie_dir, ".cookie")))):
            fd, tmp = tempfile.mkstemp(dir=self.run_dir, prefix=".tmp-")
            with os.fdopen(fd, "w") as f:
                f.write(text)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)

    def check_config(self):
        """zecnerod check-config: begrijpt de node de instellingen en het adres?"""
        try:
            r = self.run_cmd([self.zecnerod, "-c", self.node_cfg, "check-config"], capture_output=True,
                             timeout=60, stdin=subprocess.DEVNULL, env=dict(CHILD_ENV))
        except Exception as e:
            return False, f"de node start niet ({type(e).__name__})"
        out = clean_line(((r.stdout or b"") + b" " + (r.stderr or b"")).strip().split(b"\n")[-1])
        return r.returncode == 0, out

    def start_node(self, address, now):
        os.makedirs(self.run_dir, mode=0o700, exist_ok=True)
        self.write_configs(address)
        ok, line = self.check_config()
        if not ok:
            self._failed(now, f"De node weigert de instellingen: {line}", state="ADRES_FOUT", delay=600)
            return
        try:
            self.node = self._spawn([self.zecnerod, "-c", self.node_cfg, "start"])
        except Exception as e:
            self.node = None
            self._failed(now, f"De node kon niet starten ({type(e).__name__}).")
            return
        self.node_address = address
        self.node_started = now
        self.next_check = now + 10
        self.gate_fails = 0
        self.info = {}
        self.eos = False
        self.note("Eigen node gestart.")
        threading.Thread(target=self._node_reader, args=(self.node,), daemon=True).start()

    def start_bridge(self, now):
        try:
            self.bridge = self._spawn([self.bridge_bin, "-c", self.bridge_cfg])
        except Exception as e:
            self.bridge = None
            self.note(f"De brug kon niet starten ({type(e).__name__}).")
            self.next_template = now + TEMPLATE_RETRY_S
            return
        self.bridge_started = now
        self.last_work = now
        self.note(f"Brug gestart op poort {control.SOLO_BRIDGE_PORT}: de miner kan nu solo minen.")
        threading.Thread(target=self._bridge_reader, args=(self.bridge,), daemon=True).start()

    def stop_bridge(self, why):
        if self.bridge is None:
            return
        self.note(f"Brug stoppen: {why}")
        self._stop_proc(self.bridge, wait=BRIDGE_STOP_WAIT_S)
        self.bridge = None
        self.bridge_started = None

    def stop_node(self, why):
        self.stop_bridge(why)
        if self.node is None:
            return
        self.note(f"Node stoppen: {why}")
        self._stop_proc(self.node)
        self.node = None
        self.node_started = None
        self.node_address = ""
        self.info = {}

    def _failed(self, now, text, state="FOUT", delay=None):
        self.fails += 1
        if delay is None:
            delay = min(BACKOFF_FIRST_S * (2 ** (self.fails - 1)), BACKOFF_MAX_S)
        self.next_try = now + delay
        self._set(state, f"{text} Nieuwe poging over {int(delay // 60) + 1} min.")
        self.note(text)

    # ------------------------------------------------------- de controles
    def gather(self, now):
        """Lees de toestand van de node via RPC. Geeft een dict of gooit RpcError."""
        bci = self.rpc.call("getblockchaininfo")
        if not isinstance(bci, dict):
            raise RpcError("onverwacht antwoord op getblockchaininfo")
        height = bci.get("blocks")
        tip = bci.get("bestblockhash")
        est = bci.get("estimatedheight")
        if not (isinstance(height, int) and not isinstance(height, bool) and 0 <= height < 10 ** 9):
            raise RpcError("geen blokhoogte")
        if not (isinstance(tip, str) and _HASH_RE.match(tip)):
            raise RpcError("geen laatste blok")
        est = est if isinstance(est, int) and not isinstance(est, bool) and 0 <= est < 10 ** 9 else height
        peers = self.rpc.call("getpeerinfo")
        peers = len(peers) if isinstance(peers, list) else None
        tip_age = None
        try:
            header = self.rpc.call("getblockheader", [tip, True])
            t = header.get("time") if isinstance(header, dict) else None
            if is_num(t) and t > 0:
                tip_age = max(0, int(now - t))
        except RpcError:
            pass
        return {"height": height, "tip": tip, "est_height": max(est, height), "peers": peers, "tip_age_s": tip_age}

    def check_explorer(self, now, info):
        """Vergelijk met explorer.zecnero.org. Onbereikbaar is geen fout (dan
        blijft het oordeel 'onbekend'); een ander blok op dezelfde hoogte wel."""
        if now < self.explorer_next:
            return self.explorer_info
        self.explorer_next = now + EXPLORER_EVERY_S
        try:
            ex = self.explorer()
        except sources.SourceError as e:
            self.explorer_info = {"ok": None, "height": None, "ts": int(now), "note": f"Explorer niet bruikbaar: {e}."}
            return self.explorer_info
        ok, note = None, ""
        if ex["height"] > info["height"]:
            behind = ex["height"] - info["height"]
            ok = behind <= MAX_BEHIND
            if not ok:
                note = f"De node loopt {behind} blokken achter op de explorer."
        elif info["height"] - ex["height"] > EXPLORER_STALE_BLOCKS:
            note = "De explorer loopt achter; niet vergeleken."
        else:
            try:
                same = self.rpc.call("getblockhash", [ex["height"]]) == ex["tip_hash"]
            except RpcError:
                same = None
            ok = same
            if same is False:
                note = f"Op hoogte {ex['height']} heeft de node een ander blok dan de explorer: een andere keten."
        self.explorer_info = {"ok": ok, "height": ex["height"], "ts": int(now), "note": note}
        return self.explorer_info

    def problems(self, now, info):
        out = []
        if info["height"] < info["est_height"] - 2:
            pct = 100.0 * info["height"] / info["est_height"] if info["est_height"] else 0
            out.append(("SYNC", f"De node haalt de keten in: blok {info['height']} van ongeveer "
                                f"{info['est_height']} ({min(pct, 99.9):.1f}%)."))
        if info["peers"] is not None and info["peers"] < MIN_PEERS:
            out.append(("WACHT", f"De node heeft {info['peers']} verbinding(en) met andere nodes; "
                                 f"minstens {MIN_PEERS} nodig."))
        if info["tip_age_s"] is not None and info["tip_age_s"] > MAX_TIP_AGE_S:
            out.append(("WACHT", f"Het laatste blok van de node is {info['tip_age_s'] // 60} minuten oud."))
        ex = self.check_explorer(now, info)
        if ex["ok"] is False:
            out.append(("WACHT", ex["note"]))
        if self.bridge is not None and self.last_work and now - self.last_work > MAX_TIP_AGE_S:
            out.append(("WACHT", "De brug kreeg 20 minuten geen nieuw werk van de node."))
        return out

    def check_template(self):
        """zecnero-bridge --check-template: kan de brug een blok samenstellen dat
        de node goedkeurt? Er wordt niet gerekend. Geeft (code, regel, seconden)."""
        t0 = time.monotonic()
        try:
            r = self.run_cmd([self.bridge_bin, "-c", self.bridge_cfg, "--check-template"], capture_output=True,
                             timeout=TEMPLATE_TIMEOUT_S, stdin=subprocess.DEVNULL, env=dict(CHILD_ENV))
        except subprocess.TimeoutExpired:
            if self.stop_event.is_set():
                return 130, "afgebroken: de app stopt", time.monotonic() - t0
            return 124, "geen antwoord binnen 5 minuten", time.monotonic() - t0
        except Exception as e:
            return 125, f"de brug start niet ({type(e).__name__})", time.monotonic() - t0
        line = clean_line((r.stdout or b"").strip().split(b"\n")[-1])
        return r.returncode, line, time.monotonic() - t0

    def refresh_blocks(self, info):
        """Staan de gevonden blokken nog in de keten, en zijn ze al rijp? De
        vragen aan de node gaan buiten het slot, zodat de lezers van node en
        brug nooit hoeven te wachten."""
        with self.lock:
            todo = [(b["height"], b["hash"]) for b in self.blocks
                    if b["status"] not in ("geweigerd", "rijp", "verweesd") and b["hash"]
                    and b["height"] <= info["height"]]
        updates = {}
        for height, block_hash in todo:
            try:
                here = self.rpc.call("getblockhash", [height])
            except RpcError:
                continue
            conf = info["height"] - height + 1
            if here == block_hash:
                updates[(height, block_hash)] = ("rijp" if conf >= MATURITY else "in de keten", conf)
            elif conf > 10:
                updates[(height, block_hash)] = ("verweesd", conf)
        if not updates:
            return
        with self.lock:
            for b in self.blocks:
                new = updates.get((b["height"], b["hash"]))
                if new and b["status"] not in ("geweigerd", "rijp", "verweesd"):
                    b["status"], b["conf"] = new
            self._save_blocks()

    # ------------------------------------------------------------- één ronde
    def tick(self):
        now = self.clock()
        want = control.read_solo(self.desired_path)

        if not want["solo"]:
            self.stop_node("de solo-stand staat uit")
            self.fails, self.next_try = 0, 0.0
            self._set("UIT", want["reason"])
            return self._maybe_status(now)

        if want["address"] != self.want_address:
            # Een ander adres: niet wachten op een eerdere fout met het oude.
            self.want_address = want["address"]
            self.fails, self.next_try = 0, 0.0
        if self.node is not None and self.node_address != want["address"]:
            self.stop_node("het uitbetaaladres is gewijzigd")

        if self.node is not None and self.node.poll() is not None:
            rc = self.node.returncode
            self._stop_proc(self.node)
            self.node = None
            self.stop_bridge("de node is gestopt")
            if self.eos:
                self._failed(now, "Deze versie van de node is verouderd en weigert te draaien (einde "
                                  "ondersteuning). Er is een update van de app nodig; tot dan mint de miner via de pool.",
                             state="VEROUDERD", delay=EOS_RETRY_S)
            else:
                self._failed(now, f"De node stopte onverwacht (code {rc}).")
            return self._maybe_status(now)

        if self.node is None:
            if now < self.next_try:
                return self._maybe_status(now)
            if not self.dir_writable():
                self._failed(now, "De map voor de node (data/node in de app) is niet schrijfbaar.",
                             state="MAP_FOUT", delay=300)
                return self._maybe_status(now)
            if self.node_version is None:
                self.node_version = self.version_of(self.zecnerod)
                self.bridge_version = self.version_of(self.bridge_bin)
            self.start_node(want["address"], now)
            if self.node is not None:
                self._set("START", "De eigen node start op.")
            return self._maybe_status(now, force=True)

        if self.bridge is not None and self.bridge.poll() is not None:
            rc = self.bridge.returncode
            self.stop_bridge(f"de brug stopte onverwacht (code {rc})")
            self.next_template = now + 30

        if now >= self.next_check:
            self.next_check = now + CHECK_EVERY_S
            self._check(now)
        return self._maybe_status(now)

    def _check(self, now):
        try:
            info = self.gather(now)
        except RpcError as e:
            if now - (self.node_started or now) < RPC_GRACE_S:
                self._set("START", "De eigen node start op.")
            else:
                self._set("WACHT", f"De node antwoordt niet: {e}.")
                self._gate_failed("de node antwoordt niet")
            return
        self.info = info
        self.refresh_blocks(info)
        found = self.problems(now, info)
        if found:
            self._set(found[0][0], " ".join(text for _, text in found))
            self._gate_failed(found[0][1])
            return
        self.gate_fails = 0
        if self.bridge is not None:
            self._set("KLAAR", "")
            return
        if now < self.next_template:
            self._set("WACHT", self.template_note or "De brug wacht op een nieuwe proef.")
            return
        self._set("CONTROLE", "De brug stelt een proefblok samen en laat de node dat goedkeuren.")
        self._maybe_status(now, force=True)
        rc, line, secs = self.check_template()
        if self.stop_event.is_set():
            return
        if rc == 0:
            self.template_s, self.template_ts, self.template_note = round(secs, 1), int(now), ""
            self.start_bridge(now)
            self._set("KLAAR" if self.bridge is not None else "WACHT",
                      "" if self.bridge is not None else "De brug kon niet starten.")
        else:
            self.next_template = now + (30 if rc == 3 else TEMPLATE_RETRY_S)
            self.template_note = f"De proef van de brug lukte niet: {line}"
            self._set("WACHT", self.template_note)

    def _gate_failed(self, why):
        if self.bridge is None:
            return
        self.gate_fails += 1
        if self.gate_fails >= FAILS_BEFORE_STOP:
            self.stop_bridge(f"{why} De miner gaat via de pool verder.")
            self.next_template = self.clock() + 60

    # ------------------------------------------------------------- status
    def _maybe_status(self, now, force=False):
        if force or self.state != self.last_state or now - self.last_status >= STATUS_EVERY_S:
            self.write_status(now)
        return self.state

    def status(self, now):
        with self.lock:
            node_log, bridge_log = list(self.node_log), list(self.bridge_log)
            blocks = [dict(b) for b in self.blocks]
            shares, last_login, last_work, work_height = self.shares, self.last_login, self.last_work, self.work_height
        height = self.info.get("height")
        eos_days = None
        if height is not None:
            eos_days = round((EOS_HEIGHT - height) / BLOCKS_PER_DAY, 1)
        return {
            "v": 1,
            "ts": int(now),
            "state": self.state,
            "reason": self.reason,
            "node_running": self.node is not None,
            "bridge_running": self.bridge is not None,
            "bridge_since": int(self.bridge_started) if self.bridge_started else None,
            "height": height,
            "est_height": self.info.get("est_height"),
            "peers": self.info.get("peers"),
            "tip_age_s": self.info.get("tip_age_s"),
            "explorer": dict(self.explorer_info),
            "template_s": self.template_s,
            "template_ts": self.template_ts,
            "shares": shares,
            "last_login": last_login,
            "last_work": last_work,
            "work_height": work_height,
            "blocks": blocks,
            "eos_height": EOS_HEIGHT,
            "eos_days_left": eos_days,
            "eos_warn": eos_days is not None and eos_days <= EOS_WARN_DAYS,
            "node_version": self.node_version,
            "bridge_version": self.bridge_version,
            "fails": self.fails,
            "log": node_log,
            "bridge_log": bridge_log,
        }

    def write_status(self, now):
        try:
            write_json(self.status_path, self.status(now), sync=False)
            self.last_status = now
            self.last_state = self.state
        except OSError:
            pass

    # ------------------------------------------------------------ hoofdlus
    def run(self, stop_event):
        self.stop_event = stop_event
        self.note("Node-bewaker gestart.")
        while not stop_event.is_set():
            try:
                self.tick()
            except Exception as e:            # de bewaker mag nooit omvallen
                self.note(f"Fout in de bewaker: {type(e).__name__}: {str(e)[:160]}")
            stop_event.wait(TICK_S)
        self.stop_node("de container stopt")
        self._set("UIT", "De app is gestopt.")
        self.write_status(self.clock())


# ---------------------------------------------------------- proef op regtest

def regtest_proef(address, zecnerod=ZECNEROD, bridge=BRIDGE, timeout_s=240):
    """Voor de containertest: start zecnerod op regtest (een eigen proefketen,
    zonder verbinding met wie dan ook) met dit adres, en laat de brug één blok
    samenstellen dat de node moet goedkeuren. Er wordt niet gemined: een
    proefblok wordt alleen gecontroleerd, nooit doorgerekend.

    Met een adres met alleen een Orchard-ontvanger bewijst dit dat deze zelf
    gebouwde programma's samen een blok maken dat naar een afgeschermd adres
    uitbetaalt."""
    base = tempfile.mkdtemp(prefix="proef-", dir="/tmp")
    rpc_addr = "127.0.0.1:18732"
    node_cfg = os.path.join(base, "zecnerod.toml")
    bridge_cfg = os.path.join(base, "zecnero-bridge.toml")
    with open(node_cfg, "w") as f:
        f.write(node_config(address, os.path.join(base, "state"), base, network="Regtest", rpc_addr=rpc_addr,
                            p2p_addr="127.0.0.1:18733", network_cache=False, ephemeral=True))
    with open(bridge_cfg, "w") as f:
        f.write(bridge_config(rpc_addr, os.path.join(base, ".cookie"), network="Regtest",
                              listen_addr="127.0.0.1:18799"))
    env = dict(CHILD_ENV)
    r = subprocess.run([zecnerod, "-c", node_cfg, "check-config"], capture_output=True, timeout=60, env=env)
    print("check-config:", clean_line((r.stdout + b" " + r.stderr).strip()), f"(code {r.returncode})")
    if r.returncode != 0:
        return 1
    log_path = os.path.join(base, "zecnerod.log")
    with open(log_path, "wb") as log:
        node = subprocess.Popen([zecnerod, "-c", node_cfg, "start"], stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, cwd="/tmp", env=env)
    result = 1
    try:
        end = time.monotonic() + timeout_s
        while not os.path.exists(os.path.join(base, ".cookie")):
            if time.monotonic() > end or node.poll() is not None:
                print("FOUT: de node schreef geen RPC-cookie")
                return 1
            time.sleep(0.5)
        while time.monotonic() < end:
            t0 = time.monotonic()
            r = subprocess.run([bridge, "-c", bridge_cfg, "--check-template"], capture_output=True,
                               timeout=TEMPLATE_TIMEOUT_S, env=env)
            secs = time.monotonic() - t0
            line = clean_line(r.stdout.strip().split(b"\n")[-1])
            print(f"check-template: code {r.returncode}: {line} ({secs:.1f} s)")
            if r.returncode == 0:
                print(f"ok  proefblok goedgekeurd; samenstellen en controleren duurde {secs:.1f} s")
                result = 0
                break
            if r.returncode not in (1, 3, 4):
                break
            time.sleep(2)
    finally:
        node.send_signal(signal.SIGINT)
        try:
            node.wait(timeout=30)
        except subprocess.TimeoutExpired:
            node.kill()
            node.wait(timeout=10)
        if result != 0:
            try:
                with open(log_path, "rb") as f:
                    for raw in f.read().splitlines()[-40:]:
                        print("  node:", clean_line(raw))
            except OSError:
                pass
    return result


def config_proef(address, zecnerod=ZECNEROD):
    """Voor de containertest: laat zecnerod de echte hoofdnet-instellingen van
    de solo-stand nakijken (check-config). Start niets en maakt geen verbinding."""
    base = tempfile.mkdtemp(prefix="config-", dir="/tmp")
    path = os.path.join(base, "zecnerod.toml")
    with open(path, "w") as f:
        f.write(node_config(address, os.path.join(base, "zecnerod"), os.path.join(base, "rpc")))
    r = subprocess.run([zecnerod, "-c", path, "check-config"], capture_output=True, timeout=60,
                       stdin=subprocess.DEVNULL, env=dict(CHILD_ENV))
    line = clean_line((r.stdout + b" " + r.stderr).strip())
    print("check-config hoofdnet:", line, f"(code {r.returncode})")
    return 0 if r.returncode == 0 and "Mainnet" in line and "miner address set" in line else 1


def main(argv):
    if len(argv) > 2 and argv[1] == "--regtest-proef":
        return regtest_proef(argv[2])
    if len(argv) > 2 and argv[1] == "--config-proef":
        return config_proef(argv[2])
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    NodeDaemon().run(stop)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
