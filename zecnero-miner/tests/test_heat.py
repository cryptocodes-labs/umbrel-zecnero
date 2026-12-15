"""Warmtebeveiliging: pauzeren, afkoelen en verdergaan."""

import threading
import unittest

import helpers  # noqa: F401
import heat
import server
from test_server import Basis


def run(temps, every=5, state=None, t=1000.0):
    s, events = state or heat.new_state(), []
    for temp in temps:
        s, e = heat.step(s, temp, t)
        events.append(e)
        t += every
    return s, events, t


class Rekenen(unittest.TestCase):
    def test_gewone_warmte_pauzeert_niet(self):
        s, events, _ = run([81.0, 87.9] * 200)
        self.assertFalse(s["paused"])
        self.assertEqual(set(events), {None})

    def test_pauzeert_na_30_seconden_te_heet(self):
        _, events, _ = run([88.0] * 7)
        self.assertEqual(events, [None] * 6 + ["pause"])

    def test_korte_piek_telt_niet(self):
        s, _, _ = run(([90.0] * 5 + [80.0]) * 10)
        self.assertFalse(s["paused"])

    def test_95_graden_pauzeert_meteen(self):
        _, events, _ = run([95.0])
        self.assertEqual(events, ["pause"])

    def test_gaat_pas_verder_onder_75_en_na_5_minuten(self):
        s, _, t = run([96.0])
        s, events, t = run([60.0] * 59, state=s, t=t)
        self.assertEqual(set(events), {None})               # 5 minuten nog niet om
        s, events, t = run([75.0] * 20, state=s, t=t)
        self.assertTrue(s["paused"])                        # 75 is niet onder 75
        s, events, _ = run([74.9], state=s, t=t)
        self.assertEqual(events, ["resume"])
        self.assertFalse(s["paused"])

    def test_sensor_weg(self):
        self.assertFalse(run([None] * 50)[0]["paused"])
        s, _, t = run([96.0])
        s, _, _ = run([None] * 200, state=s, t=t)
        self.assertTrue(s["paused"])                        # onbekend is niet afgekoeld
        self.assertIn("niet te lezen", heat.reason(s))

    def test_gat_in_de_metingen_telt_niet_als_hitte(self):
        s, events, _ = run([90.0, 90.0], every=3600)
        self.assertEqual(events, [None, None])

    def test_klok_terug_laat_hem_niet_eeuwig_wachten(self):
        s, _, _ = run([96.0], t=1_000_000.0)
        s, events, _ = run([60.0] * 62, state=s, t=1000.0)
        self.assertIn("resume", events)


class InDeApp(Basis):
    def hot(self, a, temp, ticks=1):
        a.temp_fn = lambda: temp
        out = []
        for _ in range(ticks):
            out.append(a.heat_tick())
            self.clock.add(5)
        return out

    def test_pauze_bereikt_de_miner_en_hervat_vanzelf(self):
        a = self.started()
        a.update_settings({"ntfy_topic": "zmr-test-onderwerp"})
        self.assertTrue(self.desired()["run"])
        self.hot(a, 90.0, 7)
        self.assertFalse(self.desired()["run"])
        self.assertIn("warmtebeveiliging", self.desired()["reason"])
        self.miner_reports(state="GESTOPT")
        st = a.status()
        self.assertEqual(st["state"], "GEPAUZEERD")
        self.assertTrue(st["armed"])
        self.assertTrue(st["heat"]["paused"])
        self.assertEqual(len(self.sent), 1)
        self.hot(a, 60.0, 61)
        self.assertTrue(self.desired()["run"])
        self.assertEqual(len(self.sent), 1)

    def test_start_zet_de_beveiliging_niet_opzij(self):
        a = self.started()
        self.hot(a, 96.0)
        ok, msg = a.start()
        self.assertTrue(ok)
        self.assertIn("warmtebeveiliging", msg)
        self.assertFalse(self.desired()["run"])

    def test_stop_blijft_gestopt_na_afkoelen(self):
        a = self.started()
        self.hot(a, 96.0)
        a.stop()
        self.assertEqual(a.status()["state"], "GESTOPT")
        self.hot(a, 50.0, 70)
        self.assertFalse(self.desired()["run"])

    def test_heet_terwijl_gestopt_geeft_geen_melding(self):
        a = self.app()
        a.update_settings({"address": self.addr, "ntfy_topic": "zmr-test-onderwerp"})
        self.hot(a, 96.0)
        self.assertEqual(self.sent, [])
        self.assertEqual(a.status()["state"], "GESTOPT")

    def test_winstbewaker_blijft_gepauzeerd_na_afkoelen(self):
        a = self.started()
        a.guard["paused"] = True
        self.hot(a, 96.0)
        self.hot(a, 50.0, 70)
        self.assertFalse(a.heat["paused"])
        self.assertFalse(self.desired()["run"])

    def test_mislukt_wegschrijven_wordt_herhaald(self):
        a = self.started()
        good = a.desired_path
        a.desired_path = "/bestaat/niet/desired.json"
        self.hot(a, 96.0)
        self.assertTrue(a.write_error)
        a.desired_path = good
        self.assertTrue(self.desired()["run"])
        self.hot(a, 96.0)
        self.assertFalse(self.desired()["run"])

    def test_onleesbare_sensor_staat_bij_de_meldingen(self):
        a = self.started()
        a.temp_fn = lambda: None
        self.assertTrue(any("warmtebeveiliging werkt nu niet" in n for n in a.status()["notes"]))

    def test_lus_overleeft_fouten(self):
        a = self.started()
        stop, calls = threading.Event(), []

        def kapot():
            calls.append(1)
            if len(calls) == 2:
                stop.set()
            raise RuntimeError("sensor")
        a.temp_fn = kapot
        old, server.HEAT_EVERY_S = server.HEAT_EVERY_S, 0.01
        try:
            a.heat_loop(stop)
        finally:
            server.HEAT_EVERY_S = old
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
