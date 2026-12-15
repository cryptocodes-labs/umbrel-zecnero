"""Geschiedenis van de eigen hashrate voor het grafiekje."""

import unittest

import helpers  # noqa: F401
import history

T = 1_797_000_000


class Geschiedenis(unittest.TestCase):
    def test_elke_5_minuten_een_punt(self):
        h = history.History()
        self.assertTrue(h.add_hs(T, 3700.0))
        self.assertFalse(h.add_hs(T + 60, 3710.0))             # te vroeg
        self.assertTrue(h.add_hs(T + 290, 3720.0))             # bijna 5 minuten telt
        self.assertTrue(h.add_hs(T + 590, None))               # een gat: status onbekend
        self.assertTrue(h.add_hs(T + 890, 0))                  # gestopt
        self.assertEqual(h.hs, [[T, 3700.0], [T + 290, 3720.0], [T + 590, None], [T + 890, 0.0]])

    def test_hooguit_24_uur(self):
        h = history.History()
        for i in range(400):
            h.add_hs(T + i * 300, 1000.0 + i)
        self.assertLessEqual(len(h.hs), 289)
        self.assertGreaterEqual(h.hs[0][0], T + 399 * 300 - 86400)

    def test_rare_waarden_niet(self):
        h = history.History()
        for bad in (-1, float("nan"), float("inf"), "3700", True, 1e40, [1]):
            with self.subTest(bad=bad):
                self.assertFalse(h.add_hs(T, bad))
        self.assertEqual(h.hs, [])

    def test_laden_van_schijf_wordt_gecontroleerd(self):
        now = T + 86400
        raw = {"v": 1, "hs": [[T - 10, 1.0],               # ouder dan 24 uur
                              [T + 100, 2.0], [T + 100, 3.0],  # dubbel
                              [T + 50, 4.0],                 # niet oplopend
                              [T + 400, None], ["x", 5.0], [T + 500], [T + 600, -3],
                              [T + 700, "veel"], [now + 3600, 6.0],   # uit de toekomst
                              [T + 800, 7.0]]}
        h = history.History.load(raw, now)
        self.assertEqual(h.hs, [[T + 100, 2.0], [T + 400, None], [T + 800, 7.0]])
        for junk in (None, [], "x", {"hs": "x"}, {"hs": [None, 3]}):
            with self.subTest(junk=junk):
                self.assertEqual(history.History.load(junk, now).hs, [])

    def test_heen_en_terug(self):
        h = history.History()
        h.add_hs(T, 3700.0)
        h.add_hs(T + 300, None)
        again = history.History.load(h.to_json(), T + 600)
        self.assertEqual(again.hs, h.hs)


if __name__ == "__main__":
    unittest.main()
