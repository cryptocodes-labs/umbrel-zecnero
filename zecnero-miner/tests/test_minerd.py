"""Miner-bewaker met een nep-miner: starten, stoppen, wachttijd, bewaren."""

import json
import os
import tempfile
import time
import unittest

import helpers
import address
import control
import minerd
import settings as cfg


class Basis(unittest.TestCase):
    mode = "ok"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.control_dir = os.path.join(self.tmp.name, "control")
        self.status_dir = os.path.join(self.tmp.name, "status")
        os.mkdir(self.control_dir)
        os.mkdir(self.status_dir)
        self.bin, self.record = helpers.make_fake_miner(self.tmp.name, self.mode)
        self.clock = helpers.Clock()
        self.uptime = [100000.0]
        self.port = helpers.free_port()
        self.daemons = []
        self.addr = helpers.fake_address()

    def tearDown(self):
        for d in self.daemons:
            d._stop("test klaar")
        self.tmp.cleanup()

    def daemon(self, **kw):
        d = minerd.MinerDaemon(control_dir=self.control_dir, status_dir=self.status_dir,
                               miner_bin=self.bin, uptime_fn=lambda: self.uptime[0], clock=self.clock,
                               child_setup_factory=None, api_port=self.port, **kw)
        self.daemons.append(d)
        return d

    def order(self, run=True, **over):
        s = dict(cfg.DEFAULTS, address=self.addr)
        s.update(over)
        control.write(os.path.join(self.control_dir, control.DESIRED_FILE), control.make(run, s, "Gestopt."))

    def status(self):
        with open(os.path.join(self.status_dir, "status.json")) as f:
            return json.load(f)

    def tick_until(self, d, state, seconds=10):
        end = time.time() + seconds
        while time.time() < end:
            self.clock.add(6)
            if d.tick() == state:
                return True
            time.sleep(0.1)
        return False


class NietZomaarStarten(Basis):
    def test_na_installatie_gestopt(self):
        d = self.daemon()
        self.assertEqual(d.tick(), "GESTOPT")
        self.assertIsNone(d.proc)
        st = self.status()
        self.assertEqual(st["state"], "GESTOPT")
        self.assertFalse(st["running"])
        self.assertFalse(st["desired_run"])
        self.assertEqual(helpers.recorded_argv(self.record), [])

    def test_niet_zonder_adres(self):
        self.order(run=True, address="")
        d = self.daemon()
        for _ in range(3):
            self.clock.add(10)
            self.assertEqual(d.tick(), "GESTOPT")
        self.assertIsNone(d.proc)
        self.assertEqual(helpers.recorded_argv(self.record), [])

    def test_niet_met_een_ongeldige_opdracht(self):
        path = os.path.join(self.control_dir, control.DESIRED_FILE)
        good = control.make(True, dict(cfg.DEFAULTS, address=self.addr))
        bad_orders = [
            "geen json", "[]", json.dumps({**good, "v": 2}),
            json.dumps({**good, "address": self.addr[:-1] + ("q" if self.addr[-1] != "q" else "p")}),
            json.dumps({**good, "address": "N1JtAbcdefghijkLmnopqrstuvwxyz12xVcg"}),
            json.dumps({**good, "pool": "-o evil:1"}), json.dumps({**good, "pool": "host:1 --donate-level=5"}),
            json.dumps({**good, "threads": 13}), json.dumps({**good, "threads": 0}),
            json.dumps({**good, "threads": "4"}), json.dumps({**good, "threads": True}),
            json.dumps({**good, "tls": "ja"}), json.dumps({**good, "fingerprint": "--tls-gen=x"}),
            json.dumps({**good, "run": "true"}), json.dumps({**good, "run": 1}),
            "x" * 20000,
        ]
        d = self.daemon()
        for text in bad_orders:
            with open(path, "w") as f:
                f.write(text)
            self.clock.add(10)
            with self.subTest(order=text[:60]):
                self.assertEqual(d.tick(), "GESTOPT")
                self.assertIsNone(d.proc)
        self.assertEqual(helpers.recorded_argv(self.record), [])

    def test_stop_zonder_start_is_gewoon_gestopt(self):
        self.order(run=False)
        d = self.daemon()
        self.assertEqual(d.tick(), "GESTOPT")
        self.assertEqual(self.status()["reason"], "Gestopt.")


