"""Node-bewaker met een nep-node, nep-brug en nep-RPC. Er draait niets echts."""

import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import helpers
import control
import noded
import settings as cfg
import sources

TIP = "ab" * 32
OTHER = "cd" * 32


class FakeProc:
    """Een proces met een echte pijp als uitvoer, zodat de lezer van de bewaker werkt."""

    def __init__(self, argv):
        self.argv = list(argv)
        r, w = os.pipe()
        self.stdout = os.fdopen(r, "rb")
        self._w = os.fdopen(w, "wb", buffering=0)
        self.returncode = None
        self.signals = []

    def emit(self, line):
        self._w.write(line.encode() + b"\n")

    def exit(self, rc):
        if self.returncode is None:
            self.returncode = rc
            self._w.close()

    def poll(self):
        return self.returncode

    def send_signal(self, sig):
        self.signals.append(sig)
        self.exit(0)

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.exit(-9)


class FakeRpc:
    def __init__(self, world):
        self.world = world

    def call(self, method, params=None):
        w = self.world
        if not w["rpc_up"]:
            raise noded.RpcError("geen verbinding (ConnectionRefusedError)")
        if method == "getblockchaininfo":
            return {"blocks": w["height"], "bestblockhash": TIP, "estimatedheight": w["est"]}
        if method == "getpeerinfo":
            return [{}] * w["peers"]
        if method == "getblockheader":
            return {"time": w["now"]() - w["tip_age"]}
        if method == "getblockhash":
            return w["chain"].get(params[0], OTHER)
        raise noded.RpcError("onbekend")


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.node_dir = os.path.join(t, "node")
        self.control_dir = os.path.join(t, "control")
        self.run_dir = os.path.join(t, "run")
        os.mkdir(self.node_dir)
        os.mkdir(self.control_dir)
        self.clock = helpers.Clock()
        self.procs = []
        self.runs = []
        self.world = {"rpc_up": True, "height": 5000, "est": 5000, "peers": 8, "tip_age": 60,
                      "now": self.clock, "chain": {5000: TIP}, "check_config": 0, "template": 0,
                      "explorer": {"height": 5000, "tip_hash": TIP}}
        self.addr = helpers.orchard_address()
        self.daemons = []

    def tearDown(self):
        for d in self.daemons:
            d.stop_node("test klaar")
        for p in self.procs:
            p.exit(0)
            p.stdout.close()
        self.tmp.cleanup()

    def popen(self, argv, **kw):
        self.assertEqual(kw["stdin"], subprocess.DEVNULL)
        self.assertEqual(set(kw["env"]), {"HOME", "PATH", "NO_COLOR"})
        p = FakeProc(argv)
        self.procs.append(p)
        return p

    def run_cmd(self, argv, **kw):
        self.runs.append(list(argv))
        if argv[-1] == "--version":
            return subprocess.CompletedProcess(argv, 0, b"programma 1.0.0\n", b"")
        if argv[-1] == "check-config":
            rc = self.world["check_config"]
            return subprocess.CompletedProcess(argv, rc, b"Config OK: Mainnet\n" if rc == 0 else b"", b"fout\n")
        if argv[-1] == "--check-template":
            rc = self.world["template"]
            return subprocess.CompletedProcess(argv, rc, b"template OK at height 5001\n" if rc == 0 else
                                               b"the node is still syncing\n", b"")
        raise AssertionError(argv)

    def explorer(self):
        ex = self.world["explorer"]
        if ex is None:
            raise sources.SourceError("explorer: geen verbinding")
        return dict(ex)

    def daemon(self):
        d = noded.NodeDaemon(node_dir=self.node_dir, control_dir=self.control_dir, run_dir=self.run_dir,
                             zecnerod="/x/zecnerod", bridge="/x/zecnero-bridge", clock=self.clock,
                             popen=self.popen, run=self.run_cmd, rpc_factory=lambda a, c: FakeRpc(self.world),
                             explorer=self.explorer, child_setup=None)
        self.daemons.append(d)
        return d

    def order(self, run=True, **over):
        s = dict(cfg.DEFAULTS, address=self.addr, mode="solo")
        s.update(over)
        control.write(os.path.join(self.control_dir, control.DESIRED_FILE), control.make(run, s, "Gestopt."))

    def status(self):
        with open(os.path.join(self.node_dir, noded.STATUS_FILE)) as f:
            return json.load(f)

    def node_procs(self):
        return [p for p in self.procs if p.argv[0] == "/x/zecnerod"]

    def bridge_procs(self):
        return [p for p in self.procs if p.argv[0] == "/x/zecnero-bridge"]

    def step(self, d, seconds=noded.CHECK_EVERY_S + 1):
        self.clock.add(seconds)
        return d.tick()

    def to_ready(self, d):
        self.order()
        self.assertEqual(d.tick(), "START")
        self.assertEqual(self.step(d), "KLAAR")


