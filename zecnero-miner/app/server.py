#!/usr/bin/env python3
"""Dashboard en winstbewaker: het enige proces in de container 'web'.

- Toont de status en bewaart de instellingen en de gewenste toestand
  (gestart of gestopt) in /state. Na installatie staat alles op gestopt.
- Schrijft de opdracht voor de miner naar /control. De miner-container kan die
  map alleen lezen.
- Leest de samenvatting van de miner uit /status (alleen-lezen).
- Rekent elk uur uit of minen nog uit kan en pauzeert als dat te lang niet zo is.
- Haalt elke 10 minuten de moeilijkheid op en houdt een korte geschiedenis bij
  voor de grafiekjes (eigen hashrate 24 uur, moeilijkheid 7 dagen).
- Meet elke 5 seconden de processortemperatuur en pauzeert als die te hoog is.

Deze container bevat geen sleutels en vraagt er nooit om. Er zit geen verkoop-
of handelsfunctie in.
"""

import json
import os
import signal
import socket
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # nodig met python3 -I

import address as addr
import control
import guard
import heat
import history
import profit
import settings as cfg
import sources
from util import is_num, read_json, write_json

APP_VERSION = "1.3.0"
PORT = 3838
STATE_DIR = "/state"
CONTROL_DIR = "/control"
STATUS_DIR = "/status"
NODE_DIR = "/node"
NODE_STATUS_STALE_S = 90
CHECK_EVERY_S = 3600
FIRST_CHECK_AFTER_S = 30
REFRESH_MIN_GAP_S = 60
NETWORK_EVERY_S = 600
DIFF_HISTORY_EVERY_S = 3600
NETWORK_RETRY_S = 180
FIRST_NETWORK_AFTER_S = 5
# Apparaten op hetzelfde adres (zoals een Mac), zoals de pool ze ziet.
DEVICES_EVERY_S = 300
DEVICES_RETRY_S = 180
FIRST_DEVICES_AFTER_S = 15
DEVICE_ACTIVE_S = 600           # een share in de laatste 10 minuten: het apparaat mint
DEVICES_STALE_S = 1800          # gegevens van de pool ouder dan een half uur: niet meer actueel
OBSERVE_EVERY_S = 5
HEAT_EVERY_S = 5
STATUS_STALE_S = 30
MAX_BODY = 16_000
HERE = os.path.dirname(os.path.abspath(__file__))
KNOWN_STATES = {"GESTOPT", "WACHT_OPSTART", "START", "DRAAIT", "WACHT_NA_FOUT"}
NODE_STATES = {"UIT", "MAP_FOUT", "ADRES_FOUT", "START", "SYNC", "CONTROLE", "KLAAR", "WACHT", "FOUT", "VEROUDERD"}
BLOCK_STATES = {"ingediend", "geweigerd", "in de keten", "verweesd", "rijp"}

STATIC = {
    "/": ("static/dashboard.html", "text/html; charset=utf-8"),
    "/static/app.js": ("static/app.js", "text/javascript; charset=utf-8"),
    "/static/app.css": ("static/app.css", "text/css; charset=utf-8"),
    "/static/icon.svg": ("static/icon.svg", "image/svg+xml"),
}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")


class Net:
    """De bronnen van buiten. In tests vervangen door een nep-versie."""

    def network(self, now):
        return sources.fetch_network(now)

    def difficulty_history(self, height, scale):
        return sources.fetch_difficulty_history(height, scale)

    def pool_stats(self):
        return sources.fetch_pool_stats()

    def pool_miner(self, address):
        return sources.fetch_pool_miner(address)

    def price(self):
        return sources.fetch_price()


def cpu_temp(base="/sys/class/hwmon"):
    """Processortemperatuur van de AMD-sensor k10temp, als die te lezen is."""
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return None
    for n in names:
        try:
            with open(os.path.join(base, n, "name")) as f:
                if f.read().strip() != "k10temp":
                    continue
            with open(os.path.join(base, n, "temp1_input")) as f:
                v = int(f.read().strip()) / 1000.0
            if -20 <= v <= 150:
                return round(v, 1)
        except (OSError, ValueError):
            continue
    return None


def cpu_layout(base="/sys/devices/system/cpu", n=None):
    """(logische processors, fysieke kernen) van de machine, voor het plaatje
    van de threads. Lukt het lezen niet, dan tellen we elke processor als kern."""
    n = max(1, min(int(n or os.cpu_count() or 1), 1024))
    cores = set()
    for c in range(n):
        try:
            with open(f"{base}/cpu{c}/topology/physical_package_id") as f:
                pkg = f.read(32).strip()
            with open(f"{base}/cpu{c}/topology/core_id") as f:
                core = f.read(32).strip()
        except (OSError, ValueError):
            return n, n
        if not pkg or not core:
            return n, n
        cores.add((pkg, core))
    return n, max(1, min(len(cores), n))


