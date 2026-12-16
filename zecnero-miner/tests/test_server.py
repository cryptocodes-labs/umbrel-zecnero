"""Dashboard en winstbewaker: bewaren, knoppen, de uurcontrole en de webkant."""

import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import helpers
import control
import server
import settings as cfg
import sources

H = 3600


class FakeNet:
    """Vaste antwoorden in plaats van internet."""

    def __init__(self):
        self.net_hs = 1_000_000.0
        self.block_time = 75.0
        self.price_usd = 2.0
        self.volume = 50_000.0
        self.fee = 1.0
        self.per_block = 75_000_000.0       # = net_hs * bloktijd: dezelfde kans als zonder moeilijkheid
        self.fail = set()
        self.status = None
        self.calls = []
        self.workers = []                   # wat de pool over de apparaten op het adres zegt

    def _maybe_fail(self, name):
        self.calls.append(name)
        if name in self.fail:
            err = sources.SourceError(f"{name} kapot")
            err.status = self.status
            raise err

    def network(self, now):
        self._maybe_fail("network")
        return {"net_hs": self.net_hs, "block_time_s": self.block_time, "height": 3321,
                "window_blocks": 120, "source": "explorer.zecnero.org",
                "difficulty": self.per_block / 8192 if self.per_block else None,
                "hashes_per_block": self.per_block}

    def difficulty_history(self, height, scale):
        self._maybe_fail("difficulty_history")
        self.history_args = (height, scale)
        return sources.parse_difficulty_history(helpers.fixture("explorer_difficulty_history.json"), scale)

    def pool_stats(self):
        self._maybe_fail("pool_stats")
        return {"fee_pct": self.fee, "min_payout_zmr": 0.5, "net_hs": 990_000.0, "pool_hs": 5e6,
                "height": 3321, "algorithm": "rx/zecnero2", "stale": False}

    def pool_miner(self, address):
        self._maybe_fail("pool_miner")
        return {"balance_zmr": 0.25, "immature_zmr": 0.1, "paid_zmr": 1.5, "in_flight_zmr": 0.0,
                "hashrate": 2000.0, "workers": len(self.workers),
                "worker_list": [dict(w) for w in self.workers]}

    def price(self):
        self._maybe_fail("price")
        return {"last": self.price_usd, "bid": self.price_usd * 0.8, "ask": self.price_usd,
                "volume_usdt": self.volume, "volume_zmr": 100.0, "source": "NoirTrade ZMR/USDT"}


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dirs = {}
        for name in ("state", "control", "status", "node"):
            self.dirs[name] = os.path.join(self.tmp.name, name)
            os.mkdir(self.dirs[name])
        self.clock = helpers.Clock()
        self.net = FakeNet()
        self.sent = []
        self.addr = helpers.fake_address()

    def tearDown(self):
        self.tmp.cleanup()

    def app(self):
        return server.App(state_dir=self.dirs["state"], control_dir=self.dirs["control"],
                          status_dir=self.dirs["status"], clock=self.clock, net=self.net,
                          notify=lambda *a: self.sent.append(a), temp_fn=lambda: 47.5,
                          node_dir=self.dirs["node"])

    def desired(self):
        return control.read(os.path.join(self.dirs["control"], control.DESIRED_FILE))

    def node_reports(self, state="KLAAR", **over):
        """Zet een statusbestand neer zoals de node-container dat schrijft."""
        st = {"v": 1, "ts": self.clock(), "state": state, "reason": "", "node_running": True,
              "bridge_running": state == "KLAAR", "bridge_since": self.clock() - 600, "height": 5000,
              "est_height": 5000, "peers": 8, "tip_age_s": 40,
              "explorer": {"ok": True, "height": 5000, "ts": self.clock(), "note": ""},
              "template_s": 1.4, "template_ts": self.clock() - 600, "shares": 12, "last_login": self.clock() - 500,
              "last_work": self.clock() - 30, "work_height": 5001, "blocks": [], "eos_height": 120960,
              "eos_days_left": 100.7, "eos_warn": False, "node_version": "zecnerod 1.0.0",
              "bridge_version": "zecnero-bridge 0.2.0", "fails": 0, "log": ["ok"], "bridge_log": []}
        st.update(over)
        with open(os.path.join(self.dirs["node"], "noded-status.json"), "w") as f:
            json.dump(st, f)

    def miner_reports(self, hs=1000.0, state="DRAAIT", best=None, pool="stratum.zecnero.org:3334"):
        """Zet een statusbestand neer zoals de miner-container dat schrijft."""
        st = {"v": 1, "ts": self.clock(), "state": state, "reason": "", "desired_run": True,
              "grace_left_s": 0, "threads": 4, "pool": "stratum.zecnero.org:3334", "tls": True,
              "running": state == "DRAAIT", "fails": 0, "miner_version": "XMRig 6.26.0-zmr",
              "miner_version_error": "", "log": ["net use pool"],
              "miner": {"hashrate": [hs, hs, hs], "shares_good": 41, "shares_total": 42, "best_diff": best,
                        "pool": pool, "version": "6.26.0-zmr"}}
        with open(os.path.join(self.dirs["status"], "status.json"), "w") as f:
            json.dump(st, f)

    def started(self):
        a = self.app()
        ok, errors = a.update_settings({"address": self.addr})
        self.assertTrue(ok, errors)
        self.assertTrue(a.start()[0])
        return a

    def hourly(self, a, hours):
        events = []
        for _ in range(hours):
            self.clock.add(H)
            self.miner_reports(self.hs)
            a.run_check()
            events.append(a.guard["paused"])
        return events

    hs = 1000.0


