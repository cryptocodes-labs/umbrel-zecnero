#!/usr/bin/env python3
"""Meet de hashrate per aantal threads, zonder pool en zonder internet.

Gebruik op de Umbrel (de miner moet in het dashboard op Stop staan):

    sudo docker exec -it cryptocode-zecnero-miner_miner_1 python3 -I /app/meet.py

Standaard 1 tot en met 12 threads; een eigen keuze kan met bijvoorbeeld
`--threads 2,4,6`. Per aantal threads duurt het ongeveer 3 minuten: eerst bouwt
de miner het rekengeheugen op, daarna meten we 60 seconden. De meting draait op
dezelfde laagste prioriteit en dezelfde kernen als het echte minen, dus je ziet
wat er overblijft naast de rest van je Umbrel.

Dit is de ingebouwde meetstand van XMRig (--bench): er wordt niets ingestuurd
en er gaat geen verbinding naar buiten.
"""

import os
import secrets
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # nodig met python3 -I

import minerd
import settings as cfg
from util import read_json

BENCH_PORT = 18651
WARMUP_TIMEOUT_S = 420
STATUS_PATH = "/status/status.json"


def bench_argv(miner_bin, threads, token, port=BENCH_PORT):
    return [
        miner_bin, "--no-color", "--donate-level=0",
        "--bench=10M", "-a", minerd.ALGO,
        f"--threads={threads}", f"--randomx-init={threads}",
        "--cpu-priority=0", "--randomx-wrmsr=-1", "--randomx-no-rdmsr",
        f"--http-host={minerd.API_HOST}", f"--http-port={port}", f"--http-access-token={token}",
        "--print-time=30",
    ]


def parse_threads(arg):
    out = []
    for part in arg.split(","):
        part = part.strip()
        if not part.isdigit():
            raise ValueError(f"'{part}' is geen aantal threads")
        n = int(part)
        if not (cfg.THREADS_MIN <= n <= cfg.THREADS_MAX):
            raise ValueError(f"{n} threads valt buiten {cfg.THREADS_MIN}–{cfg.THREADS_MAX}")
        if n not in out:
            out.append(n)
    if not out:
        raise ValueError("geen aantallen opgegeven")
    return out


def measure(miner_bin, threads, fetch=minerd.fetch_summary, popen=subprocess.Popen,
            child_setup_factory=minerd.default_child_setup, port=BENCH_PORT,
            timeout_s=WARMUP_TIMEOUT_S, poll_s=5, sleep=time.sleep, clock=time.time):
    """Geeft de hashrate over 60 seconden (H/s), of None als het niet lukte."""
    token = secrets.token_hex(16)
    setup = child_setup_factory(threads) if child_setup_factory else None
    proc = popen(bench_argv(miner_bin, threads, token, port), stdin=subprocess.DEVNULL,
                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd="/tmp",
                 env={"HOME": "/tmp", "PATH": "/usr/bin:/bin"}, preexec_fn=setup, close_fds=True)
    result = None
    try:
        deadline = clock() + timeout_s
        while clock() < deadline:
            if proc.poll() is not None:
                break
            sleep(poll_s)
            try:
                summary = fetch(port, token)
            except Exception:
                continue
            hr = summary["hashrate"]
            if hr[1] is not None and hr[1] > 0:      # gemiddelde over 60 seconden
                result = hr[1]
                break
    finally:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        except Exception:
            pass
    return result


def miner_is_running(status_path=STATUS_PATH):
    st = read_json(status_path)
    return isinstance(st, dict) and st.get("running") is True


def main(argv):
    try:
        threads = parse_threads(argv[argv.index("--threads") + 1]) if "--threads" in argv \
            else list(range(cfg.THREADS_MIN, cfg.THREADS_MAX + 1))
    except (ValueError, IndexError) as e:
        print(f"Fout: {e}")
        return 2
    if miner_is_running():
        print("De miner draait nog. Zet hem eerst in het dashboard op Stop: twee keer het "
              "rekengeheugen past niet binnen de geheugengrens, en de meting zou niet kloppen.")
        return 1
    print("Hashrate per aantal threads (rx/zecnero2, gemiddelde over 60 s, laagste prioriteit)")
    print("threads   H/s      H/s per thread")
    best = None
    for n in threads:
        hs = measure(minerd.MINER_BIN, n)
        if hs is None:
            print(f"{n:>4}      mislukt (geen meting binnen de tijd)")
            continue
        print(f"{n:>4}   {hs:>8.0f}   {hs / n:>8.0f}", flush=True)
        if best is None or hs > best[1]:
            best = (n, hs)
    if best:
        print(f"Hoogste: {best[0]} threads met {best[1]:.0f} H/s. Reken zelf uit of de extra watt het waard is.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
