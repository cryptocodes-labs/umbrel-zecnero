"""De solo-stand aan de kant van dashboard en miner: instelling, opdracht en
opdrachtregel. De node-bewaker zelf staat in test_noded.py."""

import os
import tempfile
import unittest

import helpers
import control
import minerd
import settings as cfg


class Instelling(unittest.TestCase):
    def test_standaard_pool(self):
        self.assertEqual(cfg.DEFAULTS["mode"], "pool")
        self.assertFalse(cfg.is_solo(cfg.DEFAULTS))

    def test_solo_met_orchard_adres(self):
        a = helpers.orchard_address()
        new, errors = cfg.clean({"mode": "solo", "address": a})
        self.assertEqual(errors, {})
        self.assertTrue(cfg.is_solo(new))

    def test_solo_zonder_adres_of_zonder_orchard(self):
        _, errors = cfg.clean({"mode": "solo"})
        self.assertIn("mode", errors)
        _, errors = cfg.clean({"mode": "solo", "address": helpers.fake_address()})
        self.assertIn("address", errors)
        # Al opgeslagen adres zonder Orchard, alleen de stand gewijzigd: fout bij de stand.
        base = dict(cfg.DEFAULTS, address=helpers.fake_address())
        _, errors = cfg.clean({"mode": "solo"}, base)
        self.assertIn("mode", errors)

    def test_onzin_stand(self):
        _, errors = cfg.clean({"mode": "solo; rm -rf /"})
        self.assertEqual(errors.get("mode"), "Kies pool of solo.")


class Opdracht(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, control.DESIRED_FILE)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, run, **over):
        s = dict(cfg.DEFAULTS, **over)
        control.write(self.path, control.make(run, s, "Gestopt."))

    def test_oude_opdracht_zonder_stand_is_pool(self):
        self.write(True, address=helpers.fake_address())
        raw = control.read(self.path)
        self.assertTrue(raw["run"])
        self.assertEqual(raw["mode"], "pool")

    def test_solo_opdracht(self):
        a = helpers.orchard_address()
        self.write(True, mode="solo", address=a)
        job = control.read(self.path)
        self.assertTrue(job["run"])
        self.assertEqual(job["mode"], "solo")
        self.assertEqual(control.read_solo(self.path), {"solo": True, "address": a, "reason": ""})

    def test_node_draait_ook_als_de_miner_gestopt_is(self):
        a = helpers.orchard_address()
        self.write(False, mode="solo", address=a)
        self.assertFalse(control.read(self.path)["run"])
        self.assertTrue(control.read_solo(self.path)["solo"])

    def test_solo_zonder_orchard_mint_niet(self):
        self.write(True, mode="solo", address=helpers.fake_address())
        job = control.read(self.path)
        self.assertFalse(job["run"])
        self.assertIn("Orchard", job["reason"])
        self.assertFalse(control.read_solo(self.path)["solo"])

    def test_pool_stand_zet_de_node_uit(self):
        self.write(True, address=helpers.orchard_address())
        self.assertFalse(control.read_solo(self.path)["solo"])
        os.unlink(self.path)
        self.assertFalse(control.read_solo(self.path)["solo"])

    def test_vreemde_stand_is_stoppen(self):
        job = control.make(True, dict(cfg.DEFAULTS, address=helpers.orchard_address()))
        job["mode"] = "anders"
        control.write(self.path, job)
        self.assertFalse(control.read(self.path)["run"])
        self.assertFalse(control.read_solo(self.path)["solo"])


class Opdrachtregel(unittest.TestCase):
    def job(self, mode):
        return {"mode": mode, "address": helpers.orchard_address(), "pool": "stratum.zecnero.org:3334",
                "tls": True, "fingerprint": "ab" * 32, "threads": 6}

    def test_pool(self):
        argv = minerd.build_argv("/bin/x", self.job("pool"), "tok")
        self.assertEqual(argv.count("-o"), 1)
        self.assertNotIn(control.SOLO_BRIDGE, argv)

    def test_solo_eerst_de_brug_dan_de_pool(self):
        argv = minerd.build_argv("/bin/x", self.job("solo"), "tok")
        pools = [argv[i + 1] for i, a in enumerate(argv) if a == "-o"]
        self.assertEqual(pools, [control.SOLO_BRIDGE, "stratum.zecnero.org:3334"])
        bridge = argv[argv.index(control.SOLO_BRIDGE):argv.index("stratum.zecnero.org:3334")]
        # Geen TLS en geen vingerafdruk naar de brug; die gelden alleen voor de pool erna.
        self.assertNotIn("--tls", bridge)
        self.assertFalse(any(a.startswith("--tls-fingerprint") for a in bridge))
        rest = argv[argv.index("stratum.zecnero.org:3334"):]
        self.assertIn("--tls", rest)
        self.assertIn("--tls-fingerprint=" + "ab" * 32, rest)
        self.assertIn(f"{helpers.orchard_address()}.{control.WORKER_NAME}", rest)
        for need in ("--donate-level=0", "--randomx-wrmsr=-1", "--http-host=127.0.0.1", "--retries=5"):
            self.assertIn(need, argv)

    def test_brug_is_vast_en_intern(self):
        self.assertEqual(control.SOLO_BRIDGE, "cryptocode-zecnero-miner_node_1:18651")


if __name__ == "__main__":
    unittest.main()