class NaInstallatie(Basis):
    def test_staat_op_gestopt(self):
        a = self.app()
        st = a.status()
        self.assertEqual(st["state"], "GESTOPT")
        self.assertFalse(st["armed"])
        self.assertFalse(st["effective_run"])
        self.assertIn("uitbetaaladres", st["reason"])
        d = self.desired()
        self.assertFalse(d["run"])
        self.assertEqual(st["settings"]["threads"], 4)
        self.assertEqual(st["settings"]["address"], "")

    def test_start_zonder_adres_wordt_geweigerd(self):
        a = self.app()
        ok, msg = a.start()
        self.assertFalse(ok)
        self.assertIn("adres", msg)
        self.assertFalse(a.armed)
        self.assertFalse(self.desired()["run"])

    def test_adres_invullen_start_niets(self):
        a = self.app()
        self.assertTrue(a.update_settings({"address": self.addr})[0])
        self.assertFalse(self.desired()["run"])
        self.assertEqual(a.status()["state"], "GESTOPT")
        self.assertIn("Start", a.status()["reason"])

    def test_pas_na_adres_en_start(self):
        a = self.started()
        d = self.desired()
        self.assertTrue(d["run"])
        self.assertEqual(d["address"], self.addr)
        self.assertEqual(d["threads"], 4)
        self.assertEqual(d["pool"], "stratum.zecnero.org:3334")
        self.assertTrue(d["tls"])

    def test_ongeldig_adres_wordt_niet_bewaard(self):
        a = self.app()
        ok, errors = a.update_settings({"address": "nu1kapot"})
        self.assertFalse(ok)
        self.assertIn("address", errors)
        self.assertEqual(a.settings["address"], "")
        self.assertFalse(os.path.exists(os.path.join(self.dirs["state"], "settings.json")))

    def test_seed_wordt_geweigerd_en_komt_nergens_op_schijf(self):
        a = self.app()
        seed = "abandon ability able about above absent absorb abstract absurd abuse access accident"
        ok, errors = a.update_settings({"address": seed})
        self.assertFalse(ok)
        self.assertIn("seed", errors["address"])
        for root, _, files in os.walk(self.tmp.name):
            for name in files:
                with open(os.path.join(root, name)) as f:
                    self.assertNotIn("abandon", f.read(), name)

    def test_adres_wissen_stopt_de_miner(self):
        a = self.started()
        self.assertTrue(a.update_settings({"address": ""})[0])
        self.assertFalse(a.armed)
        self.assertFalse(self.desired()["run"])


class Bewaren(Basis):
    def test_gestart_blijft_gestart_na_een_herstart(self):
        self.started()
        b = self.app()
        self.assertTrue(b.armed)
        self.assertTrue(self.desired()["run"])
        self.assertEqual(b.settings["address"], self.addr)

    def test_gestopt_blijft_gestopt_na_een_herstart(self):
        a = self.started()
        a.stop()
        b = self.app()
        self.assertFalse(b.armed)
        self.assertFalse(self.desired()["run"])
        self.assertEqual(b.settings["address"], self.addr)      # het adres blijft wel bewaard

    def test_instellingen_overleven_een_herstart(self):
        a = self.app()
        ok, errors = a.update_settings({"address": self.addr, "threads": 6, "watts": "15,5", "kwh_eur": "0,32",
                                        "guard_hours": 3, "auto_resume": True, "ntfy_topic": "mijn-onderwerp-123"})
        self.assertTrue(ok, errors)
        b = self.app()
        self.assertEqual(b.settings["threads"], 6)
        self.assertAlmostEqual(b.settings["watts"], 15.5)
        self.assertAlmostEqual(b.settings["kwh_eur"], 0.32)
        self.assertEqual(b.settings["guard_hours"], 3)
        self.assertTrue(b.settings["auto_resume"])
        self.assertEqual(b.settings["ntfy_topic"], "mijn-onderwerp-123")

    def test_kapot_toestandsbestand_betekent_gestopt(self):
        self.started()
        for junk in ("", "{", "[]", '"true"', '{"armed": "true"}', '{"armed": 1}', "x" * 300000):
            with open(os.path.join(self.dirs["state"], "state.json"), "w") as f:
                f.write(junk)
            b = self.app()
            with self.subTest(junk=junk[:20]):
                self.assertFalse(b.armed)
                self.assertFalse(self.desired()["run"])

    def test_kapot_instellingenbestand_geeft_standaard_en_gestopt(self):
        self.started()
        with open(os.path.join(self.dirs["state"], "settings.json"), "w") as f:
            f.write("{kapot")
        b = self.app()
        self.assertEqual(b.settings["address"], "")
        self.assertEqual(b.settings["threads"], 4)
        self.assertFalse(b.armed)                     # geen adres meer: niet minen
        self.assertFalse(self.desired()["run"])

    def test_pauze_van_de_winstbewaker_overleeft_een_herstart(self):
        a = self.started()
        self.net.price_usd = 0.000001
        self.hourly(a, 8)
        self.assertTrue(a.guard["paused"])
        b = self.app()
        self.assertTrue(b.armed)
        self.assertTrue(b.guard["paused"])
        self.assertFalse(self.desired()["run"])
        self.assertEqual(b.status()["state"], "GEPAUZEERD")

    def test_ntfy_onderwerp_komt_nooit_terug_naar_het_scherm(self):
        a = self.app()
        a.update_settings({"ntfy_topic": "heel-geheim-onderwerp"})
        text = json.dumps(a.status())
        self.assertNotIn("heel-geheim-onderwerp", text)
        self.assertTrue(a.status()["settings"]["ntfy_set"])
        # leeg laten in het formulier wijzigt niets; uitdrukkelijk leeg wist het
        a.update_settings({"threads": 5})
        self.assertEqual(a.settings["ntfy_topic"], "heel-geheim-onderwerp")
        a.update_settings({"ntfy_topic": ""})
        self.assertFalse(a.status()["settings"]["ntfy_set"])