class Wachttijd(Basis):
    def test_eerste_minuten_na_opstarten_gebeurt_er_niets(self):
        self.order()
        d = self.daemon()
        for up in (0.0, 60.0, 120.0, 179.0):
            self.uptime[0] = up
            self.clock.add(10)
            with self.subTest(uptime=up):
                self.assertEqual(d.tick(), "WACHT_OPSTART")
                self.assertIsNone(d.proc)
        st = self.status()
        self.assertEqual(st["state"], "WACHT_OPSTART")
        self.assertEqual(st["grace_left_s"], 1)
        self.assertIn("opgestart", st["reason"])
        self.assertEqual(helpers.recorded_argv(self.record), [])

        self.uptime[0] = 180.0
        self.clock.add(10)
        d.tick()
        self.assertIsNotNone(d.proc)
        self.assertEqual(len(helpers.wait_recorded(self.record, 1)), 1)

    def test_wachttijd_is_drie_minuten(self):
        self.assertEqual(minerd.BOOT_GRACE_S, 180)
        self.assertEqual(self.daemon().boot_grace_s, 180)

    def test_herstart_van_de_umbrel_stopt_de_miner_weer_even(self):
        self.order()
        d = self.daemon()
        d.tick()
        self.assertIsNotNone(d.proc)
        pid = d.proc.pid
        self.uptime[0] = 20.0            # de machine is net opnieuw opgestart
        self.clock.add(10)
        self.assertEqual(d.tick(), "WACHT_OPSTART")
        self.assertIsNone(d.proc)
        with self.assertRaises(OSError):
            os.kill(pid, 0)

    def test_onleesbare_uptime_telt_vanaf_de_eigen_start(self):
        self.order()
        d = self.daemon()
        d.uptime_fn = lambda: None
        self.clock.add(100)
        self.assertEqual(d.tick(), "WACHT_OPSTART")
        self.clock.add(80)
        d.tick()
        self.assertIsNotNone(d.proc)