def default_gateways(route_path="/proc/net/route"):
    """De standaardgateway van deze container. Daar komt de Umbrel-login
    vandaan: umbreld draait op de host en geeft het dashboard via de brug door.
    Andere apps hebben elk een eigen adres op het Docker-netwerk. (Zelfde aanpak
    als in Krakpot, daar op 16-11-2026 op de Umbrel nagekeken.)"""
    ips = set()
    try:
        with open(route_path) as f:
            next(f, None)
            for line in f:
                p = line.split()
                if len(p) > 2 and p[1] == "00000000" and p[2] != "00000000":
                    ips.add(socket.inet_ntoa(struct.pack("<I", int(p[2], 16))))
    except (OSError, ValueError):
        pass
    return ips


def client_allowed(ip, gateways) -> bool:
    """Knoppen en instellingen alleen vanaf de app zelf of via de Umbrel-login."""
    if ip in ("127.0.0.1", "::1"):
        return True
    if ip and ip.startswith("::ffff:"):
        ip = ip[7:]
    return bool(ip) and ip in gateways


def sanitize_status(obj):
    """Het statusbestand van de miner-container, opnieuw gecontroleerd."""
    if not isinstance(obj, dict) or obj.get("v") != 1:
        return None
    state = obj.get("state") if obj.get("state") in KNOWN_STATES else "ONBEKEND"
    out = {
        "ts": obj.get("ts") if is_num(obj.get("ts")) else 0,
        "state": state,
        "reason": obj["reason"][:300] if isinstance(obj.get("reason"), str) else "",
        "grace_left_s": int(obj["grace_left_s"]) if is_num(obj.get("grace_left_s")) and obj["grace_left_s"] >= 0 else 0,
        "threads": obj.get("threads") if isinstance(obj.get("threads"), int) and not isinstance(obj.get("threads"), bool) else None,
        "mode": obj.get("mode") if obj.get("mode") in ("pool", "solo") else None,
        "pool": obj["pool"][:120] if isinstance(obj.get("pool"), str) else None,
        "tls": obj.get("tls") if isinstance(obj.get("tls"), bool) else None,
        "running": obj.get("running") is True,
        "fails": int(obj["fails"]) if is_num(obj.get("fails")) and 0 <= obj["fails"] < 10 ** 6 else 0,
        "miner": sources.sanitize_summary(obj.get("miner")),
        "miner_version": obj["miner_version"][:60] if isinstance(obj.get("miner_version"), str) else None,
        "miner_version_error": obj["miner_version_error"][:120] if isinstance(obj.get("miner_version_error"), str) else "",
        "log": [],
    }
    if isinstance(obj.get("log"), list):
        out["log"] = [x[:300] for x in obj["log"][-40:] if isinstance(x, str)]
    return out


def _int(x, lo=0, hi=10 ** 12):
    return int(x) if is_num(x) and lo <= x < hi else None


def _text(x, n):
    return x[:n] if isinstance(x, str) else ""


