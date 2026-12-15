"""De rekensom van de winstbewaker. Alles hier is een schatting.

ZMR per dag = (eigen hashrate / netwerk-hashrate)
              x beloning per blok voor de miner
              x (86400 / werkelijke bloktijd)
              x (1 - poolfee)
"""

import math

BLOCK_SUBSIDY_ZMR = 6.25
FOUNDER_STREAM = 0.03
MINER_REWARD_ZMR = BLOCK_SUBSIDY_ZMR * (1 - FOUNDER_STREAM)   # 6,0625
TARGET_BLOCK_TIME_S = 75.0
VOLUME_WARN_FRACTION = 0.10


def _pos(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


def _nonneg(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0


def blocks_per_day(block_time_s: float) -> float:
    if not _pos(block_time_s):
        raise ValueError("bloktijd moet groter dan nul zijn")
    return 86400.0 / block_time_s


def zmr_per_day(own_hs, net_hs, block_time_s, pool_fee_pct, reward=MINER_REWARD_ZMR) -> float:
    if not _nonneg(own_hs):
        raise ValueError("eigen hashrate ontbreekt")
    if not _pos(net_hs):
        raise ValueError("netwerk-hashrate ontbreekt")
    if not _nonneg(pool_fee_pct) or pool_fee_pct > 100:
        raise ValueError("poolfee moet tussen 0 en 100 procent liggen")
    return (own_hs / net_hs) * reward * blocks_per_day(block_time_s) * (1 - pool_fee_pct / 100.0)


def power_cost_eur_per_day(watts, kwh_eur) -> float:
    if not _nonneg(watts) or not _nonneg(kwh_eur):
        raise ValueError("vermogen en stroomprijs mogen niet negatief zijn")
    return watts * 24.0 / 1000.0 * kwh_eur


def estimate(own_hs, net_hs, block_time_s, pool_fee_pct, price_usd, watts, kwh_eur, eur_usd,
             reward=MINER_REWARD_ZMR):
    """Geeft een dict met de schatting. price_usd mag None zijn: dan ontbreken
    de bedragen en het netto resultaat (None). Ongeldige invoer geeft ValueError."""
    if not _pos(eur_usd):
        raise ValueError("koers EUR/USD ontbreekt")
    zmr = zmr_per_day(own_hs, net_hs, block_time_s, pool_fee_pct, reward)
    power_eur = power_cost_eur_per_day(watts, kwh_eur)
    power_usd = power_eur * eur_usd
    out = {
        "schatting": True,
        "own_hs": float(own_hs),
        "net_hs": float(net_hs),
        "block_time_s": float(block_time_s),
        "pool_fee_pct": float(pool_fee_pct),
        "share": own_hs / net_hs,
        "zmr_day": zmr,
        "power_eur_day": power_eur,
        "power_usd_day": power_usd,
        "price_usd": None,
        "revenue_usd_day": None,
        "revenue_eur_day": None,
        "net_usd_day": None,
        "net_eur_day": None,
    }
    if price_usd is not None:
        if not _pos(price_usd):
            raise ValueError("prijs moet groter dan nul zijn")
        rev_usd = zmr * price_usd
        out.update({
            "price_usd": float(price_usd),
            "revenue_usd_day": rev_usd,
            "revenue_eur_day": rev_usd / eur_usd,
            "net_usd_day": rev_usd - power_usd,
            "net_eur_day": (rev_usd - power_usd) / eur_usd,
        })
    return out


def solo_odds(own_hs, net_hs, block_time_s, hashes_per_block=None) -> dict:
    """Solo: hoe vaak vind je gemiddeld zelf een blok? Een blok vinden is toeval
    (een Poisson-proces): ook bij 'gemiddeld eens per 10 dagen' kan het 30 dagen
    duren, of twee keer in één week gebeuren.

    Met hashes_per_block (de huidige moeilijkheid) is dat het eerlijkste getal:
    zoveel pogingen kost één blok nu. Zonder valt het terug op jouw aandeel in
    de netwerk-hashrate keer het aantal blokken per dag."""
    if _pos(own_hs) and _pos(hashes_per_block):
        per_day = own_hs * 86400.0 / hashes_per_block
    elif _pos(own_hs) and _pos(net_hs) and _pos(block_time_s):
        per_day = own_hs / net_hs * blocks_per_day(block_time_s)
    else:
        raise ValueError("hashrate en bloktijd moeten groter dan nul zijn")
    return {
        "blocks_per_day": per_day,
        "days_per_block": 1.0 / per_day,
        "chance_day": 1.0 - math.exp(-per_day),
        "chance_30d": 1.0 - math.exp(-30 * per_day),
    }


def network_production_usd_per_day(block_time_s, price_usd) -> float:
    """Wat het hele netwerk per dag aan nieuwe munten maakt, in dollars. Hier
    telt de volle 6,25 ZMR per blok: ook de founder stream kan op de markt komen."""
    if not _pos(price_usd):
        raise ValueError("prijs ontbreekt")
    return BLOCK_SUBSIDY_ZMR * blocks_per_day(block_time_s) * price_usd


def volume_warning(volume_usd_24h, block_time_s, price_usd):
    """True als het 24-uursvolume kleiner is dan 10% van de dagproductie van het
    netwerk. None als het niet te bepalen is."""
    try:
        prod = network_production_usd_per_day(block_time_s, price_usd)
    except ValueError:
        return None
    if not _nonneg(volume_usd_24h):
        return None
    return volume_usd_24h < VOLUME_WARN_FRACTION * prod
