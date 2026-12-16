"""Bronnen: opgeslagen echte antwoorden (15-12-2026) en kapotte antwoorden."""

import copy
import unittest

import helpers
import sources
from sources import SourceError

# Antwoorden die nooit iets bruikbaars mogen opleveren, voor elke bron.
JUNK = [None, True, 0, 3.5, "", "<!doctype html><html>404</html>", [], {}, [1, 2, 3],
        {"error": "no such endpoint; see /api"}, {"hashrate": None}, {"config": []},
        [{"ticker_id": "BTC_USDT"}], [None, "x", 5]]


class Explorer(unittest.TestCase):
    def setUp(self):
        self.raw = helpers.fixture("explorer_stats.json")

    def test_echt_antwoord(self):
        n = sources.parse_explorer_stats(self.raw, now=self.raw["tip_time"] + 60)
        self.assertAlmostEqual(n["net_hs"], 47361983.58733531)
        self.assertAlmostEqual(n["block_time_s"], 8005 / 120)     # werkelijk, niet de 75 s van het doel
        self.assertEqual(n["height"], 3321)
        self.assertEqual(n["window_blocks"], 120)

    def test_kapot(self):
        for junk in JUNK:
            with self.subTest(junk=junk), self.assertRaises(SourceError):
                sources.parse_explorer_stats(junk)

    def test_afwijkingen(self):
        def changed(path, value):
            d = copy.deepcopy(self.raw)
            cur = d
            for k in path[:-1]:
                cur = cur[k]
            if value is KeyError:
                del cur[path[-1]]
            else:
                cur[path[-1]] = value
            return d

        cases = [
            (("network",), "testnet"), (("network",), KeyError),
            (("hashrate", "hashes_per_second"), 0), (("hashrate", "hashes_per_second"), -1),
            (("hashrate", "hashes_per_second"), "veel"), (("hashrate", "hashes_per_second"), None),
            (("hashrate", "hashes_per_second"), float("nan")), (("hashrate", "hashes_per_second"), float("inf")),
            (("hashrate", "hashes_per_second"), KeyError), (("hashrate", "hashes_per_second"), True),
            (("hashrate", "window_blocks"), 0), (("hashrate", "window_blocks"), 3),
            (("hashrate", "window_seconds"), 0), (("hashrate", "window_seconds"), -10),
            (("hashrate", "window_seconds"), 10), (("hashrate", "window_seconds"), 10 ** 9),
            (("hashrate",), []), (("hashrate",), "47 MH/s"),
        ]
        for path, value in cases:
            with self.subTest(path=path, value=value), self.assertRaises(SourceError):
                sources.parse_explorer_stats(changed(path, value))

    def test_explorer_die_achterloopt(self):
        with self.assertRaises(SourceError) as cm:
            sources.parse_explorer_stats(self.raw, now=self.raw["tip_time"] + 4 * 3600)
        self.assertIn("achter", str(cm.exception))

    def test_getallen_als_tekst_zijn_goed(self):
        d = copy.deepcopy(self.raw)
        d["hashrate"]["hashes_per_second"] = "47361983.5"
        self.assertAlmostEqual(sources.parse_explorer_stats(d)["net_hs"], 47361983.5)