def sanitize_node_status(obj):
    """Het statusbestand van de node-container, opnieuw gecontroleerd. Wat daar
    staat komt deels van zecnerod en zecnero-bridge: niet te vertrouwen."""
    if not isinstance(obj, dict) or obj.get("v") != 1:
        return None
    ex = obj.get("explorer") if isinstance(obj.get("explorer"), dict) else {}
    blocks = []
    for b in (obj.get("blocks") if isinstance(obj.get("blocks"), list) else [])[-50:]:
        if not isinstance(b, dict) or _int(b.get("height"), 0, 10 ** 9) is None:
            continue
        h = b.get("hash")
        blocks.append({
            "height": int(b["height"]),
            "hash": h if isinstance(h, str) and len(h) == 64 and all(c in "0123456789abcdef" for c in h) else None,
            "status": b.get("status") if b.get("status") in BLOCK_STATES else "ingediend",
            "ts": _int(b.get("ts")) or 0,
            "conf": _int(b.get("conf"), 0, 10 ** 9),
        })
    out = {
        "ts": _int(obj.get("ts")) or 0,
        "state": obj.get("state") if obj.get("state") in NODE_STATES else "ONBEKEND",
        "reason": _text(obj.get("reason"), 400),
        "node_running": obj.get("node_running") is True,
        "bridge_running": obj.get("bridge_running") is True,
        "bridge_since": _int(obj.get("bridge_since")),
        "height": _int(obj.get("height"), 0, 10 ** 9),
        "est_height": _int(obj.get("est_height"), 0, 10 ** 9),
        "peers": _int(obj.get("peers"), 0, 10 ** 5),
        "tip_age_s": _int(obj.get("tip_age_s"), 0, 10 ** 9),
        "explorer": {"ok": ex.get("ok") if isinstance(ex.get("ok"), bool) else None,
                     "height": _int(ex.get("height"), 0, 10 ** 9), "ts": _int(ex.get("ts")) or 0,
                     "note": _text(ex.get("note"), 200)},
        "template_s": round(float(obj["template_s"]), 1) if is_num(obj.get("template_s")) and 0 <= obj["template_s"] < 10 ** 4 else None,
        "template_ts": _int(obj.get("template_ts")),
        "shares": _int(obj.get("shares"), 0, 10 ** 12) or 0,
        "last_login": _int(obj.get("last_login")),
        "last_work": _int(obj.get("last_work")),
        "work_height": _int(obj.get("work_height"), 0, 10 ** 9),
        "blocks": blocks,
        "eos_height": _int(obj.get("eos_height"), 0, 10 ** 9),
        "eos_days_left": round(float(obj["eos_days_left"]), 1) if is_num(obj.get("eos_days_left")) and abs(obj["eos_days_left"]) < 10 ** 6 else None,
        "eos_warn": obj.get("eos_warn") is True,
        "node_version": _text(obj.get("node_version"), 80) or None,
        "bridge_version": _text(obj.get("bridge_version"), 80) or None,
        "log": [x[:300] for x in (obj.get("log") if isinstance(obj.get("log"), list) else [])[-40:] if isinstance(x, str)],
        "bridge_log": [x[:300] for x in (obj.get("bridge_log") if isinstance(obj.get("bridge_log"), list) else [])[-40:] if isinstance(x, str)],
    }
    return out


