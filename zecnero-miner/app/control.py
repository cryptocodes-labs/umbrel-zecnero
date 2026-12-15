"""De opdracht van het dashboard aan de miner: één klein bestand.

Het dashboard (container 'web') schrijft control/desired.json. De miner-bewaker
(container 'miner') kan die map alleen lezen. Zo kan de miner zijn eigen
opdracht of de instellingen niet veranderen. De bewaker controleert elk veld
opnieuw voordat hij iets start.
"""

import time

import address as addr
import settings as cfg
from util import read_json, write_json

DESIRED_FILE = "desired.json"
VERSION = 1
WORKER_NAME = "umbrel"


def make(run, settings, reason=""):
    return {
        "v": VERSION,
        "run": bool(run),
        "address": settings.get("address", ""),
        "pool": settings.get("pool", ""),
        "tls": bool(settings.get("pool_tls", True)),
        "fingerprint": settings.get("pool_fingerprint", ""),
        "threads": settings.get("threads", cfg.THREADS_DEFAULT),
        "reason": str(reason)[:200],
        "ts": int(time.time()),
    }


def write(path, desired):
    write_json(path, desired)


def stopped(reason):
    return {"v": VERSION, "run": False, "address": "", "pool": "", "tls": True,
            "fingerprint": "", "threads": cfg.THREADS_DEFAULT, "reason": reason, "ts": 0}


def read(path):
    """Lees en controleer de opdracht. Bij elke twijfel: niet minen."""
    raw = read_json(path, max_bytes=16_000)
    if raw is None:
        return stopped("Nog geen opdracht van het dashboard.")
    if not isinstance(raw, dict) or raw.get("v") != VERSION:
        return stopped("Onleesbare opdracht van het dashboard.")
    if raw.get("run") is not True:
        reason = raw.get("reason")
        return stopped(reason[:200] if isinstance(reason, str) and reason else "Gestopt.")
    ok, address = addr.validate_address(raw.get("address"))
    if not ok:
        return stopped("Geen geldig uitbetaaladres.")
    ok, pool = addr.validate_pool(raw.get("pool"))
    if not ok:
        return stopped("Geen geldige pool.")
    if not isinstance(raw.get("tls"), bool):
        return stopped("Onleesbare opdracht van het dashboard.")
    ok, fp = addr.validate_fingerprint(raw.get("fingerprint"))
    if not ok:
        return stopped("Ongeldige vingerafdruk van de pool.")
    threads = raw.get("threads")
    if (not isinstance(threads, int) or isinstance(threads, bool)
            or not (cfg.THREADS_MIN <= threads <= cfg.THREADS_MAX)):
        return stopped("Ongeldig aantal threads.")
    return {"v": VERSION, "run": True, "address": address, "pool": pool, "tls": raw["tls"],
            "fingerprint": fp if raw["tls"] else "", "threads": threads, "reason": "",
            "ts": raw.get("ts") if isinstance(raw.get("ts"), int) else 0}


def same_job(a, b) -> bool:
    """Vragen twee opdrachten om dezelfde miner-instellingen?"""
    keys = ("address", "pool", "tls", "fingerprint", "threads")
    return all(a.get(k) == b.get(k) for k in keys)