class Moeilijkheid(unittest.TestCase):
    def setUp(self):
        self.raw = helpers.fixture("explorer_stats.json")

    def test_uit_het_echte_antwoord(self):
        n = sources.parse_explorer_stats(self.raw, now=self.raw["tip_time"] + 60)
        self.assertAlmostEqual(n["difficulty"], 417584.3177365645)
        self.assertAlmostEqual(n["hashes_per_block"], 3420857255.6653466)

    def test_ontbrekend_of_kapot_is_geen_fout(self):
        # De winstbewaker hangt van deze bron af: een vreemde moeilijkheid mag hem niet stilleggen.
        for bad in (None, "x", [], {}, {"value": "abc"}, {"value": -1, "expected_hashes_per_block": 0},
                    {"value": float("inf"), "expected_hashes_per_block": True}, {"value": 1e40}):
            with self.subTest(bad=bad):
                raw = copy.deepcopy(self.raw)
                raw["difficulty"] = bad
                n = sources.parse_explorer_stats(raw)
                self.assertIsNone(n["hashes_per_block"])
                self.assertAlmostEqual(n["net_hs"], 47361983.58733531)
        raw = copy.deepcopy(self.raw)
        del raw["difficulty"]
        self.assertIsNone(sources.parse_explorer_stats(raw)["difficulty"])

    def test_geschiedenis(self):
        raw = helpers.fixture("explorer_difficulty_history.json")
        scale = 3420857255.6653466 / 417584.3177365645
        rows = sources.parse_difficulty_history(raw, scale)
        self.assertEqual(len(rows), len(raw["points"]))
        self.assertEqual(rows[0][2], None)                      # het eerste punt heeft geen hashrate
        last = raw["points"][-1]
        self.assertEqual(rows[-1][0], last["time"])
        self.assertAlmostEqual(rows[-1][1], last["difficulty"] * scale)
        self.assertAlmostEqual(rows[-1][2], last["hashes_per_second"])
        self.assertEqual([r[0] for r in rows], sorted(r[0] for r in rows))

    def test_kapotte_geschiedenis(self):
        for junk in JUNK + [{"points": []}, {"points": [{"time": 5}]}, {"points": "x"},
                            {"points": [{"time": 1, "difficulty": -3}]}]:
            with self.subTest(junk=junk), self.assertRaises(SourceError):
                sources.parse_difficulty_history(junk, 8192.0)
        raw = helpers.fixture("explorer_difficulty_history.json")
        for scale in (None, 0, -1, float("nan"), "8192"):
            with self.subTest(scale=scale), self.assertRaises(SourceError):
                sources.parse_difficulty_history(raw, scale)
        # Rommel tussen goede punten wordt overgeslagen, niet doorgegeven.
        raw = {"points": [{"time": 10, "difficulty": 2.0}, "x", {"time": 5, "difficulty": 3.0},
                          {"time": 20, "difficulty": 4.0, "hashes_per_second": "veel"}]}
        self.assertEqual(sources.parse_difficulty_history(raw, 10.0), [[10, 20.0, None], [20, 40.0, None]])

    def test_adres_van_de_geschiedenis(self):
        url = sources.difficulty_history_url(9000)
        self.assertTrue(url.startswith("https://explorer.zecnero.org/api/v1/difficulty/history?"))
        self.assertIn("from=936&to=9000&step=48&window=48", url)
        self.assertIn("from=0&", sources.difficulty_history_url(100))