class App:
    def __init__(self, state_dir=STATE_DIR, control_dir=CONTROL_DIR, status_dir=STATUS_DIR,
                 clock=time.time, net=None, notify=sources.send_ntfy, temp_fn=cpu_temp, node_dir=NODE_DIR):
        self.settings_path = os.path.join(state_dir, "settings.json")
        self.state_path = os.path.join(state_dir, "state.json")
        self.desired_path = os.path.join(control_dir, control.DESIRED_FILE)
        self.status_path = os.path.join(status_dir, "status.json")
        self.node_status_path = os.path.join(node_dir, "noded-status.json")
        self.history_path = os.path.join(state_dir, "history.json")
        self.clock = clock
        self.net = net or Net()
        self.notify = notify
        self.temp_fn = temp_fn
        self.lock = threading.RLock()
        self.check_lock = threading.Lock()

        self.settings = cfg.load(self.settings_path)
        st = read_json(self.state_path)
        st = st if isinstance(st, dict) else {}
        # Alleen een uitdrukkelijk bewaarde 'true' telt: ontbreekt het bestand of
        # is het kapot, dan staat de miner op gestopt.
        self.armed = st.get("armed") is True
        self.guard = guard.sanitize(st.get("guard"))
        self.last_hs = st["last_hs"] if is_num(st.get("last_hs")) and st["last_hs"] > 0 else None
        self.last_hs_ts = st["last_hs_ts"] if is_num(st.get("last_hs_ts")) else None
        # De zwaarste share ooit: de miner zelf begint na elke start weer bij nul.
        best = st.get("best_share")
        self.best_share = int(best) if is_num(best) and 1 <= best < 10 ** 15 else None
        self.best_share_ts = st["best_share_ts"] if self.best_share and is_num(st.get("best_share_ts")) else None
        self.heat = heat.new_state()
        self.check = None
        self.pool_account = None
        self.last_check_started = 0.0
        self.next_check = self.clock() + FIRST_CHECK_AFTER_S
        self.last_hs_saved = 0.0
        self.write_error = ""
        self.history = history.History.load(read_json(self.history_path, max_bytes=512_000), self.clock())
        self.network_live = None
        self.network_error = ""
        self.diff_history = []
        self.next_diff_history = 0.0
        self.next_network = self.clock() + FIRST_NETWORK_AFTER_S
        self.pool_devices = None
        self.devices_error = ""
        self.next_devices = self.clock() + FIRST_DEVICES_AFTER_S
        self.cpus, self.cores = cpu_layout()
        with self.lock:
            if self.armed and not self.settings["address"]:
                self.armed = False
            self.push_desired()

    # ---------------------------------------------------------- toestand
    def effective_run(self) -> bool:
        return bool(self.armed and not self.guard["paused"] and not self.heat["paused"]
                    and self.settings["address"])

    def desired_reason(self) -> str:
        if not self.settings["address"]:
            return "Nog geen uitbetaaladres ingevuld."
        if not self.armed:
            return "Gestopt. Klik op Start om te minen."
        if self.guard["paused"]:
            return self.guard["reason"] or "Gepauzeerd door de winstbewaker."
        return heat.reason(self.heat)

    def push_desired(self):
        try:
            control.write(self.desired_path,
                          control.make(self.effective_run(), self.settings, self.desired_reason()))
            self.write_error = ""
        except OSError as e:
            self.write_error = f"Kan de opdracht voor de miner niet wegschrijven ({type(e).__name__})."

    def save_state(self):
        try:
            write_json(self.state_path, {"armed": self.armed, "guard": self.guard,
                                         "last_hs": self.last_hs, "last_hs_ts": self.last_hs_ts,
                                         "best_share": self.best_share, "best_share_ts": self.best_share_ts})
        except OSError as e:
            self.write_error = f"Kan de toestand niet bewaren ({type(e).__name__})."

    # ------------------------------------------------------------ knoppen
    def start(self):
        with self.lock:
            if not self.settings["address"]:
                return False, "Vul eerst een geldig uitbetaaladres (nu1…) in bij Instellingen."
            self.armed = True
            self.guard = guard.manual_start(self.guard)
            self.save_state()
            self.push_desired()
            if self.heat["paused"]:            # Start zet de warmtebeveiliging niet opzij
                return True, heat.reason(self.heat)
            return True, "Gestart. Na het opstarten van de Umbrel wacht de miner eerst 3 minuten."

    def stop(self):
        with self.lock:
            self.armed = False
            self.save_state()
            self.push_desired()
            return True, "Gestopt."

    def update_settings(self, raw):
        with self.lock:
            if not isinstance(raw, dict):
                return False, {"_": "Ongeldige invoer."}
            new, errors = cfg.clean(raw, self.settings)
            if errors:
                return False, errors
            try:
                cfg.save(self.settings_path, new)
            except OSError as e:
                return False, {"_": f"Bewaren mislukt ({type(e).__name__})."}
            if (new["address"], new["pool"]) != (self.settings["address"], self.settings["pool"]):
                self.next_devices = self.clock()        # meteen de apparaten bij het nieuwe adres
            self.settings = new
            if not new["address"] and self.armed:
                self.armed = False
                self.save_state()
            self.push_desired()
            return True, {}

    # ---------------------------------------------------------- de miner
    def miner_status(self, now):
        st = sanitize_status(read_json(self.status_path))
        if st is None:
            return None, True
        return st, (now - st["ts"] > STATUS_STALE_S)

    def node_status(self, now):
        st = sanitize_node_status(read_json(self.node_status_path, max_bytes=256_000))
        if st is None:
            return None, True
        return st, (now - st["ts"] > NODE_STATUS_STALE_S)

    def solo_ready(self, now):
        """Mint de miner nu via de eigen node? (stand solo, node klaar, miner verbonden met de brug)"""
        if not cfg.is_solo(self.settings):
            return False
        node, stale = self.node_status(now)
        st, st_stale = self.miner_status(now)
        connected = bool(st and not st_stale and st["miner"] and (st["miner"].get("pool") or "")
                         .startswith(control.SOLO_BRIDGE_HOST))
        return bool(node and not stale and node["state"] == "KLAAR" and connected)

    def observe(self):
        """Onthoud de laatst gemeten hashrate, zodat de schatting ook werkt
        terwijl de miner gepauzeerd is. En onthoud de beste share."""
        now = self.clock()
        st, stale = self.miner_status(now)
        self.sample_hashrate(now, st, stale)
        if st is None or stale or st["state"] != "DRAAIT":
            return
        best = (st["miner"] or {}).get("best_diff")
        if best and best > (self.best_share or 0):
            with self.lock:
                self.best_share, self.best_share_ts = best, now
                self.save_state()
        hs = sources.best_hashrate(st["miner"])
        if hs is None:
            return
        with self.lock:
            self.last_hs, self.last_hs_ts = hs, now
            if now - self.last_hs_saved >= 600:
                self.last_hs_saved = now
                self.save_state()

    # ------------------------------------------------------ geschiedenis
    def sample_hashrate(self, now, st, stale):
        """Eén punt voor de grafiek van de eigen hashrate. Mint de miner niet,
        dan is het 0; weten we het niet (geen status), dan een gat."""
        if st is None or stale:
            value = None
        elif st["state"] == "DRAAIT":
            value = sources.best_hashrate(st["miner"])
        else:
            value = 0.0
        with self.lock:
            if self.history.add_hs(now, value):
                self.save_history()

    def save_history(self):
        try:
            write_json(self.history_path, self.history.to_json())
        except OSError:
            pass                                # alleen de grafiek mist dan iets

    def history_json(self):
        with self.lock:
            return {"now": self.clock(), "hs": list(self.history.hs), "net": list(self.diff_history)}

    def _remember_network(self, now, network):
        """Onder self.lock."""
        self.network_live = {**network, "ts": now}
        self.network_error = ""

    def diff_history_tick(self, now):
        """Elk uur de moeilijkheid van de laatste 7 dagen bij de explorer ophalen."""
        with self.lock:
            nw = self.network_live
        if not nw or not nw.get("difficulty") or not nw.get("hashes_per_block") or nw.get("height") is None:
            return False
        scale = nw["hashes_per_block"] / nw["difficulty"]
        try:
            rows = self.net.difficulty_history(nw["height"], scale)
        except sources.SourceError:
            with self.lock:
                self.next_diff_history = now + NETWORK_RETRY_S * 5
            return False
        with self.lock:
            self.diff_history = rows
            self.next_diff_history = now + DIFF_HISTORY_EVERY_S
        return True

    def network_tick(self):
        """Haal de moeilijkheid en de netwerk-hashrate op (alleen de explorer)."""
        now = self.clock()
        try:
            network = self.net.network(now)
        except sources.SourceError as e:
            with self.lock:
                self.network_error = f"Explorer niet bruikbaar: {e}."
                self.next_network = now + NETWORK_RETRY_S
            return False
        with self.lock:
            self._remember_network(now, network)
            self.next_network = now + NETWORK_EVERY_S
            due = now >= self.next_diff_history
        if due:
            self.diff_history_tick(now)
        return True

    # ---------------------------------------------------------- apparaten
    def devices_tick(self):
        """Vraag de pool welke apparaten op het eigen adres minen, zoals een Mac.
        Alleen bij de officiële pool en met een ingevuld adres."""
        now = self.clock()
        with self.lock:
            s = dict(self.settings)
            self.next_devices = now + DEVICES_EVERY_S
        if not (cfg.uses_official_pool(s) and s["address"]):
            with self.lock:
                self.pool_devices, self.devices_error = None, ""
            return False
        try:
            account = self.net.pool_miner(s["address"])
        except sources.SourceError as e:
            with self.lock:
                if e.status in (400, 404):
                    self.devices_error = "De pool kent dit adres nog niet: er is nog niets op gemined."
                else:
                    self.devices_error = f"De pool gaf geen antwoord over je apparaten ({e})."
                self.next_devices = now + DEVICES_RETRY_S
            return False
        rows = account.get("worker_list") if isinstance(account, dict) else None
        with self.lock:
            self.pool_devices = {"ts": now, "address": s["address"],
                                 "workers": rows if isinstance(rows, list) else []}
            self.devices_error = ""
        return True

    def devices_view(self, now, s, st, stale, shown):
        """Het vak 'Jouw apparaten'. Deze Umbrel komt uit de eigen meting, nooit
        uit de pool: in de solo-stand kent de pool hem niet (of met oude cijfers).
        'shown' is de toestand bovenaan het dashboard; het vak zegt hetzelfde.
        Onder self.lock."""
        running = bool(shown == "DRAAIT" and st and not stale and st["state"] == "DRAAIT")
        hs = sources.best_hashrate(st["miner"]) if running else None
        via = ""
        if running:
            pool = (st["miner"] or {}).get("pool") or ""
            via = "solo" if pool.startswith(control.SOLO_BRIDGE_HOST) else "pool"
        pd = self.pool_devices
        if pd and pd["address"] != s["address"]:
            pd = None                               # hoort bij een vorig adres
        fresh = bool(pd and now - pd["ts"] <= DEVICES_STALE_S)
        others = []
        for w in (pd["workers"] if pd else []):
            if w["name"] == control.WORKER_NAME:
                continue                            # deze Umbrel: staat er al, met de eigen meting
            last = w["last_share"]
            active = fresh and ((last is not None and pd["ts"] - last <= DEVICE_ACTIVE_S)
                                or (last is None and w["connected"]))
            others.append({**w, "active": bool(active)})
        others.sort(key=lambda w: (not w["active"], -(w["hashrate_1h"] or w["hashrate"] or 0), w["name"]))
        total = (hs or 0.0) + sum((w["hashrate_1h"] or w["hashrate"] or 0.0) for w in others if w["active"])
        return {
            "available": bool(cfg.uses_official_pool(s) and s["address"]),
            "this": {"name": control.WORKER_NAME, "running": running, "hashrate": hs, "via": via},
            "others": others,
            "total_hs": total if total > 0 else None,
            "ts": pd["ts"] if pd else None,
            "fresh": fresh,
            "error": self.devices_error,
        }

    # -------------------------------------------------- warmtebeveiliging
    def heat_tick(self):
        """Eén meting. Geeft 'pause', 'resume' of None."""
        temp = self.temp_fn()
        with self.lock:
            ran = self.effective_run()
            self.heat, event = heat.step(self.heat, temp, self.clock())
            # Mislukte het wegschrijven van de pauze, probeer het dan elke ronde opnieuw.
            if event or (self.heat["paused"] and self.write_error):
                self.push_desired()
            topic = self.settings["ntfy_topic"]
        if event == "pause" and ran and topic:
            self.notify(topic, "Zecnero Miner gepauzeerd",
                        f"De processor is te warm ({temp:.0f} graden). Het minen gaat vanzelf verder "
                        f"onder {heat.RESUME_C:.0f} graden.")
        return event

    def heat_loop(self, stop_event):
        """Eigen lus: een trage bron van buiten mag deze controle niet ophouden."""
        while not stop_event.is_set():
            try:
                self.heat_tick()
            except Exception:
                pass
            stop_event.wait(HEAT_EVERY_S)

    # ------------------------------------------------------ winstbewaker
    def run_check(self):
        """Eén controle van de winstbewaker. Het ophalen gebeurt zonder het
        slot vast te houden; het verwerken met."""
        if not self.check_lock.acquire(blocking=False):
            return False
        try:
            now = self.clock()
            self.last_check_started = now
            with self.lock:
                s = dict(self.settings)
            notes = []
            official = cfg.uses_official_pool(s)

            network = None
            try:
                network = self.net.network(now)
            except sources.SourceError as e:
                notes.append(f"Explorer niet bruikbaar: {e}.")
            if network is not None:
                with self.lock:
                    self._remember_network(now, network)

            pool_stats = None
            if official:
                try:
                    pool_stats = self.net.pool_stats()
                except sources.SourceError as e:
                    notes.append(f"Pool-statistieken niet bruikbaar: {e}.")
            if network is None and pool_stats and pool_stats.get("net_hs"):
                network = {"net_hs": pool_stats["net_hs"], "block_time_s": profit.TARGET_BLOCK_TIME_S,
                           "height": pool_stats.get("height"),
                           "source": "pool.zecnero.org (bloktijd onbekend: 75 s aangenomen)"}

            fee = pool_stats["fee_pct"] if pool_stats else s["pool_fee_pct"]
            fee_source = "pool" if pool_stats else "instelling"
            solo_now = self.solo_ready(now)
            if solo_now:
                fee, fee_source = 0.0, "eigen node: geen poolfee"

            ticker = None
            try:
                ticker = self.net.price()
            except sources.SourceError as e:
                notes.append(f"NoirTrade niet bruikbaar: {e}.")
            if ticker:
                price_usd, price_source = ticker["last"], "NoirTrade ZMR/USDT, laatste prijs"
            elif s["manual_price_usd"] > 0:
                price_usd, price_source = s["manual_price_usd"], "handmatig ingevuld"
            else:
                price_usd, price_source = None, "geen prijs beschikbaar"
                notes.append("Geen prijs: vul een handmatige prijs in om verder te kunnen rekenen.")

            account = None
            if official and s["address"]:
                try:
                    account = self.net.pool_miner(s["address"])
                except sources.SourceError as e:
                    if e.status in (400, 404):
                        notes.append("De pool geeft nog geen saldo voor dit adres. Dat is normaal zolang "
                                     "er nog niets is gemined; blijft het zo, controleer dan je adres.")
                    else:
                        notes.append(f"Pool-saldo niet bruikbaar: {e}.")

            st, stale = self.miner_status(now)
            live = sources.best_hashrate(st["miner"]) if st and not stale and st["state"] == "DRAAIT" else None

            with self.lock:
                if live is not None:
                    self.last_hs, self.last_hs_ts = live, now
                own = live if live is not None else self.last_hs
                own_source = "nu gemeten" if live is not None else ("laatst gemeten" if own else "nog niet gemeten")
                est = None
                if own and network:
                    try:
                        est = profit.estimate(own, network["net_hs"], network["block_time_s"], fee,
                                              price_usd, s["watts"], s["kwh_eur"], s["eur_usd"])
                    except ValueError as e:
                        notes.append(f"Schatting niet mogelijk: {e}.")
                elif not own:
                    notes.append("Nog geen eigen hashrate gemeten: de schatting volgt zodra de miner een paar minuten draait.")

                solo = None
                if own and network and cfg.is_solo(s):
                    try:
                        solo = profit.solo_odds(own, network["net_hs"], network["block_time_s"],
                                                network.get("hashes_per_block"))
                    except ValueError:
                        solo = None

                vol_warn, prod_usd = None, None
                if ticker and network and price_usd:
                    vol_warn = profit.volume_warning(ticker["volume_usdt"], network["block_time_s"], price_usd)
                    prod_usd = profit.network_production_usd_per_day(network["block_time_s"], price_usd)

                net_usd = est["net_usd_day"] if est else None
                self.guard, event = guard.step(self.guard, net_usd, now, s["guard_hours"], s["auto_resume"])
                if event:
                    self.push_desired()
                self.check = {
                    "ts": now, "schatting": True, "estimate": est,
                    "own_hs_source": own_source, "network": network,
                    "fee_pct": fee, "fee_source": fee_source,
                    "price_usd": price_usd, "price_source": price_source,
                    "bid_usd": ticker["bid"] if ticker else None,
                    "ask_usd": ticker["ask"] if ticker else None,
                    "volume_usd_24h": ticker["volume_usdt"] if ticker else None,
                    "network_production_usd_day": prod_usd,
                    "volume_warning": vol_warn,
                    "pool": pool_stats, "notes": notes,
                    "solo": solo, "solo_active": solo_now,
                }
                # De lijst met apparaten komt uit de eigen stap (elke 5 minuten), niet van hier.
                self.pool_account = ({k: v for k, v in account.items() if k != "worker_list"}
                                     if account else None)
                self.next_check = now + CHECK_EVERY_S
                self.save_state()
                topic = s["ntfy_topic"]
            if event and topic:
                if event == "pause":
                    self.notify(topic, "Zecnero Miner gepauzeerd",
                                f"De winstbewaker heeft het minen gepauzeerd: de schatting staat al "
                                f"{s['guard_hours']} uur onder nul.")
                else:
                    self.notify(topic, "Zecnero Miner hervat",
                                "De schatting is weer positief; het minen is hervat.")
            return True
        finally:
            self.check_lock.release()

    def refresh(self):
        now = self.clock()
        if now - self.last_check_started < REFRESH_MIN_GAP_S:
            return False, "Net nog ververst. Probeer het over een minuut opnieuw."
        threading.Thread(target=self._safe_check, daemon=True).start()
        return True, "Bezig met verversen…"

    def _safe_check(self):
        try:
            self.run_check()
        except Exception as e:                # de lus mag nooit omvallen
            with self.lock:
                self.write_error = f"Fout in de winstbewaker ({type(e).__name__})."

    def loop(self, stop_event):
        while not stop_event.is_set():
            try:
                self.observe()
                if self.clock() >= self.next_network:
                    self.network_tick()
                if self.clock() >= self.next_devices:
                    self.devices_tick()
                if self.clock() >= self.next_check:
                    self.next_check = self.clock() + CHECK_EVERY_S
                    self._safe_check()
            except Exception:
                pass
            stop_event.wait(OBSERVE_EVERY_S)

    # ------------------------------------------------------------- status
    def status(self):
        now = self.clock()
        st, stale = self.miner_status(now)
        node, node_stale = self.node_status(now)
        temp = self.temp_fn()
        with self.lock:
            s = self.settings
            notes = []
            if temp is None:
                notes.append("De processortemperatuur is niet te lezen: de warmtebeveiliging werkt nu niet.")
            if self.write_error:
                notes.append(self.write_error)
            if st is None:
                notes.append("De miner-container heeft nog geen status gegeven.")
            elif stale:
                notes.append("De miner-container reageert niet (status ouder dan 30 seconden).")
            solo = cfg.is_solo(s)
            if solo and (node is None or node_stale):
                notes.append("De node-container geeft geen recente status. Net omgeschakeld? Wacht een minuut. "
                             "Blijft het zo, dan is de map data/node van de app waarschijnlijk niet schrijfbaar.")
            elif solo and node["eos_warn"]:
                notes.append(f"Deze versie van de eigen node stopt over ongeveer {node['eos_days_left']:.0f} dagen "
                             f"(einde ondersteuning, blok {node['eos_height']}). Daarvoor is een update van de app nodig; "
                             f"anders mint de miner vanaf dan via de pool.")
            own = self.last_hs
            nw = self.network_live
            solo_live = None
            if solo and own and nw:
                try:
                    solo_live = profit.solo_odds(own, nw["net_hs"], nw["block_time_s"], nw.get("hashes_per_block"))
                except ValueError:
                    solo_live = None
            if not s["pool_tls"]:
                notes.append("TLS staat uit: de verbinding met de pool is voor anderen leesbaar.")
            elif not s["pool_fingerprint"]:
                notes.append("Geen vingerafdruk van het poolcertificaat ingesteld: de miner kan niet controleren of hij met de echte pool praat.")
            if self.guard["paused"]:
                shown = "GEPAUZEERD"
            elif not self.armed or not s["address"]:
                shown = "GESTOPT"
            elif self.heat["paused"]:
                shown = "GEPAUZEERD"
            elif st is None or stale:
                shown = "ONBEKEND"
            else:
                shown = st["state"]
            return {
                "now": now,
                "app_version": APP_VERSION,
                "state": shown,
                "reason": (self.desired_reason() or (st["reason"] if st else "")),
                "armed": self.armed,
                "effective_run": self.effective_run(),
                "miner": st,
                "miner_stale": stale,
                "node": node,
                "node_stale": node_stale,
                "solo_bridge": control.SOLO_BRIDGE_HOST,
                "settings": {
                    "mode": s["mode"],
                    "address": s["address"], "pool": s["pool"], "pool_tls": s["pool_tls"],
                    "pool_fingerprint": s["pool_fingerprint"], "threads": s["threads"],
                    "watts": s["watts"], "kwh_eur": s["kwh_eur"], "eur_usd": s["eur_usd"],
                    "guard_hours": s["guard_hours"], "auto_resume": s["auto_resume"],
                    "manual_price_usd": s["manual_price_usd"], "pool_fee_pct": s["pool_fee_pct"],
                    # Het ntfy-onderwerp is een soort wachtwoord: nooit terugsturen.
                    "ntfy_set": bool(s["ntfy_topic"]),
                },
                "official_pool": cfg.uses_official_pool(s),
                "guard": {**self.guard, "hours_negative": guard.hours_negative(self.guard, now),
                          "next_check": self.next_check},
                "check": self.check,
                "network": nw,
                "network_error": self.network_error,
                "solo_live": solo_live,
                "pool_account": self.pool_account,
                "devices": self.devices_view(now, s, st, stale, shown),
                "last_hs": self.last_hs, "last_hs_ts": self.last_hs_ts,
                "best_share": self.best_share, "best_share_ts": self.best_share_ts,
                "cpu_temp_c": temp,
                "cpus": self.cpus, "cores": self.cores,
                "heat": {"paused": self.heat["paused"], "limit_c": heat.LIMIT_C, "resume_c": heat.RESUME_C},
                "notes": notes,
            }


