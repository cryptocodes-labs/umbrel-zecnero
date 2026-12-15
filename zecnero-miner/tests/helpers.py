"""Gedeelde hulpjes voor de tests."""

import json
import os
import socket
import stat
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = os.path.dirname(ROOT)
APP = os.path.join(ROOT, "app")
FIXTURES = os.path.join(HERE, "fixtures")
APP_DIR = os.path.join(REPO, "cryptocode-zecnero-miner")
if APP not in sys.path:
    sys.path.insert(0, APP)

import address  # noqa: E402


def fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return json.load(f)


def fake_address(seed=3):
    """Een adres met een geldige controlesom dat van niemand is."""
    return address.bech32m_encode("nu", [(i * 7 + seed) % 32 for i in range(98)])


def orchard_address(hrp="nu"):
    """Een geldig unified address met alleen een Orchard-ontvanger, uit de
    officiële testvectoren van Zcash (zcash-test-vectors, orchard_key_components)."""
    raw = bytes.fromhex(fixture("regtest_orchard.json")["orchard_raw_addr"])
    return address.ua_encode({address.TYPECODE_ORCHARD: raw}, hrp)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_fake_miner(directory, mode="ok"):
    """Maak een startscriptje dat de nep-miner aanroept. Geeft (pad, argv-logboek)."""
    record = os.path.join(directory, f"argv-{mode}.jsonl")
    path = os.path.join(directory, f"fake-miner-{mode}")
    with open(path, "w") as f:
        f.write("#!/bin/sh\n"
                f'exec "{sys.executable}" "{os.path.join(HERE, "fake_xmrig.py")}" '
                f'--fake-mode={mode} "--fake-record={record}" "$@"\n')
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path, record


def recorded_argv(record):
    try:
        with open(record) as f:
            return [json.loads(line) for line in f if line.strip()]
    except OSError:
        return []


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def add(self, seconds):
        self.t += seconds


def wait_recorded(record, count, seconds=10):
    """De nep-miner schrijft zijn opdrachtregel zelf weg; wacht tot dat gebeurd is."""
    import time
    end = time.time() + seconds
    while time.time() < end:
        rows = recorded_argv(record)
        if len(rows) >= count:
            return rows
        time.sleep(0.05)
    return recorded_argv(record)