class StartenEnStoppen(Basis):
    def test_start_met_de_veilige_opdrachtregel(self):
        self.order(threads=3)
        d = self.daemon()
        d.tick()
        self.assertIsNotNone(d.proc)
        self.assertTrue(self.tick_until(d, "DRAAIT"), "miner kwam niet op DRAAIT")
        argv = helpers.recorded_argv(self.record)[-1]
        self.assertIn("--donate-level=0", argv)
        self.assertIn("--cpu-priority=0", argv)
        self.assertIn("--randomx-wrmsr=-1", argv)
        self.assertIn("--randomx-no-rdmsr", argv)
        self.assertIn("--threads=3", argv)
        self.assertIn("--randomx-init=3", argv)
        self.assertIn("--http-host=127.0.0.1", argv)
        self.assertIn("--tls", argv)
        self.assertIn(f"--tls-fingerprint={address.OFFICIAL_FINGERPRINT}", argv)
        self.assertEqual(argv[argv.index("-o") + 1], "stratum.zecnero.org:3334")
        self.assertEqual(argv[argv.index("-u") + 1], self.addr + ".umbrel")
        self.assertEqual(argv[argv.index("-a") + 1], "rx/zecnero2")
        joined = " ".join(argv)
        for forbidden in ("0.0.0.0", "--http-no-restricted", "--randomx-1gb-pages", "--huge-pages-jit",
                          "--opencl", "--cuda", "--config", "--bench", "--proxy", "--user-agent"):
            self.assertNotIn(forbidden, joined)

        st = self.status()
        self.assertEqual(st["state"], "DRAAIT")
        self.assertTrue(st["running"])
        self.assertEqual(st["threads"], 3)
        self.assertEqual(st["miner"]["hashrate"], [2012.4, 1998.7, 2003.1])
        self.assertEqual(st["miner"]["shares_good"], 41)
        self.assertNotIn(d.token, json.dumps(st))          # de toegangscode komt nooit in het statusbestand
        self.assertTrue(any("fake" in line for line in st["log"]))
        self.assertFalse(any("\x1b" in line for line in st["log"]))

    def test_stop(self):
        self.order()
        d = self.daemon()
        d.tick()
        pid = d.proc.pid
        self.order(run=False)
        self.clock.add(3)
        self.assertEqual(d.tick(), "GESTOPT")
        self.assertIsNone(d.proc)
        with self.assertRaises(OSError):
            os.kill(pid, 0)
        self.assertFalse(self.status()["running"])

    def test_gewijzigde_instellingen_herstarten_de_miner(self):
        self.order(threads=4)
        d = self.daemon()
        d.tick()
        first = d.proc.pid
        self.clock.add(3)
        d.tick()
        self.assertEqual(d.proc.pid, first)              # niets veranderd: blijft draaien
        self.order(threads=2)
        self.clock.add(3)
        d.tick()
        self.assertIsNotNone(d.proc)
        self.assertNotEqual(d.proc.pid, first)
        self.assertIn("--threads=2", helpers.wait_recorded(self.record, 2)[-1])

    def test_wisselen_tussen_pool_en_solo(self):
        self.addr = helpers.orchard_address()
        self.order()
        d = self.daemon()
        d.tick()
        first = d.proc.pid
        argv = helpers.wait_recorded(self.record, 1)[-1]
        self.assertEqual(argv.count("-o"), 1)
        self.assertEqual(self.status()["mode"], "pool")
        # Naar solo: de miner herstart met eerst de brug, daarna de pool als reserve.
        self.order(mode="solo")
        self.clock.add(3)
        d.tick()
        self.assertNotEqual(d.proc.pid, first)
        argv = helpers.wait_recorded(self.record, 2)[-1]
        self.assertEqual([argv[i + 1] for i, a in enumerate(argv) if a == "-o"],
                         [control.SOLO_BRIDGE, "stratum.zecnero.org:3334"])
        self.assertEqual(self.status()["mode"], "solo")
        second = d.proc.pid
        # En terug naar de pool: weer alleen de pool.
        self.order(mode="pool")
        self.clock.add(3)
        d.tick()
        self.assertNotEqual(d.proc.pid, second)
        argv = helpers.wait_recorded(self.record, 3)[-1]
        self.assertEqual([argv[i + 1] for i, a in enumerate(argv) if a == "-o"], ["stratum.zecnero.org:3334"])
        self.assertEqual(self.status()["mode"], "pool")

    def test_zonder_tls_geen_vingerafdruk(self):
        self.order(pool="pool.example.net:3333", pool_tls=False, pool_fingerprint="")
        d = self.daemon()
        d.tick()
        argv = helpers.wait_recorded(self.record, 1)[-1]
        self.assertNotIn("--tls", argv)
        self.assertFalse(any(a.startswith("--tls-fingerprint") for a in argv))

    def test_gewenste_toestand_overleeft_een_herstart_van_de_container(self):
        self.order()
        d1 = self.daemon()
        d1.tick()
        self.assertIsNotNone(d1.proc)
        d1._stop("container stopt")
        # nieuwe bewaker, zelfde mappen: de opdracht staat er nog
        self.port = helpers.free_port()
        d2 = self.daemon()
        d2.tick()
        self.assertIsNotNone(d2.proc)

    def test_gestopt_blijft_gestopt_na_een_herstart(self):
        self.order(run=False)
        self.daemon().tick()
        d2 = self.daemon()
        self.assertEqual(d2.tick(), "GESTOPT")
        self.assertIsNone(d2.proc)


class NaEenFout(Basis):
    mode = "crash"

    def test_wachten_en_opnieuw_proberen(self):
        self.order()
        d = self.daemon()
        d.tick()                                       # start; de nep-miner valt meteen om
        d.proc.wait(timeout=10)
        self.clock.add(1)
        self.assertEqual(d.tick(), "WACHT_NA_FOUT")
        self.assertEqual(d.fails, 1)
        self.assertIn("code 3", self.status()["reason"])
        starts = len(helpers.recorded_argv(self.record))
        self.clock.add(20)                             # nog binnen de 30 s
        d.tick()
        self.assertEqual(len(helpers.recorded_argv(self.record)), starts)
        self.clock.add(15)                             # 30 s voorbij: nieuwe poging
        d.tick()
        d.proc.wait(timeout=10)
        self.assertEqual(len(helpers.recorded_argv(self.record)), starts + 1)
        self.clock.add(1)
        d.tick()
        self.assertEqual(d.fails, 2)
        self.assertGreaterEqual(d.next_try - self.clock(), 59)     # tweede keer een minuut

    def test_wachttijd_loopt_op_tot_tien_minuten(self):
        d = self.daemon()
        for _ in range(12):
            d._failed(self.clock(), "test")
        self.assertEqual(d.next_try - self.clock(), 600)

    def test_stop_wist_de_foutenteller(self):
        self.order()
        d = self.daemon()
        d.tick()
        d.proc.wait(timeout=10)
        self.clock.add(1)
        d.tick()
        self.assertEqual(d.fails, 1)
        self.order(run=False)
        self.clock.add(1)
        d.tick()
        self.assertEqual(d.fails, 0)


