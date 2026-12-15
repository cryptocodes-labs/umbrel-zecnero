"""Adrescontrole en de andere velden die bij de miner terechtkomen."""

import unittest

import helpers
import address
import settings as cfg


class Adres(unittest.TestCase):
    def setUp(self):
        self.good = helpers.fake_address()

    def test_geldig_adres(self):
        ok, res = address.validate_address(self.good)
        self.assertTrue(ok, res)
        self.assertEqual(res, self.good)
        self.assertEqual(len(self.good), 107)      # zo lang zijn echte pool-adressen ook
        self.assertTrue(self.good.startswith("nu1"))

    def test_spaties_eromheen_mogen(self):
        self.assertEqual(address.validate_address("  " + self.good + "\n"), (True, self.good))

    def test_een_gewijzigd_teken_wordt_gezien(self):
        for i in (3, 20, 60, 106):
            c = "q" if self.good[i] != "q" else "p"
            bad = self.good[:i] + c + self.good[i + 1:]
            ok, why = address.validate_address(bad)
            self.assertFalse(ok, i)
            self.assertIn("controlesom", why)

    def test_afgekapt_adres(self):
        self.assertFalse(address.validate_address(self.good[:-1])[0])
        self.assertFalse(address.validate_address(self.good[:60])[0])

    def test_verkeerd_netwerk_of_soort(self):
        cases = {
            address.bech32m_encode("nutest", [1] * 98): "testnet",
            "N1JtAbcdefghijkLmnopqrstuvwxyz12xVcg": "transparant",
            address.bech32m_encode("u", [1] * 98): "Zcash",
            "zs1" + "q" * 75: "Zcash",
            "t1" + "a" * 33: "Zcash",
            "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq": "nu1",
        }
        for a, word in cases.items():
            ok, why = address.validate_address(a)
            self.assertFalse(ok, a)
            self.assertIn(word, why)

    def test_hoofdletters_en_vreemde_tekens(self):
        self.assertFalse(address.validate_address(self.good.upper())[0])
        self.assertFalse(address.validate_address(self.good[:10] + "B" + self.good[11:])[0])
        self.assertFalse(address.validate_address(self.good[:10] + "b" + self.good[11:])[0])  # 'b' zit niet in het alfabet
        self.assertFalse(address.validate_address(self.good[:10] + " " + self.good[10:])[0])

    def test_werknaam_hoort_er_niet_bij(self):
        ok, why = address.validate_address(self.good + ".umbrel")
        self.assertFalse(ok)
        self.assertIn("werknaam", why)

    def test_leeg_en_geen_tekst(self):
        for v in ("", "   ", None, 12, [], {}):
            self.assertFalse(address.validate_address(v)[0])

    def test_seed_of_sleutel_wordt_herkend_en_geweigerd(self):
        seed = "abandon ability able about above absent absorb abstract absurd abuse access accident"
        for secret in (seed, seed + " " + seed, "a" * 64, "0123456789ABCDEF" * 4,
                       "secret-extended-key-main1qqqq", "xprv9s21ZrQH143K3QTDL4LXw2F7HEK"):
            ok, why = address.validate_address(secret)
            self.assertFalse(ok)
            self.assertIn("seed", why)
            self.assertTrue(address.looks_like_secret(secret))
        self.assertFalse(address.looks_like_secret(self.good))


class Pool(unittest.TestCase):
    def test_geldig(self):
        self.assertEqual(address.validate_pool("stratum.zecnero.org:3334"), (True, "stratum.zecnero.org:3334"))
        self.assertEqual(address.validate_pool(" Stratum.Zecnero.org:3334 "), (True, "stratum.zecnero.org:3334"))
        self.assertEqual(address.validate_pool("stratum+ssl://zmr.example.net:443"), (True, "zmr.example.net:443"))
        self.assertEqual(address.validate_pool("192.168.1.10:3333"), (True, "192.168.1.10:3333"))

    def test_nooit_een_losse_optie_voor_de_miner(self):
        for bad in ("-o evil:1", "--config=/x:1", "-x:1", "host:1 --donate-level=5", "host", "host:",
                    ":3333", "host:0", "host:70000", "host:33 33", "ho st:3333", "host:3333;id",
                    "host:3333\n-u x", "a..b:1", "$(id):1", "host:abc", "", None, 5, "http://host:80/x"):
            ok, _ = address.validate_pool(bad)
            self.assertFalse(ok, repr(bad))

    def test_vingerafdruk(self):
        fp = address.OFFICIAL_FINGERPRINT
        self.assertEqual(address.validate_fingerprint(fp), (True, fp))
        self.assertEqual(address.validate_fingerprint(fp.upper()), (True, fp))
        colons = ":".join(fp[i:i + 2] for i in range(0, 64, 2))
        self.assertEqual(address.validate_fingerprint(colons), (True, fp))
        self.assertEqual(address.validate_fingerprint(""), (True, ""))
        for bad in (fp[:-1], fp + "0", "g" * 64, "--tls-gen=x", 5):
            self.assertFalse(address.validate_fingerprint(bad)[0], repr(bad))

    def test_ntfy(self):
        self.assertEqual(address.validate_ntfy_topic("mijn-geheime_topic42"), (True, "mijn-geheime_topic42"))
        self.assertEqual(address.validate_ntfy_topic(""), (True, ""))
        for bad in ("kort", "met spatie", "a/b/c/d/e/f", "https://ntfy.sh/x", "x" * 65, "ä" * 10):
            self.assertFalse(address.validate_ntfy_topic(bad)[0], bad)


