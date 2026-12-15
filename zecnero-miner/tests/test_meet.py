"""Het meetprogramma (hashrate per aantal threads). De echte miner draait hier nooit."""

import json
import os
import tempfile
import unittest

import helpers
import meet


class Meten(unittest.TestCase):
    def test_keuze_van_threads(self):
        self.assertEqual(meet.parse_threads("2,4,6"), [2, 4, 6])
        self.assertEqual(meet.parse_threads(" 8 , 1,1"), [8, 1])
        for bad in ("", "0", "13", "2,x", "-1", "2;4", "1.5"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                meet.parse_threads(bad)

    def test_opdrachtregel_is_alleen_meten(self):
        argv = meet.bench_argv("/usr/local/bin/xmrig-zecnero", 4, "tok")
        self.assertTrue(any(a.startswith("--bench=") for a in argv))
        self.assertIn("--threads=4", argv)
        self.assertIn("--cpu-priority=0", argv)
        self.assertIn("--randomx-wrmsr=-1", argv)
        self.assertIn("--donate-level=0", argv)
        self.assertIn("--http-host=127.0.0.1", argv)
        joined = " ".join(argv)
        for forbidden in ("-o ", "--url", "-u ", "--user", "--submit", "--tls", "stratum", "0.0.0.0"):
            self.assertNotIn(forbidden, joined + " ", forbidden)

    def test_meting_met_de_nep_miner(self):
        with tempfile.TemporaryDirectory() as tmp:
            binpath, record = helpers.make_fake_miner(tmp, "ok")
            hs = meet.measure(binpath, 2, child_setup_factory=None, port=helpers.free_port(),
                              timeout_s=15, poll_s=0.2)
            self.assertEqual(hs, 1998.7)                    # het gemiddelde over 60 s uit het voorbeeld
            argv = helpers.recorded_argv(record)[-1]
            self.assertIn("--threads=2", argv)

    def test_miner_valt_om_geeft_geen_meting(self):
        with tempfile.TemporaryDirectory() as tmp:
            binpath, _ = helpers.make_fake_miner(tmp, "crash")
            self.assertIsNone(meet.measure(binpath, 2, child_setup_factory=None, port=helpers.free_port(),
                                           timeout_s=5, poll_s=0.1))

    def test_weigert_terwijl_de_miner_draait(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "status.json")
            self.assertFalse(meet.miner_is_running(path))
            with open(path, "w") as f:
                json.dump({"running": True}, f)
            self.assertTrue(meet.miner_is_running(path))
            with open(path, "w") as f:
                json.dump({"running": "nee"}, f)
            self.assertFalse(meet.miner_is_running(path))


if __name__ == "__main__":
    unittest.main()