class BesteShare(Basis):
    def test_hoogste_blijft_bewaard_ook_na_een_herstart(self):
        a = self.started()
        self.assertIsNone(a.status()["best_share"])
        self.miner_reports(best=5_000_000)
        a.observe()
        first = self.clock()
        self.assertEqual((a.status()["best_share"], a.status()["best_share_ts"]), (5_000_000, first))
        self.clock.add(60)
        self.miner_reports(best=1_000)            # de miner is opnieuw begonnen
        a.observe()
        self.assertEqual((a.status()["best_share"], a.status()["best_share_ts"]), (5_000_000, first))
        self.assertEqual(a.status()["miner"]["miner"]["best_diff"], 1_000)
        b = self.app()
        self.assertEqual((b.best_share, b.best_share_ts), (5_000_000, first))
        self.miner_reports(best=6_000_000)
        b.observe()
        self.assertEqual(b.status()["best_share"], 6_000_000)

    def test_rommel_in_het_bestand_telt_niet(self):
        for bad in ("veel", -1, 0, True, None, 10 ** 15):
            with self.subTest(bad=bad):
                with open(os.path.join(self.dirs["state"], "state.json"), "w") as f:
                    json.dump({"armed": False, "best_share": bad, "best_share_ts": 5}, f)
                a = self.app()
                self.assertIsNone(a.best_share)
                self.assertIsNone(a.best_share_ts)

    def test_zonder_gegevens_van_de_miner(self):
        a = self.started()
        self.miner_reports()
        a.observe()
        self.assertIsNone(a.best_share)