class Instellingen(unittest.TestCase):
    def test_node_config(self):
        text = noded.node_config('nu1"\n[rpc]', "/node/zecnerod", "/tmp/run/rpc")
        self.assertIn('miner_address = "nu1\\"\\n[rpc]"', text)      # kan geen eigen regel maken
        self.assertIn("internal_miner = false", text)
        self.assertIn('listen_addr = "127.0.0.1:8732"', text)
        self.assertIn("enable_cookie_auth = true", text)
        self.assertIn('network = "Mainnet"', text)
        self.assertIn('cache_dir = "/node/zecnerod"', text)
        self.assertIn("ephemeral = false", text)

    def test_brug_config(self):
        text = noded.bridge_config("127.0.0.1:8732", "/tmp/run/rpc/.cookie")
        self.assertIn('rpc_url = "http://127.0.0.1:8732"', text)
        self.assertIn(f'listen_addr = "0.0.0.0:{control.SOLO_BRIDGE_PORT}"', text)
        self.assertIn("max_connections = 4", text)
        self.assertIn(f"share_difficulty = {noded.SHARE_DIFFICULTY}", text)

    def test_rpc_alleen_lokaal(self):
        with self.assertRaises(ValueError):
            noded.Rpc("10.0.0.5:8732", "/tmp/x")

    def test_einde_ondersteuning(self):
        self.assertEqual(noded.EOS_HEIGHT, 120_960)


class Logregels(unittest.TestCase):
    def test_brugregels(self):
        p = noded.parse_bridge_line
        ts = "2026-12-15T10:00:00.000000Z  INFO zecnero_bridge"
        self.assertEqual(p(f"{ts}::stratum: share accepted miner=1.2.3.4:5 job_id=7"), ("share", {}))
        self.assertEqual(p(f"{ts}: new work height=5001 transactions=0 tip_changed=true"),
                         ("work", {"height": 5001}))
        self.assertEqual(p(f"{ts}: Node synced, serving work at height 5002"), ("work", {"height": 5002}))
        self.assertIsNone(p(f"{ts}: no new work from the node, asking again seconds=90"))
        self.assertEqual(p(f"{ts}::stratum: share meets the network target, submitting the block miner=x "
                           f"height=5003 algorithm=rx/zecnero2 block={TIP}"),
                         ("found", {"height": 5003, "hash": TIP}))
        self.assertEqual(p(f"{ts}::stratum: the node accepted the block height=5003 block={TIP}"),
                         ("accepted", {"height": 5003, "hash": TIP}))
        self.assertEqual(p(f"{ts}::stratum: the node rejected the block height=5003 block={TIP} outcome=rejected"),
                         ("rejected", {"height": 5003, "hash": TIP}))
        self.assertIsNone(p(f"{ts}: the node accepted the proposal: the assembled block is well formed"))
        self.assertIsNone(p(f"{ts}::stratum: the node did not take the block height=5003 block={TIP}"))
        self.assertEqual(p(f"{ts}::stratum: miner logged in miner=x"), ("login", {"height": None}))