class Instellingen(unittest.TestCase):
    def test_standaard(self):
        d = cfg.DEFAULTS
        self.assertEqual(d["threads"], 4)
        self.assertEqual(d["watts"], 12.0)
        self.assertEqual(d["kwh_eur"], 0.30)
        self.assertEqual(d["guard_hours"], 6)
        self.assertFalse(d["auto_resume"])
        self.assertEqual(d["pool"], "stratum.zecnero.org:3334")
        self.assertTrue(d["pool_tls"])
        self.assertEqual(d["address"], "")

    def test_threads_1_tot_12(self):
        for n in (1, 4, 8, 12, "6"):
            s, e = cfg.clean({"threads": n})
            self.assertEqual(e, {})
            self.assertEqual(s["threads"], int(n))
        for n in (0, 13, -1, 2.5, "veel", None, True):
            s, e = cfg.clean({"threads": n})
            self.assertIn("threads", e, repr(n))
            self.assertEqual(s["threads"], 4)

    def test_nederlandse_komma(self):
        s, e = cfg.clean({"kwh_eur": "0,32", "watts": "15,5", "eur_usd": "1,0754"})
        self.assertEqual(e, {})
        self.assertAlmostEqual(s["kwh_eur"], 0.32)
        self.assertAlmostEqual(s["watts"], 15.5)
        self.assertAlmostEqual(s["eur_usd"], 1.0754)

    def test_grenzen(self):
        for raw in ({"watts": -1}, {"watts": 5000}, {"kwh_eur": "nan"}, {"eur_usd": 0},
                    {"guard_hours": 0}, {"guard_hours": 1000}, {"manual_price_usd": -2},
                    {"auto_resume": "misschien"}, {"pool_tls": 3}):
            _, e = cfg.clean(raw)
            self.assertTrue(e, raw)

    def test_bij_een_fout_verandert_niets(self):
        base, _ = cfg.clean({"threads": 6})
        s, e = cfg.clean({"threads": 2, "watts": "bla"}, base)
        self.assertTrue(e)
        self.assertEqual(s["threads"], 6)

    def test_onbekende_velden_worden_genegeerd(self):
        s, e = cfg.clean({"seed": "abandon " * 12, "private_key": "x", "api_key": "y"})
        self.assertEqual(e, {})
        self.assertEqual(set(s), set(cfg.DEFAULTS))

    def test_andere_pool_wist_de_officiele_vingerafdruk(self):
        s, e = cfg.clean({"pool": "zmr.example.net:4444"})
        self.assertEqual(e, {})
        self.assertEqual(s["pool_fingerprint"], "")
        s, _ = cfg.clean({"pool_tls": False})
        self.assertEqual(s["pool_fingerprint"], "")



class UnifiedAddress(unittest.TestCase):
    """ZIP 316: F4Jumble en het uitpakken van een unified address, tegen de
    officiële testvectoren van Zcash (zcash-test-vectors)."""

    def setUp(self):
        self.v = helpers.fixture("zip316_vectors.json")

    def test_f4jumble_vectoren(self):
        for normal, jumbled in self.v["f4jumble"]:
            self.assertEqual(address.f4jumble(bytes.fromhex(normal)).hex(), jumbled)
            self.assertEqual(address.f4jumble_inv(bytes.fromhex(jumbled)).hex(), normal)

    def test_unified_address_vectoren(self):
        head = [h.strip() for h in self.v["ua_header"].split(",")]
        self.assertGreaterEqual(len(self.v["ua"]), 5)
        for row in self.v["ua"]:
            r = dict(zip(head, row))
            got = address.ua_receivers(r["unified_addr"], hrp="u")
            want = {}
            for key, tc in (("p2pkh_bytes", 0), ("p2sh_bytes", 1), ("sapling_raw_addr", 2), ("orchard_raw_addr", 3)):
                if r[key]:
                    want[tc] = bytes.fromhex(r[key])
            if r["unknown_typecode"] is not None:
                want[r["unknown_typecode"]] = bytes.fromhex(r["unknown_bytes"])
            self.assertEqual(got, want)
            self.assertEqual(address.ua_encode(want, "u"), r["unified_addr"])

    def test_orchard_adres_mag_solo(self):
        a = helpers.orchard_address()
        self.assertTrue(a.startswith("nu1"))
        self.assertTrue(address.has_orchard_receiver(a))
        self.assertEqual(address.validate_solo_address(a), (True, a))

    def test_adres_zonder_orchard_mag_niet_solo(self):
        r = helpers.fixture("zip316_vectors.json")["ua"][0]
        sapling_only = address.ua_encode({2: bytes.fromhex(r[2])}, "nu")
        self.assertTrue(address.validate_address(sapling_only)[0])
        ok, msg = address.validate_solo_address(sapling_only)
        self.assertFalse(ok)
        self.assertIn("Orchard", msg)
        # Een willekeurig adres met een kloppende controlesom is geen echt unified address.
        self.assertFalse(address.validate_solo_address(helpers.fake_address())[0])

    def test_kapotte_adressen(self):
        a = helpers.orchard_address()
        for bad in (a.upper(), a[:-1] + ("q" if a[-1] != "q" else "p"), helpers.orchard_address("nuregtest"), ""):
            with self.assertRaises(ValueError):
                address.ua_receivers(bad)


if __name__ == "__main__":
    unittest.main()