class Winstbewaker(Basis):
    def test_schatting_met_vaste_getallen(self):
        a = self.started()
        self.miner_reports(1000.0)
        a.run_check()
        c = a.status()["check"]
        self.assertTrue(c["schatting"])
        e = c["estimate"]
        self.assertTrue(e["schatting"])
        self.assertAlmostEqual(e["zmr_day"], 6.91416, places=6)
        self.assertAlmostEqual(e["net_usd_day"], 13.735008, places=6)
        self.assertEqual(c["price_source"], "NoirTrade ZMR/USDT, laatste prijs")
        self.assertEqual(c["price_usd"], 2.0)
        self.assertEqual(c["bid_usd"], 1.6)
        self.assertEqual(c["fee_source"], "pool")
        self.assertEqual(c["own_hs_source"], "nu gemeten")
        self.assertIs(c["volume_warning"], False)
        self.assertAlmostEqual(c["network_production_usd_day"], 14400.0)
        self.assertEqual(a.status()["pool_account"]["balance_zmr"], 0.25)
        self.assertEqual(a.status()["cpu_temp_c"], 47.5)

    def test_dun_volume_geeft_een_waarschuwing(self):
        a = self.started()
        self.net.volume = 600.0
        self.miner_reports()
        a.run_check()
        self.assertIs(a.status()["check"]["volume_warning"], True)

    def test_pauze_na_zes_uur_verlies_met_reden_en_melding(self):
        a = self.started()
        a.update_settings({"ntfy_topic": "mijn-onderwerp-123"})
        self.net.price_usd = 0.000001                    # opbrengst vrijwel nul: netto negatief
        paused = self.hourly(a, 7)
        self.assertEqual(paused, [False] * 6 + [True])
        self.assertFalse(self.desired()["run"])
        st = a.status()
        self.assertEqual(st["state"], "GEPAUZEERD")
        self.assertIn("6 uur", st["reason"])
        self.assertTrue(st["armed"])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], "mijn-onderwerp-123")
        self.assertIn("gepauzeerd", self.sent[0][1])

    def test_zonder_ntfy_geen_melding(self):
        a = self.started()
        self.net.price_usd = 0.000001
        self.hourly(a, 8)
        self.assertTrue(a.guard["paused"])
        self.assertEqual(self.sent, [])

    def test_niet_vanzelf_hervatten_zonder_vinkje(self):
        a = self.started()
        self.net.price_usd = 0.000001
        self.hourly(a, 8)
        self.net.price_usd = 2.0
        self.hourly(a, 5)
        self.assertTrue(a.guard["paused"])
        self.assertFalse(self.desired()["run"])
        self.assertIn("Start", a.status()["reason"])
        # de knop Start heft de pauze op
        self.assertTrue(a.start()[0])
        self.assertFalse(a.guard["paused"])
        self.assertTrue(self.desired()["run"])

    def test_wel_vanzelf_hervatten_met_vinkje(self):
        a = self.started()
        a.update_settings({"auto_resume": True, "ntfy_topic": "mijn-onderwerp-123"})
        self.net.price_usd = 0.000001
        self.hourly(a, 8)
        self.assertFalse(self.desired()["run"])
        self.net.price_usd = 2.0
        self.clock.add(H)
        a.run_check()                                   # miner staat stil: rekent met de laatst gemeten hashrate
        self.assertFalse(a.guard["paused"])
        self.assertTrue(self.desired()["run"])
        self.assertEqual(a.status()["check"]["own_hs_source"], "laatst gemeten")
        self.assertEqual([s[1] for s in self.sent], ["Zecnero Miner gepauzeerd", "Zecnero Miner hervat"])

    def test_gestopt_door_de_gebruiker_wordt_nooit_vanzelf_gestart(self):
        a = self.started()
        a.update_settings({"auto_resume": True})
        self.net.price_usd = 0.000001
        self.hourly(a, 8)
        a.stop()
        self.net.price_usd = 2.0
        self.clock.add(H)
        a.run_check()
        self.assertFalse(a.guard["paused"])             # de pauze is voorbij...
        self.assertFalse(self.desired()["run"])         # ...maar Stop van de gebruiker blijft staan

    def test_geen_prijs_dan_handmatige_prijs(self):
        a = self.started()
        a.update_settings({"manual_price_usd": "1,25"})
        self.net.fail.add("price")
        self.miner_reports()
        a.run_check()
        c = a.status()["check"]
        self.assertEqual(c["price_usd"], 1.25)
        self.assertEqual(c["price_source"], "handmatig ingevuld")
        self.assertIsNone(c["volume_warning"])
        self.assertTrue(any("NoirTrade" in n for n in c["notes"]))
        self.assertIsNotNone(c["estimate"]["net_usd_day"])

    def test_geen_prijs_en_geen_handmatige_prijs_pauzeert_niet(self):
        a = self.started()
        self.net.fail.add("price")
        self.hourly(a, 10)
        self.assertFalse(a.guard["paused"])
        self.assertTrue(self.desired()["run"])
        c = a.status()["check"]
        self.assertIsNone(c["price_usd"])
        self.assertIsNone(c["estimate"]["net_usd_day"])
        self.assertIsNotNone(c["estimate"]["zmr_day"])

    def test_alle_bronnen_kapot_pauzeert_niet_en_valt_niet_om(self):
        a = self.started()
        self.net.fail.update({"network", "pool_stats", "price", "pool_miner"})
        self.hourly(a, 10)
        self.assertFalse(a.guard["paused"])
        self.assertTrue(self.desired()["run"])
        c = a.status()["check"]
        self.assertIsNone(c["estimate"])
        self.assertEqual(c["fee_source"], "instelling")
        self.assertGreaterEqual(len(c["notes"]), 3)

    def test_explorer_kapot_dan_netwerkcijfer_van_de_pool(self):
        a = self.started()
        self.net.fail.add("network")
        self.miner_reports()
        a.run_check()
        c = a.status()["check"]
        self.assertEqual(c["network"]["net_hs"], 990_000.0)
        self.assertEqual(c["network"]["block_time_s"], 75)
        self.assertIn("aangenomen", c["network"]["source"])
        self.assertIsNotNone(c["estimate"])

    def test_andere_pool_vraagt_niets_aan_de_officiele_pool(self):
        a = self.started()
        a.update_settings({"pool": "zmr.example.net:4444"})
        self.miner_reports()
        a.run_check()
        self.assertNotIn("pool_stats", self.net.calls)
        self.assertNotIn("pool_miner", self.net.calls)
        st = a.status()
        self.assertFalse(st["official_pool"])
        self.assertEqual(st["check"]["fee_source"], "instelling")
        self.assertIsNone(st["pool_account"])

    def test_pool_kent_het_adres_nog_niet(self):
        a = self.started()
        self.net.fail.add("pool_miner")
        self.net.status = 400
        self.miner_reports()
        a.run_check()
        st = a.status()
        self.assertIsNone(st["pool_account"])
        self.assertTrue(any("nog geen saldo" in n for n in st["check"]["notes"]))
        self.assertIsNotNone(st["check"]["estimate"])          # de schatting gaat gewoon door

    def test_nog_geen_hashrate_dan_geen_schatting_en_geen_pauze(self):
        a = self.started()
        self.net.price_usd = 0.000001
        for _ in range(10):
            self.clock.add(H)
            a.run_check()
        self.assertFalse(a.guard["paused"])
        self.assertIsNone(a.status()["check"]["estimate"])

    def test_oude_of_ontbrekende_minerstatus(self):
        a = self.started()
        self.assertEqual(a.status()["state"], "ONBEKEND")
        self.miner_reports()
        self.assertEqual(a.status()["state"], "DRAAIT")
        self.clock.add(120)
        st = a.status()
        self.assertEqual(st["state"], "ONBEKEND")
        self.assertTrue(st["miner_stale"])

    def test_liegend_statusbestand_komt_niet_ongefilterd_op_het_scherm(self):
        a = self.started()
        with open(os.path.join(self.dirs["status"], "status.json"), "w") as f:
            json.dump({"v": 1, "ts": self.clock(), "state": "<script>alert(1)</script>", "reason": "x" * 9000,
                       "threads": "veel", "pool": 5, "running": "ja", "fails": -3,
                       "miner": {"hashrate": ["<b>", 1e99, -1], "extra": "<img>"},
                       "log": ["ok", 5, None, "y" * 5000], "extra": {"a": 1}}, f)
        st = a.status()
        self.assertEqual(st["state"], "ONBEKEND")
        m = st["miner"]
        self.assertEqual(m["state"], "ONBEKEND")
        self.assertEqual(len(m["reason"]), 300)
        self.assertIsNone(m["threads"])
        self.assertIsNone(m["pool"])
        self.assertFalse(m["running"])
        self.assertEqual(m["miner"]["hashrate"], [None, None, None])
        self.assertEqual([len(x) for x in m["log"]], [2, 300])
        self.assertNotIn("extra", m)
        self.assertNotIn("<img>", json.dumps(st))

    def test_verversen_mag_niet_te_vaak(self):
        a = self.started()
        a.run_check()
        ok, msg = a.refresh()
        self.assertFalse(ok)
        self.assertIn("minuut", msg)

    def test_observeren_onthoudt_de_hashrate(self):
        a = self.started()
        self.miner_reports(1234.0)
        a.observe()
        self.assertEqual(a.last_hs, 1234.0)
        b = self.app()
        self.assertEqual(b.last_hs, 1234.0)