class Pool(unittest.TestCase):
    def test_echte_statistieken(self):
        p = sources.parse_pool_stats(helpers.fixture("pool_stats.json"))
        self.assertEqual(p["fee_pct"], 1.0)
        self.assertEqual(p["min_payout_zmr"], 0.5)
        self.assertEqual(p["net_hs"], 47361983)
        self.assertEqual(p["algorithm"], "rx/zecnero2")
        self.assertIs(p["stale"], False)

    def test_kapotte_statistieken(self):
        for junk in JUNK:
            with self.subTest(junk=junk), self.assertRaises(SourceError):
                sources.parse_pool_stats(junk)
        raw = helpers.fixture("pool_stats.json")
        for fee in (None, "gratis", -1, 250, float("nan")):
            d = copy.deepcopy(raw)
            d["config"]["fee"] = fee
            with self.subTest(fee=fee), self.assertRaises(SourceError):
                sources.parse_pool_stats(d)
        d = copy.deepcopy(raw)
        d["config"]["network"] = "Testnet"
        with self.assertRaises(SourceError):
            sources.parse_pool_stats(d)

    def test_ontbrekende_bijzaken_zijn_geen_fout(self):
        d = helpers.fixture("pool_stats.json")
        del d["network"], d["pool"], d["node"]
        p = sources.parse_pool_stats(d)
        self.assertEqual(p["fee_pct"], 1.0)
        self.assertIsNone(p["net_hs"])

    def test_echt_saldo(self):
        a = sources.parse_pool_miner(helpers.fixture("pool_miner.json"))
        self.assertAlmostEqual(a["balance_zmr"], 0.49464457)
        self.assertAlmostEqual(a["immature_zmr"], 3.30974753)
        self.assertAlmostEqual(a["paid_zmr"], 133.67521285)
        self.assertEqual(a["in_flight_zmr"], 0.0)
        self.assertEqual(a["workers"], 2)

    def test_apparaten_uit_het_echte_antwoord(self):
        a = sources.parse_pool_miner(helpers.fixture("pool_miner.json"))
        self.assertEqual([w["name"] for w in a["worker_list"]], ["rig01", "rig02"])
        rig = a["worker_list"][0]
        self.assertEqual(rig["hashrate"], 15142.0)
        self.assertEqual(rig["hashrate_1h"], 12752.0)
        self.assertEqual(rig["last_share"], 1797299410.0)
        self.assertEqual(rig["shares_1h"], 123)
        self.assertIs(rig["connected"], True)             # staat ook in 'connected'

    def test_apparaatnamen_van_buiten_streng_gecontroleerd(self):
        bad = ["", "a" * 33, "<img src=x onerror=alert(1)>", "mac pro", "mäc", "x\n", "../x/y", None, 5, ["mac"]]
        workers = [{"name": n, "hashrate": 1, "hashrate_1h": 1, "last_share": 1} for n in bad]
        workers.append({"name": "mac", "hashrate": float("nan"), "hashrate_1h": -5, "last_share": "veel",
                        "shares_1h": 1e12})
        workers.append({"name": "mac", "hashrate": 99})        # dubbel: de eerste telt
        workers.append("geen apparaat")
        out = sources.parse_pool_workers(workers)
        self.assertEqual(out, [{"name": "mac", "connected": False, "hashrate": None, "hashrate_1h": None,
                                "last_share": None, "shares_1h": None}])
        self.assertEqual(sources.parse_pool_workers([{"name": "a" * 32}])[0]["name"], "a" * 32)
        self.assertEqual(sources.parse_pool_workers([{"name": "Mac_2.thuis-1"}])[0]["name"], "Mac_2.thuis-1")

    def test_hooguit_twintig_apparaten(self):
        workers = [{"name": f"rig{i}", "hashrate_1h": i} for i in range(100)]
        connected = [{"worker": f"extra{i}"} for i in range(100)]
        self.assertEqual(len(sources.parse_pool_workers(workers, connected)), sources.MAX_WORKERS)
        self.assertEqual(len(sources.parse_pool_workers([], connected)), sources.MAX_WORKERS)

    def test_verbonden_zonder_share_en_ander_adres(self):
        connected = [{"worker": "mac", "address": "nu1a"}, {"worker": "vreemd", "address": "nu1b"},
                     {"worker": "<b>"}, "x", {"worker": 7}]
        out = sources.parse_pool_workers(None, connected, "nu1a")
        self.assertEqual([w["name"] for w in out], ["mac"])
        self.assertIs(out[0]["connected"], True)
        self.assertIsNone(out[0]["hashrate_1h"])
        self.assertIsNone(out[0]["last_share"])

    def test_kapotte_apparatenlijst_laat_het_saldo_heel(self):
        for workers, connected in (("kapot", {"x": 1}), ([None, 3, []], None), ({"name": "mac"}, "mac")):
            with self.subTest(workers=workers):
                d = helpers.fixture("pool_miner.json")
                d["miner"]["workers"], d["connected"] = workers, connected
                a = sources.parse_pool_miner(d)
                self.assertEqual(a["worker_list"], [])
                self.assertAlmostEqual(a["balance_zmr"], 0.49464457)

    def test_kapot_saldo(self):
        for junk in JUNK + [{"miner": None}, {"miner": {"balance": "veel"}},
                            {"miner": {"balance": -5, "immature": 0, "paid": 0, "in_flight": 0}},
                            {"error": "nu1test is not a Zecnero Mainnet address"}]:
            with self.subTest(junk=junk), self.assertRaises(SourceError):
                sources.parse_pool_miner(junk)


