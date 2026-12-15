"""Instellingen: standaardwaarden, controle en bewaren.

Alles wat de gebruiker in het dashboard invult komt hier langs voordat het
bewaard wordt of bij de miner terechtkomt.
"""

import address as addr
from util import read_json, to_float, write_json

THREADS_MIN, THREADS_MAX, THREADS_DEFAULT = 1, 12, 4
MODES = ("pool", "solo")

DEFAULTS = {
    "address": "",
    "mode": "pool",            # "solo" = eigen node; de pool blijft dan de reserve
    "pool": addr.OFFICIAL_POOL,
    "pool_tls": True,
    "pool_fingerprint": addr.OFFICIAL_FINGERPRINT,
    "threads": THREADS_DEFAULT,
    "watts": 12.0,             # extra vermogen door het minen, in watt
    "kwh_eur": 0.30,           # stroomprijs per kWh in euro
    "eur_usd": 1.08,           # dollars per euro (ECB 14-12-2026: 1,0754)
    "guard_hours": 6,          # zoveel uur netto verlies: pauzeren
    "auto_resume": False,      # vanzelf hervatten als het weer uit kan
    "ntfy_topic": "",
    "manual_price_usd": 0.0,   # 0 = geen handmatige prijs
    "pool_fee_pct": 1.0,       # alleen gebruikt als de pool zelf geen fee meldt
}

# (laagste, hoogste, omschrijving) voor de getallen
_RANGES = {
    "watts": (0.0, 200.0, "Het extra vermogen"),
    "kwh_eur": (0.0, 5.0, "De stroomprijs"),
    "eur_usd": (0.5, 2.0, "De koers EUR/USD"),
    "manual_price_usd": (0.0, 100000.0, "De handmatige prijs"),
    "pool_fee_pct": (0.0, 20.0, "De poolfee"),
}


def _to_bool(x):
    if isinstance(x, bool):
        return x
    if isinstance(x, str) and x.strip().lower() in ("true", "1", "ja", "aan", "on"):
        return True
    if isinstance(x, str) and x.strip().lower() in ("false", "0", "nee", "uit", "off", ""):
        return False
    return None


def _to_int(x):
    v = to_float(x)
    if v is None or v != int(v):
        return None
    return int(v)


def clean(raw, base=None):
    """Controleer een (deel van een) instellingenset.

    raw: wat binnenkomt (onbekende sleutels worden genegeerd).
    base: de huidige instellingen; wat raw niet noemt blijft zoals het was.
    Geeft (instellingen, fouten). Bij fouten is 'instellingen' de ongewijzigde base.
    """
    cur = dict(DEFAULTS)
    if isinstance(base, dict):
        cur.update({k: base[k] for k in DEFAULTS if k in base})
    if not isinstance(raw, dict):
        return cur, {"_": "Ongeldige invoer."}
    new = dict(cur)
    errors = {}

    if "address" in raw:
        v = raw["address"]
        if isinstance(v, str) and v.strip() == "":
            new["address"] = ""
        else:
            ok, res = addr.validate_address(v)
            if ok:
                new["address"] = res
            else:
                errors["address"] = res

    if "pool" in raw:
        ok, res = addr.validate_pool(raw["pool"])
        if ok:
            new["pool"] = res
        else:
            errors["pool"] = res

    if "pool_tls" in raw:
        b = _to_bool(raw["pool_tls"])
        if b is None:
            errors["pool_tls"] = "Kies aan of uit voor TLS."
        else:
            new["pool_tls"] = b

    if "pool_fingerprint" in raw:
        ok, res = addr.validate_fingerprint(raw["pool_fingerprint"])
        if ok:
            new["pool_fingerprint"] = res
        else:
            errors["pool_fingerprint"] = res

    if "mode" in raw:
        if raw["mode"] in MODES:
            new["mode"] = raw["mode"]
        else:
            errors["mode"] = "Kies pool of solo."

    if "threads" in raw:
        n = _to_int(raw["threads"])
        if n is None or not (THREADS_MIN <= n <= THREADS_MAX):
            errors["threads"] = f"Kies {THREADS_MIN} tot {THREADS_MAX} threads."
        else:
            new["threads"] = n

    if "guard_hours" in raw:
        n = _to_int(raw["guard_hours"])
        if n is None or not (1 <= n <= 168):
            errors["guard_hours"] = "Kies 1 tot 168 uur."
        else:
            new["guard_hours"] = n

    if "auto_resume" in raw:
        b = _to_bool(raw["auto_resume"])
        if b is None:
            errors["auto_resume"] = "Kies aan of uit."
        else:
            new["auto_resume"] = b

    if "ntfy_topic" in raw:
        ok, res = addr.validate_ntfy_topic(raw["ntfy_topic"])
        if ok:
            new["ntfy_topic"] = res
        else:
            errors["ntfy_topic"] = res

    for key, (lo, hi, label) in _RANGES.items():
        if key in raw:
            v = to_float(raw[key])
            if v is None or not (lo <= v <= hi):
                errors[key] = f"{label} moet tussen {lo:g} en {hi:g} liggen."
            else:
                new[key] = v

    # Een vingerafdruk hoort bij één pool. Wie de pool wijzigt en de vingerafdruk
    # van de officiële pool laat staan, zou nooit verbinding krijgen.
    if (not errors and new["pool"] != addr.OFFICIAL_POOL
            and new["pool_fingerprint"] == addr.OFFICIAL_FINGERPRINT
            and "pool_fingerprint" not in raw):
        new["pool_fingerprint"] = ""
    if not new["pool_tls"]:
        new["pool_fingerprint"] = ""

    # Solo met de eigen node kan alleen met een adres met Orchard-ontvanger:
    # daar betaalt de node een gevonden blok naartoe.
    if not errors and new["mode"] == "solo":
        if not new["address"]:
            errors["mode"] = "Vul eerst je uitbetaaladres in; de eigen node betaalt daarnaar uit."
        else:
            ok, res = addr.validate_solo_address(new["address"])
            if not ok:
                errors["address" if "address" in raw else "mode"] = res

    if errors:
        return cur, errors
    return new, {}


def load(path):
    """Lees de bewaarde instellingen. Ontbreekt het bestand of is het kapot,
    dan gelden de standaardwaarden (en dus: geen adres, niet minen)."""
    raw = read_json(path)
    if not isinstance(raw, dict):
        return dict(DEFAULTS)
    cleaned, errors = clean(raw, DEFAULTS)
    if errors:
        # Neem over wat wel klopt, veld voor veld.
        cleaned = dict(DEFAULTS)
        for k in DEFAULTS:
            if k in raw:
                one, err = clean({k: raw[k]}, cleaned)
                if not err:
                    cleaned = one
    return cleaned


def save(path, settings):
    write_json(path, {k: settings[k] for k in DEFAULTS})


def is_solo(settings) -> bool:
    return settings.get("mode") == "solo"


def uses_official_pool(settings) -> bool:
    return settings.get("pool") in (addr.OFFICIAL_POOL, addr.OFFICIAL_POOL_PLAIN)