class Solo(Basis):
    def solo(self):
        self.addr = helpers.orchard_address()
        a = self.app()
        ok, errors = a.update_settings({"address": self.addr, "mode": "solo"})
        self.assertTrue(ok, errors)
        self.assertTrue(a.start()[0])
        return a

    def test_standaard_pool_zonder_node(self):
        a = self.started()
        st = a.status()
        self.assertEqual(st["settings"]["mode"], "pool")
        self.assertIsNone(st["node"])
        self.assertEqual(st["solo_bridge"], control.SOLO_BRIDGE_HOST)

    def test_wisselen_via_het_dashboard(self):
        a = self.solo()
        path = os.path.join(self.dirs["control"], control.DESIRED_FILE)
        self.assertEqual(self.desired()["mode"], "solo")
        self.assertTrue(control.read_solo(path)["solo"])
        ok, errors = a.update_settings({"mode": "pool"})
        self.assertTrue(ok, errors)
        self.assertEqual(self.desired()["mode"], "pool")
        self.assertTrue(self.desired()["run"])                  # de miner blijft gewoon minen
        self.assertFalse(control.read_solo(path)["solo"])       # en de node gaat uit
        ok, errors = a.update_settings({"mode": "solo"})
        self.assertTrue(ok, errors)
        self.assertEqual(self.desired()["mode"], "solo")
        # Gestopt: de node blijft bij de keten, de miner mint niet.
        a.stop()
        self.assertFalse(self.desired()["run"])
        self.assertTrue(control.read_solo(path)["solo"])
        # De stand overleeft een herstart van het dashboard.
        self.assertEqual(self.app().status()["settings"]["mode"], "solo")

    def test_solo_via_eigen_node_geen_poolfee(self):
        a = self.solo()
        self.node_reports()
        self.miner_reports(1000.0, pool=control.SOLO_BRIDGE)
        a.run_check()
        c = a.status()["check"]
        self.assertTrue(c["solo_active"])
        self.assertEqual(c["fee_source"], "eigen node: geen poolfee")
        self.assertEqual(c["estimate"]["pool_fee_pct"], 0.0)
        so = c["solo"]
        self.assertAlmostEqual(so["blocks_per_day"], 1000 / 1_000_000 * 1152, places=9)
        self.assertAlmostEqual(so["days_per_block"], 1 / 1.152, places=6)
        self.assertTrue(0 < so["chance_day"] < 1)
        self.assertEqual(a.status()["node"]["state"], "KLAAR")

    def test_solo_maar_nog_via_de_pool_dan_wel_poolfee(self):
        a = self.solo()
        self.node_reports(state="SYNC")
        self.miner_reports(1000.0)
        a.run_check()
        c = a.status()["check"]
        self.assertFalse(c["solo_active"])
        self.assertEqual(c["fee_source"], "pool")
        self.assertIsNotNone(c["solo"])

    def test_geen_nodestatus_geeft_een_opmerking(self):
        a = self.solo()
        st = a.status()
        self.assertTrue(st["node_stale"])
        self.assertTrue(any("data/node" in n for n in st["notes"]))
        self.node_reports()
        self.clock.add(server.NODE_STATUS_STALE_S + 1)
        self.assertTrue(a.status()["node_stale"])

    def test_waarschuwing_einde_ondersteuning(self):
        a = self.solo()
        self.node_reports(eos_warn=True, eos_days_left=9.5)
        self.assertTrue(any("stopt over ongeveer 10 dagen" in n for n in a.status()["notes"]))

    def test_liegend_nodebestand_wordt_gefilterd(self):
        a = self.solo()
        self.node_reports(state="<script>", reason="x" * 9000, height=-5, peers="veel", template_s=1e99,
                          blocks=[{"height": 9, "hash": "<b>", "status": "<i>"}, {"height": "x"}, 5],
                          explorer={"ok": "ja", "note": 7}, log=["ok", 5, "y" * 5000], extra={"a": 1},
                          node_version="<img src=x>" * 20)
        n = a.status()["node"]
        self.assertEqual(n["state"], "ONBEKEND")
        self.assertEqual(len(n["reason"]), 400)
        self.assertIsNone(n["height"])
        self.assertIsNone(n["peers"])
        self.assertIsNone(n["template_s"])
        self.assertEqual(n["blocks"], [{"height": 9, "hash": None, "status": "ingediend", "ts": 0, "conf": None}])
        self.assertEqual(n["explorer"], {"ok": None, "height": None, "ts": 0, "note": ""})
        self.assertEqual([len(x) for x in n["log"]], [2, 300])
        self.assertNotIn("extra", n)
        self.assertEqual(len(n["node_version"]), 80)


class Moeilijkheid(Basis):
    def test_wordt_opgehaald_en_getoond(self):
        a = self.started()
        self.assertTrue(a.network_tick())
        st = a.status()
        self.assertEqual(st["network"]["hashes_per_block"], 75_000_000.0)
        self.assertEqual(st["network"]["ts"], self.clock())
        self.assertEqual(st["network_error"], "")
        # Met de moeilijkheid erbij komt ook de geschiedenis van de explorer.
        height, scale = self.net.history_args
        self.assertEqual(height, 3321)
        self.assertAlmostEqual(scale, 8192.0)
        hist = a.history_json()
        self.assertGreater(len(hist["net"]), 10)
        self.assertTrue(all(len(r) == 3 for r in hist["net"]))

    def test_geschiedenis_hooguit_elk_uur(self):
        a = self.started()
        a.network_tick()
        self.clock.add(600)
        a.network_tick()
        self.assertEqual(self.net.calls.count("difficulty_history"), 1)
        self.clock.add(3600)
        a.network_tick()
        self.assertEqual(self.net.calls.count("difficulty_history"), 2)

    def test_explorer_kapot(self):
        a = self.started()
        self.net.fail.add("network")
        self.assertFalse(a.network_tick())
        st = a.status()
        self.assertIsNone(st["network"])
        self.assertIn("Explorer niet bruikbaar", st["network_error"])
        self.assertEqual(a.next_network, self.clock() + server.NETWORK_RETRY_S)
        self.assertNotIn("difficulty_history", self.net.calls)

    def test_zonder_moeilijkheid_geen_geschiedenis(self):
        a = self.started()
        self.net.per_block = None
        self.assertTrue(a.network_tick())
        self.assertNotIn("difficulty_history", self.net.calls)
        self.assertEqual(a.history_json()["net"], [])

    def test_kapotte_geschiedenis_laat_de_rest_heel(self):
        a = self.started()
        self.net.fail.add("difficulty_history")
        self.assertTrue(a.network_tick())
        self.assertEqual(a.history_json()["net"], [])
        self.assertIsNotNone(a.status()["network"])

    def test_solo_kans_meteen_met_de_huidige_moeilijkheid(self):
        self.addr = helpers.orchard_address()
        a = self.app()
        self.assertTrue(a.update_settings({"address": self.addr, "mode": "solo"})[0])
        a.start()
        self.miner_reports(3700.0)
        a.observe()
        self.assertIsNone(a.status()["solo_live"])             # nog geen moeilijkheid bekend
        a.network_tick()
        so = a.status()["solo_live"]
        self.assertAlmostEqual(so["days_per_block"], 75_000_000.0 / 3700.0 / 86400)
        # In de pool-stand geen solo-kans.
        a.update_settings({"mode": "pool"})
        self.assertIsNone(a.status()["solo_live"])