class NoirTrade(unittest.TestCase):
    def setUp(self):
        self.raw = helpers.fixture("noirtrade_tickers.json")

    def test_echt_antwoord(self):
        t = sources.parse_noirtrade_tickers(self.raw)
        self.assertEqual(t["last"], 1.5)
        self.assertEqual(t["bid"], 1.2)
        self.assertEqual(t["ask"], 1.5)
        self.assertAlmostEqual(t["volume_usdt"], 608.194884000001)
        self.assertAlmostEqual(t["volume_zmr"], 554.2028660000001)

    def test_kapot(self):
        for junk in JUNK:
            with self.subTest(junk=junk), self.assertRaises(SourceError):
                sources.parse_noirtrade_tickers(junk)

    def test_paar_ontbreekt(self):
        raw = [t for t in self.raw if t["ticker_id"] != "ZMR_USDT"]
        with self.assertRaises(SourceError) as cm:
            sources.parse_noirtrade_tickers(raw)
        self.assertIn("ZMR_USDT", str(cm.exception))

    def test_onbruikbare_prijs(self):
        for price in ("0", "-1", "nan", "inf", "1e400", "", "duur", None, 0, 10 ** 7, True, [1.5]):
            raw = copy.deepcopy(self.raw)
            for t in raw:
                if t["ticker_id"] == "ZMR_USDT":
                    t["last_price"] = price
            with self.subTest(price=price), self.assertRaises(SourceError):
                sources.parse_noirtrade_tickers(raw)

    def test_ontbrekend_volume_of_bod_is_geen_fout(self):
        raw = copy.deepcopy(self.raw)
        for t in raw:
            if t["ticker_id"] == "ZMR_USDT":
                del t["target_volume"], t["bid"]
                t["ask"] = "kapot"
        t = sources.parse_noirtrade_tickers(raw)
        self.assertEqual(t["last"], 1.5)
        self.assertIsNone(t["volume_usdt"])
        self.assertIsNone(t["bid"])
        self.assertIsNone(t["ask"])

    def test_lijst_met_rommel_ertussen(self):
        raw = [None, 5, "x", {"ticker_id": 7}] + self.raw
        self.assertEqual(sources.parse_noirtrade_tickers(raw)["last"], 1.5)