def make_handler(app, gateways_fn=default_gateways, testmode=False):
    class Handler(BaseHTTPRequestHandler):
        timeout = 15
        server_version = "zmr"
        sys_version = ""

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False)
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            self.end_headers()
            self.wfile.write(data)

        def _via_login(self) -> bool:
            if testmode:
                return True
            return client_allowed(self.client_address[0], gateways_fn())

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/healthz":
                return self._send(200, {"ok": True})
            if path == "/api/status":
                return self._send(200, app.status())
            if path == "/api/history":
                return self._send(200, app.history_json())
            if path in STATIC:
                rel, ctype = STATIC[path]
                try:
                    with open(os.path.join(HERE, rel), "rb") as f:
                        return self._send(200, f.read(), ctype)
                except OSError:
                    return self._send(500, {"ok": False, "msg": "Bestand ontbreekt."})
            return self._send(404, {"ok": False, "msg": "Niet gevonden."})

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            if not self._via_login():
                return self._send(403, {"ok": False, "msg": "Dit werkt alleen via je Umbrel-login."})
            # Een eigen kopregel: een andere website kan die niet meesturen.
            if self.headers.get("X-ZMR-Dashboard") != "1":
                return self._send(403, {"ok": False, "msg": "Verzoek geweigerd."})
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._send(415, {"ok": False, "msg": "Alleen JSON."})
            try:
                n = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                n = -1
            if n < 0 or n > MAX_BODY:
                return self._send(413, {"ok": False, "msg": "Verzoek te groot."})
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
            except (ValueError, UnicodeDecodeError):
                return self._send(400, {"ok": False, "msg": "Onleesbaar verzoek."})

            if path == "/api/start":
                ok, msg = app.start()
                return self._send(200 if ok else 400, {"ok": ok, "msg": msg})
            if path == "/api/stop":
                ok, msg = app.stop()
                return self._send(200, {"ok": ok, "msg": msg})
            if path == "/api/refresh":
                ok, msg = app.refresh()
                return self._send(200 if ok else 429, {"ok": ok, "msg": msg})
            if path == "/api/settings":
                ok, errors = app.update_settings(body)
                if ok:
                    return self._send(200, {"ok": True, "msg": "Instellingen bewaard."})
                return self._send(400, {"ok": False, "msg": "Niet bewaard: controleer de velden.",
                                        "errors": errors})
            return self._send(404, {"ok": False, "msg": "Niet gevonden."})

    return Handler


def main():
    app = App()
    stop = threading.Event()
    threading.Thread(target=app.loop, args=(stop,), daemon=True).start()
    threading.Thread(target=app.heat_loop, args=(stop,), daemon=True).start()
    httpd = ThreadingHTTPServer(("", PORT), make_handler(app))
    httpd.daemon_threads = True

    def shutdown(*_):
        stop.set()
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    httpd.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