class Losse(unittest.TestCase):
    def test_kernen_kiezen(self):
        # 6 kernen, 12 threads, broertjes naast elkaar: (0,1) (2,3) ... (10,11)
        core_of = {c: (0, c // 2) for c in range(12)}
        allowed = set(range(12))
        self.assertEqual(minerd.pick_cpus(allowed, core_of, 4), [4, 6, 8, 10])      # 4 verschillende kernen, kern 0 en 1 vrij
        self.assertEqual(minerd.pick_cpus(allowed, core_of, 1), [10])
        self.assertEqual(minerd.pick_cpus(allowed, core_of, 6), [0, 2, 4, 6, 8, 10])
        self.assertEqual(minerd.pick_cpus(allowed, core_of, 8), [0, 2, 4, 6, 8, 9, 10, 11])
        self.assertEqual(minerd.pick_cpus(allowed, core_of, 12), list(range(12)))
        # broertjes ver uit elkaar: (0,6) (1,7) ... (5,11)
        core_of = {c: (0, c % 6) for c in range(12)}
        self.assertEqual(minerd.pick_cpus(allowed, core_of, 4), [2, 3, 4, 5])
        # geen topologie te lezen: gewoon de laatste n
        self.assertEqual(minerd.pick_cpus({0, 1, 2, 3}, {}, 2), [2, 3])
        self.assertEqual(len(minerd.pick_cpus(allowed, core_of, 8)), 8)

    def test_regel_opschonen(self):
        self.assertEqual(minerd.clean_line(b"\x1b[1;32m ok \x1b[0m\r\n"), "ok")
        self.assertEqual(minerd.clean_line(b"a\x00b\x07c"), "abc")
        self.assertEqual(len(minerd.clean_line(b"x" * 5000)), 300)
        self.assertEqual(minerd.clean_line(b"token abc123 hier", "abc123"), "token … hier")
        self.assertEqual(minerd.clean_line(b"\xff\xfe<b>"), "��<b>")

    def test_proefstart_gebruikt_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            binpath, record = helpers.make_fake_miner(tmp, "ok")
            self.assertEqual(minerd.dry_run_check(binpath), 0)
            argv = helpers.recorded_argv(record)[-1]
            self.assertIn("--dry-run", argv)
            self.assertIn("--donate-level=0", argv)

    def test_versie_opvragen(self):
        with tempfile.TemporaryDirectory() as tmp:
            binpath, record = helpers.make_fake_miner(tmp, "ok")
            self.assertEqual(minerd.miner_version(binpath), ("XMRig 6.26.0-zmr", ""))
            self.assertEqual(helpers.recorded_argv(record), [["--version"]])
        version, err = minerd.miner_version("/bestaat/niet")
        self.assertIsNone(version)
        self.assertTrue(err)


@unittest.skipUnless(hasattr(os, "sched_setscheduler"), "alleen op Linux")
class LaagstePrioriteit(Basis):
    def test_miner_draait_op_nice_19_en_sched_idle(self):
        self.order(threads=1)
        d = minerd.MinerDaemon(control_dir=self.control_dir, status_dir=self.status_dir, miner_bin=self.bin,
                               uptime_fn=lambda: 100000.0, clock=self.clock, api_port=self.port)
        self.daemons.append(d)
        d.tick()
        self.assertIsNotNone(d.proc)
        pid = d.proc.pid
        self.assertEqual(os.getpriority(os.PRIO_PROCESS, pid), 19)
        self.assertEqual(os.sched_getscheduler(pid), os.SCHED_IDLE)
        self.assertEqual(len(os.sched_getaffinity(pid)), min(1, len(os.sched_getaffinity(0))))

    def test_mislukt_de_prioriteit_dan_start_hij_niet(self):
        def broken(threads):
            def setup():
                raise OSError("geen prioriteit")
            return setup
        self.order()
        d = minerd.MinerDaemon(control_dir=self.control_dir, status_dir=self.status_dir, miner_bin=self.bin,
                               uptime_fn=lambda: 100000.0, clock=self.clock, api_port=self.port,
                               child_setup_factory=broken)
        self.daemons.append(d)
        self.assertEqual(d.tick(), "WACHT_NA_FOUT")
        self.assertIsNone(d.proc)


if __name__ == "__main__":
    unittest.main()