class Miner(unittest.TestCase):
    def test_voorbeeld(self):
        s = sources.parse_xmrig_summary(helpers.fixture("xmrig_summary.json"))
        self.assertEqual(s["hashrate"], [2012.4, 1998.7, 2003.1])
        self.assertEqual(s["shares_good"], 41)
        self.assertEqual(s["shares_total"], 42)
        self.assertEqual(s["best_diff"], 9000000)
        self.assertEqual(s["pool"], "stratum.zecnero.org:3334")
        self.assertEqual(s["version"], "6.26.0-zmr")
        self.assertEqual(s["hugepages"], [0, 1168])
        self.assertEqual(sources.best_hashrate(s), 2003.1)

    def test_net_gestart_nog_geen_gemiddelden(self):
        d = helpers.fixture("xmrig_summary.json")
        d["hashrate"]["total"] = [1890.5, None, None]
        s = sources.parse_xmrig_summary(d)
        self.assertEqual(s["hashrate"], [1890.5, None, None])
        self.assertEqual(sources.best_hashrate(s), 1890.5)

    def test_een_liegende_miner_krijgt_geen_rommel_op_het_scherm(self):
        d = {
            "hashrate": {"total": ["<script>", -5, 1e99, 4, 5]},
            "results": {"shares_good": "veel", "shares_total": -1},
            "connection": {"pool": "x" * 5000, "uptime": "lang", "failures": None},
            "version": ["6"], "algo": 5, "paused": "nee", "hugepages": "ja", "uptime": float("inf"),
        }
        s = sources.parse_xmrig_summary(d)
        self.assertEqual(s["hashrate"], [None, None, None])
        self.assertIsNone(s["shares_good"])
        self.assertIsNone(s["shares_total"])
        self.assertEqual(len(s["pool"]), 120)
        self.assertIsNone(s["version"])
        self.assertIsNone(s["uptime_s"])
        self.assertIsNone(sources.best_hashrate(s))

    def test_beste_share(self):
        for best, want in (([0] * 10, None), ([5, 9, 7], 9), ([], None), ("veel", None), (None, None),
                           (["<b>", -4, None, 1e99, True, 12], 12), ([1] * 10 + [99], 1)):
            with self.subTest(best=best):
                self.assertEqual(sources.parse_xmrig_summary({"results": {"best": best}})["best_diff"], want)
        for bad in ("9", 1.5, -1, True, 10 ** 15):
            with self.subTest(bad=bad):
                self.assertIsNone(sources.sanitize_summary({"best_diff": bad})["best_diff"])

    def test_kapot(self):
        for junk in (None, [], "x", 5):
            with self.subTest(junk=junk), self.assertRaises(SourceError):
                sources.parse_xmrig_summary(junk)
        self.assertEqual(sources.parse_xmrig_summary({})["hashrate"], [None, None, None])

    def test_statusbestand_wordt_opnieuw_gecontroleerd(self):
        good = sources.parse_xmrig_summary(helpers.fixture("xmrig_summary.json"))
        self.assertEqual(sources.sanitize_summary(good), good)
        self.assertIsNone(sources.sanitize_summary("x"))
        bad = sources.sanitize_summary({"hashrate": ["1", {}, float("nan")], "shares_good": 1.5,
                                        "pool": 5, "hugepages": [1, "x"], "extra": "<b>"})
        self.assertEqual(bad["hashrate"], [None, None, None])
        self.assertIsNone(bad["shares_good"])
        self.assertIsNone(bad["pool"])
        self.assertIsNone(bad["hugepages"])
        self.assertNotIn("extra", bad)


class Ophalen(unittest.TestCase):
    def test_alleen_https(self):
        for url in ("http://explorer.zecnero.org/api/stats", "file:///etc/passwd", "ftp://x/y",
                    "http://10.21.0.1:80/", "http://localhost:80/"):
            with self.subTest(url=url), self.assertRaises(SourceError):
                sources.http_get_json(url)

    def test_bron_via_nep_ophaler(self):
        seen = []

        def get(url, **kw):
            seen.append(url)
            return {"explorer": helpers.fixture("explorer_stats.json"),
                    "pool": helpers.fixture("pool_stats.json"),
                    "noirtrade": helpers.fixture("noirtrade_tickers.json")}[
                "explorer" if "explorer" in url else "pool" if "pool." in url else "noirtrade"]

        self.assertEqual(sources.fetch_network(None, get)["height"], 3321)
        self.assertEqual(sources.fetch_pool_stats(get)["fee_pct"], 1.0)
        self.assertEqual(sources.fetch_price(get)["last"], 1.5)
        self.assertEqual(seen, ["https://explorer.zecnero.org/api/stats", "https://pool.zecnero.org/api/stats",
                                "https://noirtrade.com/api/v1/tickers"])

    def test_ntfy_zonder_onderwerp_doet_niets(self):
        self.assertFalse(sources.send_ntfy("", "titel", "tekst"))


if __name__ == "__main__":
    unittest.main()