class Bewaker(Basis):
    def test_pool_stand_doet_niets(self):
        d = self.daemon()
        self.order(mode="pool")
        self.assertEqual(d.tick(), "UIT")
        self.assertEqual(self.procs, [])
        self.assertEqual(self.runs, [])
        self.assertEqual(self.status()["state"], "UIT")
        self.assertFalse(self.status()["node_running"])

    def test_zonder_opdracht_doet_niets(self):
        d = self.daemon()
        self.assertEqual(d.tick(), "UIT")
        self.assertEqual(self.procs, [])

    def test_start_met_eigen_instellingen(self):
        d = self.daemon()
        self.order()
        self.assertEqual(d.tick(), "START")
        node = self.node_procs()[0]
        cfg_path = os.path.join(self.run_dir, "zecnerod.toml")
        self.assertEqual(node.argv, ["/x/zecnerod", "-c", cfg_path, "start"])
        self.assertIn(["/x/zecnerod", "-c", cfg_path, "check-config"], self.runs)
        with open(cfg_path) as f:
            text = f.read()
        self.assertIn(f'miner_address = "{self.addr}"', text)
        self.assertIn(f'cache_dir = "{os.path.join(self.node_dir, "zecnerod")}"', text)
        self.assertEqual(stat.S_IMODE(os.stat(cfg_path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.run_dir, "rpc")).st_mode), 0o700)
        self.assertEqual(self.bridge_procs(), [])                # brug pas na de controles

    def test_alles_goed_brug_aan(self):
        d = self.daemon()
        self.to_ready(d)
        self.assertEqual(len(self.bridge_procs()), 1)
        self.assertEqual(self.bridge_procs()[0].argv,
                         ["/x/zecnero-bridge", "-c", os.path.join(self.run_dir, "zecnero-bridge.toml")])
        self.assertTrue(any(r[-1] == "--check-template" for r in self.runs))
        st = self.status()
        self.assertEqual(st["state"], "KLAAR")
        self.assertTrue(st["bridge_running"])
        self.assertEqual(st["height"], 5000)
        self.assertEqual(st["peers"], 8)
        self.assertTrue(st["explorer"]["ok"])
        self.assertIsNotNone(st["template_s"])
        self.assertAlmostEqual(st["eos_days_left"], (120_960 - 5000) / 1152, places=1)
        self.assertFalse(st["eos_warn"])

    def test_rpc_nog_niet_op_is_opstarten(self):
        d = self.daemon()
        self.order()
        d.tick()
        self.world["rpc_up"] = False
        self.assertEqual(self.step(d), "START")
        self.clock.add(noded.RPC_GRACE_S)
        self.assertEqual(self.step(d), "WACHT")
        self.assertIn("antwoordt niet", d.reason)

    def test_inhalen_geen_brug(self):
        d = self.daemon()
        self.order()
        d.tick()
        self.world.update(height=1000, est=5000)
        self.assertEqual(self.step(d), "SYNC")
        self.assertIn("20.0%", d.reason)
        self.assertEqual(self.bridge_procs(), [])

    def test_te_weinig_verbindingen_stopt_de_brug_na_twee_keer(self):
        d = self.daemon()
        self.to_ready(d)
        self.world["peers"] = 1
        self.assertEqual(self.step(d), "WACHT")
        self.assertIsNone(self.bridge_procs()[0].poll())      # één keer mis is nog geen reden
        self.assertEqual(self.step(d), "WACHT")
        self.assertIsNotNone(self.bridge_procs()[0].poll())   # twee keer: brug uit, miner naar de pool
        self.assertFalse(self.status()["bridge_running"])
        self.assertIsNone(self.node_procs()[0].poll())        # de node blijft draaien

    def test_oud_laatste_blok(self):
        d = self.daemon()
        self.order()
        d.tick()
        self.world["tip_age"] = 30 * 60
        self.assertEqual(self.step(d), "WACHT")
        self.assertIn("30 minuten oud", d.reason)

    def test_andere_keten_dan_explorer(self):
        d = self.daemon()
        self.order()
        d.tick()
        self.world["explorer"] = {"height": 5000, "tip_hash": OTHER}
        self.assertEqual(self.step(d), "WACHT")
        self.assertIn("andere keten", d.reason)
        self.assertEqual(self.bridge_procs(), [])

    def test_node_achter_op_explorer(self):
        d = self.daemon()
        self.order()
        d.tick()
        self.world["explorer"] = {"height": 5010, "tip_hash": OTHER}
        self.assertEqual(self.step(d), "WACHT")
        self.assertIn("10 blokken achter", d.reason)

    def test_explorer_onbereikbaar_blokkeert_niet(self):
        d = self.daemon()
        self.world["explorer"] = None
        self.to_ready(d)
        self.assertIsNone(self.status()["explorer"]["ok"])

    def test_proefblok_mislukt_dan_later_opnieuw(self):
        d = self.daemon()
        self.order()
        d.tick()
        self.world["template"] = 3
        self.assertEqual(self.step(d), "WACHT")
        self.assertIn("proef van de brug lukte niet", d.reason)
        self.assertEqual(self.bridge_procs(), [])
        self.world["template"] = 0
        self.assertEqual(self.step(d), "KLAAR")              # bij code 3 na 30 s opnieuw

    def test_brug_valt_om_en_komt_terug(self):
        d = self.daemon()
        self.to_ready(d)
        self.bridge_procs()[0].exit(1)
        self.step(d)
        self.assertEqual(len(self.bridge_procs()), 1)
        self.assertFalse(d.bridge)
        self.step(d)
        self.assertEqual(len(self.bridge_procs()), 2)
        self.assertEqual(d.state, "KLAAR")

    def test_naar_pool_stopt_node_en_brug(self):
        d = self.daemon()
        self.to_ready(d)
        self.order(mode="pool")
        self.assertEqual(d.tick(), "UIT")
        self.assertIsNotNone(self.node_procs()[0].poll())
        self.assertIsNotNone(self.bridge_procs()[0].poll())
        self.assertTrue(self.node_procs()[0].signals)         # netjes met SIGINT

    def test_ander_adres_herstart_de_node(self):
        d = self.daemon()
        self.to_ready(d)
        other = helpers.orchard_address()
        # Zelfde Orchard-ontvanger maar ander adres kan niet; maak een ander geldig adres.
        import address
        raw = bytearray(address.ua_receivers(other)[3])
        raw[0] ^= 1
        other = address.ua_encode({3: bytes(raw)}, "nu")
        self.order(address=other)
        d.tick()
        self.assertEqual(len(self.node_procs()), 2)
        self.assertIsNotNone(self.node_procs()[0].poll())
        with open(os.path.join(self.run_dir, "zecnerod.toml")) as f:
            self.assertIn(other, f.read())

    def test_node_weigert_instellingen(self):
        d = self.daemon()
        self.order()
        self.world["check_config"] = 1
        self.assertEqual(d.tick(), "ADRES_FOUT")
        self.assertEqual(self.node_procs(), [])

    def test_map_niet_schrijfbaar(self):
        if os.geteuid() == 0:
            self.skipTest("als root is alles schrijfbaar")
        os.chmod(self.node_dir, 0o500)
        try:
            d = self.daemon()
            self.order()
            self.assertEqual(d.tick(), "MAP_FOUT")
            self.assertEqual(self.procs, [])
        finally:
            os.chmod(self.node_dir, 0o700)

    def test_node_valt_om_met_terugval(self):
        d = self.daemon()
        self.order()
        d.tick()
        self.node_procs()[0].exit(2)
        self.assertEqual(self.step(d, 1), "FOUT")
        self.assertEqual(len(self.node_procs()), 1)
        self.assertEqual(self.step(d, noded.BACKOFF_FIRST_S + 1), "START")
        self.assertEqual(len(self.node_procs()), 2)

    def test_verouderde_node(self):
        d = self.daemon()
        self.order()
        d.tick()
        node = self.node_procs()[0]
        node.emit("thread 'main' panicked: This zecnerod release is too old and refuses to run.")
        time.sleep(0.2)
        node.exit(101)
        self.assertEqual(self.step(d, 1), "VEROUDERD")
        self.assertIn("update", d.reason)
        self.assertEqual(self.step(d, 3600), "VEROUDERD")      # niet steeds opnieuw proberen
        self.assertEqual(len(self.node_procs()), 1)

    def test_waarschuwing_kort_voor_einde_ondersteuning(self):
        d = self.daemon()
        self.world.update(height=noded.EOS_HEIGHT - 10 * 1152, est=noded.EOS_HEIGHT - 10 * 1152)
        self.world["chain"] = {self.world["height"]: TIP}
        self.world["explorer"] = None
        self.to_ready(d)
        self.assertTrue(self.status()["eos_warn"])