def worker(name, h1=None, last=None, connected=True, hs=None):
    return {"name": name, "connected": connected, "hashrate": hs if hs is not None else h1,
            "hashrate_1h": h1, "last_share": last, "shares_1h": 10 if last else None}


class Apparaten(Basis):
    """Het vak 'Jouw apparaten': deze Umbrel uit de eigen meting, de rest van de pool."""

    def mac(self, **over):
        w = worker("mac", 2400.0, self.clock() - 40)
        w.update(over)
        return w

    def test_mac_naast_de_umbrel_in_de_pool_stand(self):
        a = self.started()
        self.miner_reports(3250.0)
        # De pool kent ook 'umbrel' zelf (pool-stand): die mag er niet dubbel in.
        self.net.workers = [worker(control.WORKER_NAME, 3100.0, self.clock() - 20), self.mac()]
        self.assertTrue(a.devices_tick())
        v = a.status()["devices"]
        self.assertTrue(v["available"])
        self.assertEqual(v["this"], {"name": "umbrel", "running": True, "hashrate": 3250.0, "via": "pool"})
        self.assertEqual([w["name"] for w in v["others"]], ["mac"])
        self.assertIs(v["others"][0]["active"], True)
        self.assertEqual(v["total_hs"], 3250.0 + 2400.0)
        self.assertEqual(v["ts"], self.clock())
        self.assertIs(v["fresh"], True)
        self.assertEqual(v["error"], "")
        # De lijst staat niet ook nog in het poolsaldo van de uurcontrole.
        a.run_check()
        self.assertNotIn("worker_list", a.status()["pool_account"])

    def test_solo_umbrel_uit_de_eigen_meting_ook_als_de_pool_nul_zegt(self):
        self.addr = helpers.orchard_address()
        a = self.app()
        self.assertTrue(a.update_settings({"address": self.addr, "mode": "solo"})[0])
        a.start()
        self.node_reports("KLAAR")
        self.miner_reports(3250.0, pool=control.SOLO_BRIDGE)
        # In de solo-stand ziet de pool de Umbrel niet meer: oude cijfers, hashrate 0.
        self.net.workers = [worker(control.WORKER_NAME, 156.0, self.clock() - 1800, connected=False, hs=0.0),
                            self.mac()]
        a.devices_tick()
        v = a.status()["devices"]
        self.assertEqual(v["this"]["hashrate"], 3250.0)
        self.assertEqual(v["this"]["via"], "solo")
        self.assertEqual([w["name"] for w in v["others"]], ["mac"])
        self.assertEqual(v["total_hs"], 3250.0 + 2400.0)

    def test_stilstaand_apparaat_telt_niet_mee(self):
        a = self.started()
        self.miner_reports(1000.0)
        self.net.workers = [self.mac(last_share=self.clock() - 3 * H, connected=False),
                            worker("laptop", 800.0, self.clock() - 30)]
        a.devices_tick()
        v = a.status()["devices"]
        # Wie mint komt eerst; de rest erachter, niet in het totaal.
        self.assertEqual([(w["name"], w["active"]) for w in v["others"]], [("laptop", True), ("mac", False)])
        self.assertEqual(v["total_hs"], 1000.0 + 800.0)

    def test_net_verbonden_zonder_share_telt_als_actief(self):
        a = self.started()
        self.net.workers = [worker("mac", None, None, connected=True)]
        a.devices_tick()
        v = a.status()["devices"]
        self.assertIs(v["others"][0]["active"], True)
        self.assertIsNone(v["total_hs"])                 # de Umbrel meldt nog niets, de Mac nog geen cijfers

    def test_umbrel_gestopt_mac_mint_door(self):
        a = self.app()
        self.assertTrue(a.update_settings({"address": self.addr})[0])
        self.miner_reports(0.0, state="GESTOPT")
        self.net.workers = [self.mac()]
        a.devices_tick()
        v = a.status()["devices"]
        self.assertEqual(v["this"], {"name": "umbrel", "running": False, "hashrate": None, "via": ""})
        self.assertEqual(v["total_hs"], 2400.0)

    def test_gepauzeerde_umbrel_telt_niet_mee(self):
        a = self.started()
        self.miner_reports(3250.0)                      # de miner meldt nog even 'draait'
        a.stop()
        self.net.workers = [self.mac()]
        a.devices_tick()
        v = a.status()["devices"]
        self.assertIs(v["this"]["running"], False)
        self.assertEqual(v["total_hs"], 2400.0)

    def test_pool_kapot_umbrel_blijft_zichtbaar(self):
        a = self.started()
        self.miner_reports(3250.0)
        self.net.fail.add("pool_miner")
        self.assertFalse(a.devices_tick())
        v = a.status()["devices"]
        self.assertEqual(v["this"]["hashrate"], 3250.0)
        self.assertEqual(v["others"], [])
        self.assertIn("geen antwoord", v["error"])
        self.assertEqual(a.next_devices, self.clock() + server.DEVICES_RETRY_S)
        # Adres nog onbekend bij de pool: een gewone uitleg.
        self.net.status = 404
        a.devices_tick()
        self.assertIn("kent dit adres nog niet", a.status()["devices"]["error"])

    def test_oude_cijfers_worden_niet_als_actueel_getoond(self):
        a = self.started()
        self.net.workers = [self.mac()]
        a.devices_tick()
        self.net.fail.add("pool_miner")
        self.clock.add(server.DEVICES_STALE_S + 60)
        a.devices_tick()
        v = a.status()["devices"]
        self.assertIs(v["fresh"], False)
        self.assertIs(v["others"][0]["active"], False)
        self.assertIsNone(v["total_hs"])

    def test_elke_vijf_minuten_en_meteen_na_een_nieuw_adres(self):
        a = self.started()
        a.devices_tick()
        self.assertEqual(a.next_devices, self.clock() + server.DEVICES_EVERY_S)
        self.net.workers = [self.mac()]
        a.update_settings({"address": helpers.fake_address(seed=9)})
        self.assertLessEqual(a.next_devices, self.clock())
        # De cijfers van het vorige adres worden niet meer getoond.
        self.assertEqual(a.status()["devices"]["others"], [])
        self.assertIsNone(a.status()["devices"]["ts"])
        a.update_settings({"threads": 3})               # geen nieuw adres: geen extra vraag
        a.devices_tick()
        self.assertEqual(a.next_devices, self.clock() + server.DEVICES_EVERY_S)
        a.update_settings({"threads": 4})
        self.assertEqual(a.next_devices, self.clock() + server.DEVICES_EVERY_S)

    def test_niets_vragen_bij_een_andere_pool_of_zonder_adres(self):
        a = self.app()
        self.assertFalse(a.devices_tick())                # nog geen adres
        self.assertNotIn("pool_miner", self.net.calls)
        self.assertFalse(a.status()["devices"]["available"])
        a.update_settings({"address": self.addr, "pool": "zmr.example.net:4444"})
        self.assertFalse(a.devices_tick())
        self.assertNotIn("pool_miner", self.net.calls)
        v = a.status()["devices"]
        self.assertFalse(v["available"])
        self.assertEqual(v["others"], [])

    def test_lus_vraagt_de_pool_op_tijd(self):
        a = self.started()
        self.net.workers = [self.mac()]
        stop = threading.Event()
        calls = []
        orig = a.devices_tick
        def tick():
            calls.append(self.clock())
            stop.set()
            return orig()
        a.devices_tick = tick
        self.clock.add(server.FIRST_DEVICES_AFTER_S)
        a.loop(stop)
        self.assertEqual(len(calls), 1)
        self.assertEqual(a.status()["devices"]["others"][0]["name"], "mac")


