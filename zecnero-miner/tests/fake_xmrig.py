#!/usr/bin/env python3
"""Nep-miner voor de tests. Rekent niets en maakt geen verbinding naar buiten.

Doet na wat de bewaker van de echte miner gebruikt: --version, --dry-run, en
een statuspagina op 127.0.0.1 met een toegangscode. Schrijft zijn opdrachtregel
weg, zodat een test kan nakijken waarmee hij gestart is.

--fake-mode=ok      draait tot hij gestopt wordt
--fake-mode=crash   stopt meteen met code 3
--fake-mode=noapi   draait, maar zonder statuspagina
"""

import http.server
import json
import os
import signal
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]


def opt(name, default=None):
    for a in args:
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default


mode = opt("--fake-mode", "ok")
record = opt("--fake-record")
real_args = [a for a in args if not a.startswith("--fake-")]
if record:
    with open(record, "a") as f:
        f.write(json.dumps(real_args) + "\n")

if "--version" in real_args:
    print("XMRig 6.26.0-zmr\n built on test with fake")
    sys.exit(0)
if "--dry-run" in real_args:
    # Zoals de echte XMRig (Pools.cpp): elke pool met een volgnummer vanaf 1.
    n = 0
    for i, a in enumerate(real_args):
        if a == "-o" and i + 1 < len(real_args):
            n += 1
            print(f" * POOL #{n}      {real_args[i + 1]} algo rx/zecnero2")
    print("[config] OK")
    sys.exit(0)
if mode == "crash":
    print("\x1b[31mfake: ik val om\x1b[0m", flush=True)
    sys.exit(3)

token = opt("--http-access-token", "")
port = int(opt("--http-port", "0"))
with open(os.path.join(HERE, "fixtures", "xmrig_summary.json")) as f:
    SUMMARY = f.read().encode()


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.headers.get("Authorization") != f"Bearer {token}":
            self.send_response(401)
            self.end_headers()
            return
        if self.path != "/2/summary":
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(SUMMARY)))
        self.end_headers()
        self.wfile.write(SUMMARY)


signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
print("\x1b[32m * \x1b[0mABOUT        XMRig/6.26.0-zmr fake", flush=True)
if mode != "noapi" and port:
    srv = http.server.HTTPServer((opt("--http-host", "127.0.0.1"), port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
print("net      use pool fake", flush=True)
while True:
    time.sleep(0.2)
