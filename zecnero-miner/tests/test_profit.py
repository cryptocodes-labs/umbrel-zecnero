"""Winstberekening met vaste getallen."""

import math
import unittest

import helpers  # noqa: F401
import profit


class Rekensom(unittest.TestCase):
    def test_beloning_is_6_0625(self):
        self.assertAlmostEqual(profit.MINER_REWARD_ZMR, 6.0625, places=10)

    def test_ronde_getallen(self):
        # 1 kH/s op een netwerk van 1 MH/s, blokken om de 75 s, 1% fee:
        # 0,001 x 6,0625 x 1152 x 0,99 = 6,91416 ZMR per dag.
        self.assertAlmostEqual(profit.zmr_per_day(1000, 1_000_000, 75, 1.0), 6.91416, places=9)

    def test_volledige_schatting_met_vaste_getallen(self):
        e = profit.estimate(own_hs=1000, net_hs=1_000_000, block_time_s=75, pool_fee_pct=1.0,
                            price_usd=2.0, watts=12, kwh_eur=0.30, eur_usd=1.08)
        self.assertTrue(e["schatting"])
        self.assertAlmostEqual(e["zmr_day"], 6.91416, places=9)
        self.assertAlmostEqual(e["revenue_usd_day"], 13.82832, places=9)
        self.assertAlmostEqual(e["power_eur_day"], 0.0864, places=9)      # 12 W x 24 h = 0,288 kWh x 0,30
        self.assertAlmostEqual(e["power_usd_day"], 0.093312, places=9)
        self.assertAlmostEqual(e["net_usd_day"], 13.735008, places=9)
        self.assertAlmostEqual(e["net_eur_day"], 13.735008 / 1.08, places=9)
        self.assertAlmostEqual(e["share"], 0.001, places=12)

    def test_cijfers_van_15_december(self):
        # Explorer op 15-12-2026: 47.361.983,59 H/s, 120 blokken in 8005 s.
        # Eigen 2000 H/s, 1% fee:
        # 2000 / 47361983,59 x 6,0625 x (86400 / 66,7083) x 0,99
        zmr = profit.zmr_per_day(2000, 47361983.58733531, 8005 / 120, 1.0)
        self.assertAlmostEqual(zmr, 0.32826, places=4)
        e = profit.estimate(2000, 47361983.58733531, 8005 / 120, 1.0, 1.5, 12, 0.30, 1.08)
        self.assertAlmostEqual(e["revenue_usd_day"], zmr * 1.5, places=12)
        self.assertGreater(e["net_usd_day"], 0)

    def test_sneller_netwerk_geeft_meer_blokken(self):
        slow = profit.zmr_per_day(1000, 1e6, 75, 0)
        fast = profit.zmr_per_day(1000, 1e6, 60, 0)
        self.assertAlmostEqual(fast / slow, 75 / 60, places=12)

    def test_negatief_netto(self):
        e = profit.estimate(100, 50_000_000, 75, 1.0, 0.5, 12, 0.30, 1.08)
        self.assertLess(e["net_usd_day"], 0)

    def test_zonder_prijs_geen_netto(self):
        e = profit.estimate(1000, 1e6, 75, 1.0, None, 12, 0.30, 1.08)
        self.assertIsNone(e["net_usd_day"])
        self.assertIsNone(e["revenue_eur_day"])
        self.assertAlmostEqual(e["zmr_day"], 6.91416, places=9)

    def test_ongeldige_invoer_wordt_geweigerd(self):
        bad = [
            dict(own_hs=1000, net_hs=0), dict(own_hs=1000, net_hs=-5), dict(own_hs=-1, net_hs=1e6),
            dict(own_hs=1000, net_hs=float("nan")), dict(own_hs=1000, net_hs=float("inf")),
            dict(own_hs=1000, net_hs=1e6, block_time_s=0), dict(own_hs=1000, net_hs=1e6, pool_fee_pct=101),
            dict(own_hs=1000, net_hs=1e6, price_usd=0), dict(own_hs=1000, net_hs=1e6, price_usd=-1),
            dict(own_hs=1000, net_hs=1e6, watts=-1), dict(own_hs=1000, net_hs=1e6, eur_usd=0),
            dict(own_hs="1000", net_hs=1e6), dict(own_hs=True, net_hs=1e6),
        ]
        base = dict(own_hs=1000, net_hs=1e6, block_time_s=75, pool_fee_pct=1.0, price_usd=2.0,
                    watts=12, kwh_eur=0.30, eur_usd=1.08)
        for change in bad:
            with self.subTest(change=change), self.assertRaises(ValueError):
                profit.estimate(**{**base, **change})

    def test_uitkomst_is_altijd_eindig(self):
        e = profit.estimate(0, 1e6, 75, 0, 1.0, 0, 0, 1.0)
        for k, v in e.items():
            if isinstance(v, float):
                self.assertTrue(math.isfinite(v), k)


class Volume(unittest.TestCase):
    def test_dagproductie_telt_volle_blokbeloning(self):
        # 1152 blokken x 6,25 ZMR x $2 = $14.400
        self.assertAlmostEqual(profit.network_production_usd_per_day(75, 2.0), 14400.0, places=6)

    def test_waarschuwing_onder_tien_procent(self):
        self.assertTrue(profit.volume_warning(1439.99, 75, 2.0))
        self.assertFalse(profit.volume_warning(1440.0, 75, 2.0))
        self.assertFalse(profit.volume_warning(50_000, 75, 2.0))

    def test_cijfers_van_15_december_geven_een_waarschuwing(self):
        # $608 volume tegen ruim $12.000 dagproductie.
        self.assertTrue(profit.volume_warning(608.19, 8005 / 120, 1.5))

    def test_onbekend_blijft_onbekend(self):
        self.assertIsNone(profit.volume_warning(None, 75, 2.0))
        self.assertIsNone(profit.volume_warning(100, 75, None))
        self.assertIsNone(profit.volume_warning(100, 0, 2.0))
        self.assertIsNone(profit.volume_warning(-1, 75, 2.0))


class SoloKans(unittest.TestCase):
    def test_met_de_moeilijkheid(self):
        # 4 miljard pogingen per blok, 3.700 per seconde: gemiddeld eens per 12,7 dagen.
        o = profit.solo_odds(3700.0, 49e6, 75.9, 4_055_835_399.0)
        self.assertAlmostEqual(o["days_per_block"], 4_055_835_399.0 / 3700 / 86400)
        self.assertAlmostEqual(o["chance_day"], 1 - math.exp(-1 / o["days_per_block"]))
        self.assertGreater(o["chance_30d"], 0.9)

    def test_zonder_moeilijkheid_zoals_vroeger(self):
        self.assertEqual(profit.solo_odds(1000.0, 1e6, 75.0), profit.solo_odds(1000.0, 1e6, 75.0, None))
        self.assertAlmostEqual(profit.solo_odds(1000.0, 1e6, 75.0)["blocks_per_day"], 1000 / 1e6 * 86400 / 75)

    def test_onbruikbaar(self):
        for args in ((0, 1e6, 75.0), (1000.0, 0, 75.0), (1000.0, 1e6, 0), (-5, 1e6, 75.0, 1e9), (None, None, None, 1e9)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                profit.solo_odds(*args)


if __name__ == "__main__":
    unittest.main()