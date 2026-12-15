"""Winstbewaker: pauzeren en hervatten."""

import unittest

import helpers  # noqa: F401
import guard

H = 3600
T0 = 1_800_000_000


class Pauzeren(unittest.TestCase):
    def run_hours(self, nets, hours=6, auto=False, state=None, start=T0):
        """Eén controle per uur met de gegeven netto bedragen."""
        s = state or guard.new_state()
        events = []
        for i, net in enumerate(nets):
            s, ev = guard.step(s, net, start + i * H, hours, auto)
            events.append(ev)
        return s, events

    def test_niet_te_vroeg(self):
        s, ev = self.run_hours([-0.1] * 6)          # op t0 .. t0+5u: nog geen 6 uur verlies
        self.assertFalse(s["paused"])
        self.assertEqual(ev, [None] * 6)

    def test_pauze_na_zes_uur_verlies(self):
        s, ev = self.run_hours([-0.1] * 7)
        self.assertTrue(s["paused"])
        self.assertEqual(ev, [None] * 6 + ["pause"])
        self.assertIn("6 uur", s["reason"])
        self.assertEqual(s["paused_at"], T0 + 6 * H)

    def test_instelbare_drempel(self):
        s, ev = self.run_hours([-1] * 3, hours=2)
        self.assertEqual(ev, [None, None, "pause"])
        s, ev = self.run_hours([-1] * 24, hours=24)
        self.assertFalse(s["paused"])

    def test_een_positief_uur_begint_het_tellen_opnieuw(self):
        s, ev = self.run_hours([-1, -1, -1, -1, -1, 0.01, -1, -1, -1, -1, -1, -1])
        self.assertFalse(s["paused"])
        self.assertNotIn("pause", ev)
        s, ev = self.run_hours([-1], state=s, start=T0 + 12 * H)
        self.assertEqual(ev, ["pause"])

    def test_nul_is_geen_verlies(self):
        s, ev = self.run_hours([0.0] * 10)
        self.assertFalse(s["paused"])
        self.assertIsNone(s["neg_since"])

    def test_onbekend_telt_niet_als_verlies_en_wist_niets(self):
        s, ev = self.run_hours([None] * 10)
        self.assertFalse(s["paused"])
        self.assertIsNone(s["neg_since"])
        # verlies, dan een uur geen gegevens, dan weer verlies: de teller loopt door
        s, ev = self.run_hours([-1, -1, None, -1, -1, -1, -1])
        self.assertEqual(ev[-1], "pause")

    def test_gat_in_de_controles_begint_opnieuw(self):
        s, _ = self.run_hours([-1, -1, -1])
        # de Umbrel is een dag uit geweest
        s, ev = guard.step(s, -1, T0 + 26 * H, 6, False)
        self.assertIsNone(ev)
        self.assertFalse(s["paused"])
        self.assertEqual(s["neg_since"], T0 + 26 * H)

    def test_klok_terug_begint_opnieuw(self):
        s, _ = self.run_hours([-1, -1, -1])
        s, ev = guard.step(s, -1, T0 - 5 * H, 6, False)
        self.assertIsNone(ev)
        self.assertEqual(s["neg_since"], T0 - 5 * H)


class Hervatten(unittest.TestCase):
    def paused(self):
        s = guard.new_state()
        for i in range(7):
            s, ev = guard.step(s, -1, T0 + i * H, 6, False)
        self.assertTrue(s["paused"])
        return s

    def test_zonder_vinkje_blijft_hij_gepauzeerd(self):
        s = self.paused()
        s, ev = guard.step(s, +5, T0 + 7 * H, 6, False)
        self.assertIsNone(ev)
        self.assertTrue(s["paused"])
        self.assertIn("Start", s["reason"])
        s, ev = guard.step(s, -1, T0 + 8 * H, 6, False)
        self.assertTrue(s["paused"])
        self.assertIn("onder nul", s["reason"])

    def test_met_vinkje_hervat_hij(self):
        s = self.paused()
        s, ev = guard.step(s, -1, T0 + 7 * H, 6, True)       # nog verlies: niets
        self.assertIsNone(ev)
        self.assertTrue(s["paused"])
        s, ev = guard.step(s, +0.01, T0 + 8 * H, 6, True)
        self.assertEqual(ev, "resume")
        self.assertFalse(s["paused"])
        self.assertEqual(s["reason"], "")

    def test_onbekend_hervat_niet(self):
        s = self.paused()
        s, ev = guard.step(s, None, T0 + 7 * H, 6, True)
        self.assertIsNone(ev)
        self.assertTrue(s["paused"])

    def test_start_van_de_gebruiker_heft_de_pauze_op(self):
        s = guard.manual_start(self.paused())
        self.assertFalse(s["paused"])
        self.assertIsNone(s["neg_since"])
        # daarna duurt het weer de volle zes uur
        for i in range(6):
            s, ev = guard.step(s, -1, T0 + (10 + i) * H, 6, False)
            self.assertIsNone(ev)
        s, ev = guard.step(s, -1, T0 + 16 * H, 6, False)
        self.assertEqual(ev, "pause")


class Bewaren(unittest.TestCase):
    def test_rommel_uit_een_bestand_wordt_een_schone_toestand(self):
        for junk in (None, [], "x", {"paused": "ja"}, {"neg_since": "gisteren"},
                     {"neg_since": float("nan")}, {"reason": 5}):
            s = guard.sanitize(junk)
            self.assertEqual(s, guard.new_state())

    def test_pauze_overleeft_bewaren(self):
        import json
        s = guard.new_state()
        for i in range(7):
            s, _ = guard.step(s, -1, T0 + i * H, 6, False)
        again = guard.sanitize(json.loads(json.dumps(s)))
        self.assertEqual(again, s)
        self.assertTrue(again["paused"])

    def test_uren_onder_nul(self):
        s = guard.new_state()
        s, _ = guard.step(s, -1, T0, 6, False)
        self.assertAlmostEqual(guard.hours_negative(s, T0 + 2.5 * H), 2.5)
        self.assertEqual(guard.hours_negative(guard.new_state(), T0), 0.0)


if __name__ == "__main__":
    unittest.main()