class Kernen(unittest.TestCase):
    def sys(self, tmp, layout):
        for cpu, (pkg, core) in enumerate(layout):
            d = os.path.join(tmp, f"cpu{cpu}", "topology")
            os.makedirs(d)
            for name, value in (("physical_package_id", pkg), ("core_id", core)):
                with open(os.path.join(d, name), "w") as f:
                    f.write(f"{value}\n")

    def test_zes_kernen_twaalf_threads(self):
        # Zoals de Ryzen 5 7430U: cpu0 en cpu6 delen kern 0, enzovoort.
        with tempfile.TemporaryDirectory() as tmp:
            self.sys(tmp, [(0, c % 6) for c in range(12)])
            self.assertEqual(server.cpu_layout(tmp, n=12), (12, 6))

    def test_onleesbaar_telt_elke_processor_als_kern(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(server.cpu_layout(tmp, n=8), (8, 8))
            self.sys(tmp, [(0, 0), (0, "")])
            self.assertEqual(server.cpu_layout(tmp, n=2), (2, 2))

    def test_altijd_minstens_een(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in (0, None, -3):
                with self.subTest(n=n):
                    cpus, cores = server.cpu_layout(tmp, n=n)
                    self.assertGreaterEqual(cores, 1)
                    self.assertGreaterEqual(cpus, cores)


class GrafiekVanDeHashrate(Basis):
    def test_kernen_in_de_status(self):
        st = self.app().status()
        self.assertGreaterEqual(st["cores"], 1)
        self.assertGreaterEqual(st["cpus"], st["cores"])

    def test_punten_bij_draaien_stoppen_en_onbekend(self):
        a = self.started()
        a.observe()                                             # nog geen status: een gat
        self.clock.add(300)
        self.miner_reports(3700.0)
        a.observe()
        self.clock.add(300)
        self.miner_reports(3700.0, state="GESTOPT")
        a.observe()
        self.assertEqual([r[1] for r in a.history.hs], [None, 3700.0, 0.0])

    def test_blijft_bewaard_na_een_herstart(self):
        a = self.started()
        self.miner_reports(3700.0)
        a.observe()
        self.assertEqual(len(self.app().history.hs), 1)
        with open(os.path.join(self.dirs["state"], "history.json"), "w") as f:
            f.write("{kapot")
        self.assertEqual(self.app().history.hs, [])


class Web(Basis):
    def serve(self, a, gateways=("10.21.0.1",), testmode=False):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(a, lambda: set(gateways), testmode))
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return httpd.server_address[1]

    def call(self, port, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        h = dict(headers or {})
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r, raw

    OK = {"X-ZMR-Dashboard": "1", "Content-Type": "application/json"}

    def test_route_voor_de_grafiekjes(self):
        a = self.started()
        self.miner_reports(3700.0)
        a.observe()
        a.network_tick()
        port = self.serve(a)
        r, raw = self.call(port, "GET", "/api/history")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        d = json.loads(raw)
        self.assertEqual(d["hs"], [[int(self.clock()), 3700.0]])
        self.assertGreater(len(d["net"]), 10)
        self.assertEqual(set(d), {"now", "hs", "net"})


    def test_dashboard_antwoordt_in_het_nederlands(self):
        port = self.serve(self.app())
        r, raw = self.call(port, "GET", "/")
        self.assertEqual(r.status, 200)
        html = raw.decode()
        self.assertIn('<html lang="nl">', html)
        for word in ("Zecnero Miner", "schatting", "Winstbewaker", "Uitbetaaladres", "Eén ontwikkelaar",
                     "Dunne markt", "Nieuwe munt", "audit", "seed", "Krakpot", "15 tot 25 watt",
                     "Hashrate 10 s", "Hashrate 60 s", "Hashrate 15 min", "Pool-saldo", "CPU-temperatuur", "Beste share ooit",
                     "ntfy", "Stroomprijs", "Threads"):
            self.assertIn(word, html, word)
        self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        for path in ("/static/app.js", "/static/app.css", "/static/icon.svg", "/healthz", "/api/status"):
            self.assertEqual(self.call(port, "GET", path)[0].status, 200, path)
        self.assertEqual(self.call(port, "GET", "/static/../server.py")[0].status, 404)
        self.assertEqual(self.call(port, "GET", "/state/settings.json")[0].status, 404)

    def test_pagina_gebruikt_geen_innerhtml_en_niets_van_buiten(self):
        with open(os.path.join(helpers.APP, "static", "app.js")) as f:
            js = f.read()
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "http://", "https://"):
            self.assertNotIn(bad, js, bad)
        with open(os.path.join(helpers.APP, "static", "dashboard.html")) as f:
            html = f.read()
        for bad in ("http://", "https://", "<script>", "onclick=", "style="):
            self.assertNotIn(bad, html, bad)

    def test_status_via_het_web(self):
        port = self.serve(self.app())
        r, raw = self.call(port, "GET", "/api/status")
        st = json.loads(raw)
        self.assertEqual(st["state"], "GESTOPT")
        self.assertEqual(st["app_version"], server.APP_VERSION)

    def test_start_zonder_adres_geeft_400(self):
        port = self.serve(self.app())
        r, raw = self.call(port, "POST", "/api/start", {}, self.OK)
        self.assertEqual(r.status, 400)
        self.assertFalse(json.loads(raw)["ok"])
        self.assertFalse(self.desired()["run"])

    def test_instellen_starten_en_stoppen_via_het_web(self):
        a = self.app()
        port = self.serve(a)
        r, raw = self.call(port, "POST", "/api/settings", {"address": self.addr, "threads": "3"}, self.OK)
        self.assertEqual(r.status, 200, raw)
        r, raw = self.call(port, "POST", "/api/settings", {"threads": 13}, self.OK)
        self.assertEqual(r.status, 400)
        self.assertIn("threads", json.loads(raw)["errors"])
        r, _ = self.call(port, "POST", "/api/start", {}, self.OK)
        self.assertEqual(r.status, 200)
        self.assertTrue(self.desired()["run"])
        self.assertEqual(self.desired()["threads"], 3)
        r, _ = self.call(port, "POST", "/api/stop", {}, self.OK)
        self.assertEqual(r.status, 200)
        self.assertFalse(self.desired()["run"])

    def test_knoppen_zonder_eigen_kopregel_worden_geweigerd(self):
        a = self.started()
        port = self.serve(a)
        r, _ = self.call(port, "POST", "/api/stop", {}, {"Content-Type": "application/json"})
        self.assertEqual(r.status, 403)
        r, _ = self.call(port, "POST", "/api/stop", b"x=1",
                         {"X-ZMR-Dashboard": "1", "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status, 415)
        r, _ = self.call(port, "POST", "/api/stop", b"{kapot", self.OK)
        self.assertEqual(r.status, 400)
        r, _ = self.call(port, "POST", "/api/settings", b"[" + b"1," * 20000 + b"1]", self.OK)
        self.assertEqual(r.status, 413)
        r, _ = self.call(port, "POST", "/api/bestaat-niet", {}, self.OK)
        self.assertEqual(r.status, 404)
        self.assertTrue(a.armed)
        self.assertTrue(self.desired()["run"])

    def test_wie_mag_op_de_knoppen_drukken(self):
        gw = {"10.21.0.1"}
        self.assertTrue(server.client_allowed("10.21.0.1", gw))
        self.assertTrue(server.client_allowed("::ffff:10.21.0.1", gw))
        self.assertTrue(server.client_allowed("127.0.0.1", gw))
        for other in ("10.21.0.5", "192.168.1.20", "8.8.8.8", "", None, "::ffff:10.21.0.7"):
            self.assertFalse(server.client_allowed(other, gw), other)
        self.assertFalse(server.client_allowed("10.21.0.1", set()))

    def test_gateway_uit_de_routetabel(self):
        path = os.path.join(self.tmp.name, "route")
        with open(path, "w") as f:
            f.write("Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
                    "eth0\t00000000\t0100150A\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
                    "eth0\t0000150A\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n")
        self.assertEqual(server.default_gateways(path), {"10.21.0.1"})
        self.assertEqual(server.default_gateways(os.path.join(self.tmp.name, "bestaat-niet")), set())

    def test_cpu_temperatuur(self):
        base = os.path.join(self.tmp.name, "hwmon")
        for i, (name, value) in enumerate((("nvme", "38850"), ("k10temp", "47375"))):
            d = os.path.join(base, f"hwmon{i}")
            os.makedirs(d)
            with open(os.path.join(d, "name"), "w") as f:
                f.write(name + "\n")
            with open(os.path.join(d, "temp1_input"), "w") as f:
                f.write(value + "\n")
        self.assertEqual(server.cpu_temp(base), 47.4)
        self.assertIsNone(server.cpu_temp(os.path.join(self.tmp.name, "niks")))


if __name__ == "__main__":
    unittest.main()