class Stoppen(Basis):
    def test_lange_proef_breekt_af_als_de_container_stopt(self):
        d = noded.NodeDaemon(node_dir=self.node_dir, control_dir=self.control_dir, run_dir=self.run_dir,
                             zecnerod="/x/zecnerod", bridge="/bin/sleep", clock=self.clock, popen=self.popen,
                             rpc_factory=lambda a, c: FakeRpc(self.world), explorer=self.explorer, child_setup=None)
        threading.Timer(0.3, d.stop_event.set).start()
        t0 = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            d._run_stoppable([sys.executable, "-c", "import time; time.sleep(30)"], timeout=60)
        self.assertLess(time.monotonic() - t0, 5)
        rc, line, _ = d.check_template()        # stop staat al aan: afgebroken (of sleep weigert de opties)
        self.assertNotEqual(rc, 0)

    def test_netjes_stoppen_met_sigint(self):
        d = self.daemon()
        self.to_ready(d)
        stop = threading.Event()
        stop.set()
        d.run(stop)
        self.assertTrue(self.node_procs()[0].signals)
        self.assertEqual(self.status()["state"], "UIT")
        self.assertFalse(self.status()["node_running"])


class Blokken(Basis):
    def wait_for(self, pred, seconds=3):
        end = time.time() + seconds
        while time.time() < end:
            if pred():
                return True
            time.sleep(0.05)
        return False

    def test_gevonden_blok_bewaren_en_volgen(self):
        d = self.daemon()
        self.to_ready(d)
        bridge = self.bridge_procs()[0]
        bridge.emit(f"INFO share meets the network target, submitting the block miner=x height=5001 "
                    f"algorithm=rx/zecnero2 block={TIP}")
        bridge.emit(f"INFO the node accepted the block height=5001 block={TIP}")
        bridge.emit("INFO share accepted miner=x job_id=1")
        self.assertTrue(self.wait_for(lambda: d.shares == 1))
        path = os.path.join(self.node_dir, noded.BLOCKS_FILE)
        with open(path) as f:
            saved = json.load(f)["blocks"]
        self.assertEqual([(b["height"], b["hash"], b["status"]) for b in saved], [(5001, TIP, "ingediend")])

        # In de keten, 50 bevestigingen.
        self.world.update(height=5050, est=5050, chain={5001: TIP, 5050: TIP})
        self.world["explorer"] = None
        self.step(d)
        self.assertEqual(d.blocks[0]["status"], "in de keten")
        self.assertEqual(d.blocks[0]["conf"], 50)
        # Rijp na 100.
        self.world.update(height=5100, est=5100, chain={5001: TIP, 5100: TIP})
        self.step(d)
        self.assertEqual(d.blocks[0]["status"], "rijp")
        # Een nieuwe bewaker leest de blokken terug.
        d2 = self.daemon()
        self.assertEqual(d2.blocks[0]["status"], "rijp")

    def test_verweesd_blok(self):
        d = self.daemon()
        self.to_ready(d)
        bridge = self.bridge_procs()[0]
        bridge.emit(f"INFO share meets the network target, submitting the block height=5001 block={TIP}")
        self.assertTrue(self.wait_for(lambda: len(d.blocks) == 1))
        self.world.update(height=5020, est=5020, chain={5020: TIP})     # op 5001 staat een ander blok
        self.world["explorer"] = None
        self.step(d)
        self.assertEqual(d.blocks[0]["status"], "verweesd")

    def test_geweigerd_blok(self):
        d = self.daemon()
        self.to_ready(d)
        bridge = self.bridge_procs()[0]
        bridge.emit(f"INFO share meets the network target, submitting the block height=5001 block={TIP}")
        bridge.emit(f"ERROR the node rejected the block height=5001 block={TIP} outcome=rejected")
        self.assertTrue(self.wait_for(lambda: d.blocks and d.blocks[0]["status"] == "geweigerd"))
        self.assertEqual(len(d.blocks), 1)

    def test_kapot_blokkenbestand(self):
        with open(os.path.join(self.node_dir, noded.BLOCKS_FILE), "w") as f:
            json.dump({"v": 1, "blocks": [{"height": "x"}, {"height": 7, "hash": "kapot", "status": "rijp"},
                                          {"height": True}, "onzin"]}, f)
        d = self.daemon()
        self.assertEqual(d.blocks, [{"height": 7, "hash": None, "status": "rijp", "ts": 0, "conf": None}])


if __name__ == "__main__":
    unittest.main()
