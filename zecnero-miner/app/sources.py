"""Bronnen van buiten: explorer, pool, NoirTrade, de miner zelf en ntfy.

Elke bron heeft een 'parse_…'-functie die een al ingelezen JSON-waarde
controleert en omzet naar een klein dict met alleen wat wij nodig hebben. Klopt
er iets niet, dan volgt een SourceError met een Nederlandse uitleg. Niets uit
een antwoord wordt ongecontroleerd doorgegeven.
"""

import json
import re
import math
import urllib.error
import urllib.request

EXPLORER_STATS_URL = "https://explorer.zecnero.org/api/stats"
EXPLORER_V1 = "https://explorer.zecnero.org/api/v1"
POOL_API = "https://pool.zecnero.org/api"
NOIRTRADE_TICKERS_URL = "https://noirtrade.com/api/v1/tickers"
NOIRTRADE_PAIR = "ZMR_USDT"
NTFY_SERVER = "https://ntfy.sh"
USER_AGENT = "zecnero-miner-umbrel/1.0"
ZAT = 100_000_000
# Is het laatste blok van de explorer ouder dan dit, dan loopt hij achter en
# vertrouwen we zijn cijfers niet.
EXPLORER_MAX_AGE_S = 3 * 3600


class SourceError(Exception):
    """Een bron gaf geen bruikbaar antwoord."""

    status = None      # de HTTP-code, als de bron wel antwoordde maar met een fout


def _num(x):
    """Getal of tekst met een getal -> eindige float, anders None."""
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x) if math.isfinite(x) else None
    if isinstance(x, str) and 0 < len(x) <= 40:
        try:
            v = float(x)
        except ValueError:
            return None
        return v if math.isfinite(v) else None
    return None


def _dict(x, what):
    if not isinstance(x, dict):
        raise SourceError(f"{what}: onverwacht antwoord")
    return x


# ------------------------------------------------------------------ explorer

def parse_explorer_stats(obj, now=None):
    """/api/stats van explorer.zecnero.org.

    De bloktijd is de werkelijke: het venster in seconden gedeeld door het
    aantal blokken erin. (Nagekeken op 15-12-2026: window_seconds loopt van het
    blok vóór first_height tot en met last_height, dus precies window_blocks
    tussenpozen.)"""
    d = _dict(obj, "explorer")
    if d.get("network") != "mainnet":
        raise SourceError("explorer: dit is niet het hoofdnet")
    hr = _dict(d.get("hashrate"), "explorer")
    net_hs = _num(hr.get("hashes_per_second"))
    blocks = _num(hr.get("window_blocks"))
    seconds = _num(hr.get("window_seconds"))
    if net_hs is None or net_hs <= 0:
        raise SourceError("explorer: netwerk-hashrate ontbreekt")
    if blocks is None or blocks < 10 or seconds is None or seconds <= 0:
        raise SourceError("explorer: meetvenster ontbreekt of is te kort")
    block_time = seconds / blocks
    if not (5 <= block_time <= 3600):
        raise SourceError(f"explorer: onwaarschijnlijke bloktijd ({block_time:.0f} s)")
    height = _num(d.get("height"))
    tip_time = _num(d.get("tip_time"))
    if now is not None and tip_time is not None and now - tip_time > EXPLORER_MAX_AGE_S:
        raise SourceError("explorer: loopt achter (laatste blok ouder dan 3 uur)")
    difficulty, per_block = parse_difficulty(d.get("difficulty"))
    return {
        "net_hs": net_hs,
        "block_time_s": block_time,
        "window_blocks": int(blocks),
        "height": int(height) if height is not None and height >= 0 else None,
        "tip_time": int(tip_time) if tip_time is not None else None,
        "difficulty": difficulty,
        "hashes_per_block": per_block,
        "source": "explorer.zecnero.org",
    }


def parse_difficulty(obj):
    """De moeilijkheid uit /api/stats, als (getal van de explorer, hashes per blok).

    Twee schalen voor hetzelfde: 'value' is een veelvoud van de laagst mogelijke
    moeilijkheid (zo staat het op de explorer), 'expected_hashes_per_block' is
    hoeveel pogingen een blok gemiddeld kost. Dat laatste is dezelfde schaal als
    de shares van de miner. Ontbreekt het of klopt het niet, dan (None, None):
    de rest van de berekening hangt hier niet van af."""
    if not isinstance(obj, dict):
        return None, None
    value = _num(obj.get("value"))
    per_block = _num(obj.get("expected_hashes_per_block"))
    value = value if value is not None and 0 < value < 1e30 else None
    per_block = per_block if per_block is not None and 1 <= per_block < 1e30 else None
    return value, per_block


_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def parse_explorer_tip(obj):
    """Alleen de hoogte en het laatste blok uit /api/stats, voor de vergelijking
    met de eigen node."""
    d = _dict(obj, "explorer")
    if d.get("network") != "mainnet":
        raise SourceError("explorer: dit is niet het hoofdnet")
    height = _num(d.get("height"))
    tip = d.get("tip_hash")
    if height is None or height < 0 or height != int(height):
        raise SourceError("explorer: blokhoogte ontbreekt")
    if not isinstance(tip, str) or not _HASH_RE.match(tip):
        raise SourceError("explorer: laatste blok ontbreekt")
    return {"height": int(height), "tip_hash": tip}


DIFF_HISTORY_DAYS = 7
DIFF_HISTORY_STEP = 48          # blokken tussen twee punten: ongeveer een uur


def parse_difficulty_history(obj, scale):
    """/api/v1/difficulty/history van de explorer -> [[tijd, hashes per blok,
    netwerk-hashrate of None], …], oplopend in tijd.

    De explorer geeft de moeilijkheid als veelvoud van de laagste moeilijkheid;
    'scale' (hashes per blok gedeeld door dat getal, uit /api/stats) zet dat om
    naar dezelfde schaal als op het dashboard."""
    d = _dict(obj, "explorer")
    points = d.get("points")
    if not isinstance(points, list) or len(points) > 5000:
        raise SourceError("explorer: geen geschiedenis van de moeilijkheid")
    if not (isinstance(scale, (int, float)) and math.isfinite(scale) and 1 <= scale < 1e12):
        raise SourceError("explorer: schaal van de moeilijkheid onbekend")
    out = []
    for p in points:
        if not isinstance(p, dict):
            continue
        ts, value = _num(p.get("time")), _num(p.get("difficulty"))
        if ts is None or value is None or value <= 0 or value >= 1e24:
            continue
        net = _num(p.get("hashes_per_second"))
        net = net if net is not None and 0 < net < 1e24 else None
        if out and int(ts) <= out[-1][0]:
            continue
        out.append([int(ts), value * scale, net])
    if not out:
        raise SourceError("explorer: geschiedenis van de moeilijkheid is leeg")
    return out


def difficulty_history_url(height):
    """Een punt per ongeveer een uur, over de laatste 7 dagen (bij 75 s per blok)."""
    start = max(0, int(height) - DIFF_HISTORY_DAYS * 86400 // 75)
    return (f"{EXPLORER_V1}/difficulty/history?from={start}&to={int(height)}"
            f"&step={DIFF_HISTORY_STEP}&window={DIFF_HISTORY_STEP}")


def fetch_difficulty_history(height, scale, get=None):
    return parse_difficulty_history((get or http_get_json)(difficulty_history_url(height)), scale)


def fetch_explorer_tip(get=None):
    return parse_explorer_tip((get or http_get_json)(EXPLORER_STATS_URL))


# ---------------------------------------------------------------------- pool

def parse_pool_stats(obj):
    """/api/stats van pool.zecnero.org (vorm van cryptonote-nodejs-pool)."""
    d = _dict(obj, "pool")
    cfg = _dict(d.get("config"), "pool")
    if str(cfg.get("network", "")).lower() != "mainnet":
        raise SourceError("pool: dit is niet het hoofdnet")
    fee = _num(cfg.get("fee"))
    if fee is None or not (0 <= fee <= 100):
        raise SourceError("pool: fee ontbreekt")
    out = {"fee_pct": fee, "net_hs": None, "pool_hs": None, "height": None,
           "min_payout_zmr": None, "stale": None, "algorithm": None}
    units = _num(cfg.get("coinUnits")) or ZAT
    mp = _num(cfg.get("minPaymentThreshold"))
    if mp is not None and mp >= 0 and units > 0:
        out["min_payout_zmr"] = mp / units
    if isinstance(cfg.get("algorithm"), str):
        out["algorithm"] = cfg["algorithm"][:40]
    net = d.get("network")
    if isinstance(net, dict):
        v = _num(net.get("hashrate"))
        if v is not None and v > 0:
            out["net_hs"] = v
        h = _num(net.get("height"))
        if h is not None and h >= 0:
            out["height"] = int(h)
    pool = d.get("pool")
    if isinstance(pool, dict):
        v = _num(pool.get("hashrate"))
        if v is not None and v >= 0:
            out["pool_hs"] = v
    node = d.get("node")
    if isinstance(node, dict) and isinstance(node.get("stale"), bool):
        out["stale"] = node["stale"]
    return out


def parse_pool_miner(obj):
    """/api/miner/<adres>: saldo en uitbetalingen van één adres, in ZMR."""
    d = _dict(obj, "pool")
    if "error" in d and "miner" not in d:
        raise SourceError("pool: " + str(d.get("error"))[:120])
    m = _dict(d.get("miner"), "pool")
    out = {}
    for key, name in (("balance", "balance_zmr"), ("immature", "immature_zmr"),
                      ("paid", "paid_zmr"), ("in_flight", "in_flight_zmr")):
        v = _num(m.get(key))
        if v is None or v < 0:
            raise SourceError(f"pool: veld {key} ontbreekt")
        out[name] = v / ZAT
    for key in ("hashrate", "hashrate_1h"):
        v = _num(m.get(key))
        out[key] = v if v is not None and v >= 0 else None
    workers = m.get("workers")
    out["workers"] = len(workers) if isinstance(workers, list) else None
    # De apparaten zijn een bijzaak: klopt die lijst niet, dan blijft het saldo bruikbaar.
    out["worker_list"] = parse_pool_workers(workers, d.get("connected"), m.get("address"))
    return out


# De naam van een apparaat kiest de miner zelf, en iedereen kan op jouw adres
# minen onder elke naam. Daarom: alleen deze tekens, kort, en een vast maximum.
WORKER_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,32}")
MAX_WORKERS = 20


def parse_pool_workers(workers, connected=None, address=None):
    """miner.workers en connected uit /api/miner/<adres>: per apparaat de
    hashrate volgens de pool en de tijd van de laatste share. Een apparaat dat
    verbonden is maar nog geen share heeft, komt er zonder cijfers bij."""
    out, by_name = [], {}
    for w in workers if isinstance(workers, list) else []:
        if len(out) >= MAX_WORKERS:
            break
        if not isinstance(w, dict):
            continue
        name = w.get("name")
        if not isinstance(name, str) or not WORKER_NAME_RE.fullmatch(name) or name in by_name:
            continue
        row = {"name": name, "connected": False}
        for key in ("hashrate", "hashrate_1h"):
            v = _num(w.get(key))
            row[key] = v if v is not None and 0 <= v < 1e15 else None
        last = _num(w.get("last_share"))
        row["last_share"] = last if last is not None and 0 < last < 1e11 else None
        n = _num(w.get("shares_1h"))
        row["shares_1h"] = int(n) if n is not None and 0 <= n < 1e9 else None
        out.append(row)
        by_name[name] = row
    for c in connected if isinstance(connected, list) else []:
        if not isinstance(c, dict):
            continue
        name = c.get("worker")
        if not isinstance(name, str) or not WORKER_NAME_RE.fullmatch(name):
            continue
        if isinstance(address, str) and isinstance(c.get("address"), str) and c["address"] != address:
            continue                            # hoort bij een ander adres
        if name in by_name:
            by_name[name]["connected"] = True
        elif len(out) < MAX_WORKERS:
            row = {"name": name, "connected": True, "hashrate": None, "hashrate_1h": None,
                   "last_share": None, "shares_1h": None}
            out.append(row)
            by_name[name] = row
    return out


# ----------------------------------------------------------------- NoirTrade

def parse_noirtrade_tickers(obj, pair=NOIRTRADE_PAIR):
    """/api/v1/tickers van NoirTrade: een lijst van alle paren. De filter in de
    URL wordt genegeerd, dus we zoeken het paar hier zelf op."""
    if not isinstance(obj, list):
        raise SourceError("NoirTrade: onverwacht antwoord")
    for t in obj:
        if isinstance(t, dict) and t.get("ticker_id") == pair:
            break
    else:
        raise SourceError(f"NoirTrade: paar {pair} staat niet in de lijst")
    last = _num(t.get("last_price"))
    if last is None or not (0 < last < 1e6):
        raise SourceError("NoirTrade: geen bruikbare laatste prijs")
    out = {"last": last, "bid": None, "ask": None, "volume_usdt": None, "volume_zmr": None,
           "source": "NoirTrade ZMR/USDT"}
    for key in ("bid", "ask"):
        v = _num(t.get(key))
        if v is not None and 0 < v < 1e6:
            out[key] = v
    v = _num(t.get("target_volume"))
    if v is not None and v >= 0:
        out["volume_usdt"] = v
    v = _num(t.get("base_volume"))
    if v is not None and v >= 0:
        out["volume_zmr"] = v
    return out


# --------------------------------------------------------------------- miner

def parse_xmrig_summary(obj):
    """/2/summary van de miner (XMRig-formaat). De miner is niet te vertrouwen:
    alles wordt op soort en grootte gecontroleerd en teksten worden ingekort."""
    d = _dict(obj, "miner")
    out = {"hashrate": [None, None, None], "shares_good": None, "shares_total": None, "best_diff": None,
           "pool": None, "uptime_s": None, "conn_uptime_s": None, "failures": None,
           "diff": None, "version": None, "algo": None, "hugepages": None, "paused": None,
           "tls_fingerprint": None}
    hr = d.get("hashrate")
    if isinstance(hr, dict) and isinstance(hr.get("total"), list):
        vals = []
        for v in hr["total"][:3]:
            n = _num(v)
            vals.append(n if n is not None and 0 <= n < 1e12 else None)
        while len(vals) < 3:
            vals.append(None)
        out["hashrate"] = vals
    res = d.get("results")
    if isinstance(res, dict):
        for key in ("shares_good", "shares_total"):
            n = _num(res.get(key))
            if n is not None and 0 <= n < 1e15:
                out[key] = int(n)
        if isinstance(res.get("best"), list):          # de zwaarste goedgekeurde shares sinds de start
            best = [_num(v) for v in res["best"][:10]]
            best = [int(n) for n in best if n is not None and 1 <= n < 1e15]
            out["best_diff"] = max(best) if best else None
    conn = d.get("connection")
    if isinstance(conn, dict):
        if isinstance(conn.get("pool"), str):
            out["pool"] = conn["pool"][:120]
        n = _num(conn.get("uptime"))
        if n is not None and n >= 0:
            out["conn_uptime_s"] = int(n)
        n = _num(conn.get("failures"))
        if n is not None and n >= 0:
            out["failures"] = int(n)
        n = _num(conn.get("diff"))
        if n is not None and n >= 0:
            out["diff"] = int(n)
        if isinstance(conn.get("tls-fingerprint"), str):
            out["tls_fingerprint"] = conn["tls-fingerprint"][:80]
    n = _num(d.get("uptime"))
    if n is not None and n >= 0:
        out["uptime_s"] = int(n)
    if isinstance(d.get("version"), str):
        out["version"] = d["version"][:40]
    if isinstance(d.get("algo"), str):
        out["algo"] = d["algo"][:40]
    if isinstance(d.get("paused"), bool):
        out["paused"] = d["paused"]
    hp = d.get("hugepages")
    if isinstance(hp, list) and len(hp) == 2 and all(_num(x) is not None for x in hp):
        out["hugepages"] = [int(hp[0]), int(hp[1])]
    elif isinstance(hp, bool):
        out["hugepages"] = hp
    return out


def sanitize_summary(obj):
    """Controleer een samenvatting van de miner die al in onze eigen vorm staat
    (zoals de bewaker hem in het statusbestand zet). Het statusbestand staat in
    een map waar de miner bij kan, dus het dashboard vertrouwt het niet blind."""
    if not isinstance(obj, dict):
        return None
    out = {"hashrate": [None, None, None], "shares_good": None, "shares_total": None, "best_diff": None,
           "pool": None, "uptime_s": None, "conn_uptime_s": None, "failures": None,
           "diff": None, "version": None, "algo": None, "hugepages": None, "paused": None,
           "tls_fingerprint": None}
    hr = obj.get("hashrate")
    if isinstance(hr, list):
        vals = []
        for v in hr[:3]:
            n = _num(v) if not isinstance(v, str) else None
            vals.append(n if n is not None and 0 <= n < 1e12 else None)
        while len(vals) < 3:
            vals.append(None)
        out["hashrate"] = vals
    for key in ("shares_good", "shares_total", "best_diff", "uptime_s", "conn_uptime_s", "failures", "diff"):
        v = obj.get(key)
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 10 ** 15:
            out[key] = v
    for key, n in (("pool", 120), ("version", 40), ("algo", 40), ("tls_fingerprint", 80)):
        if isinstance(obj.get(key), str):
            out[key] = obj[key][:n]
    if isinstance(obj.get("paused"), bool):
        out["paused"] = obj["paused"]
    hp = obj.get("hugepages")
    if isinstance(hp, bool):
        out["hugepages"] = hp
    elif (isinstance(hp, list) and len(hp) == 2
          and all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x < 10 ** 9 for x in hp)):
        out["hugepages"] = hp
    return out


def best_hashrate(summary):
    """De rustigste beschikbare meting: 15 minuten, anders 60 s, anders 10 s."""
    if not isinstance(summary, dict):
        return None
    hr = summary.get("hashrate")
    if not isinstance(hr, list):
        return None
    for i in (2, 1, 0):
        if i < len(hr) and isinstance(hr[i], (int, float)) and not isinstance(hr[i], bool) and hr[i] > 0:
            return float(hr[i])
    return None


# ------------------------------------------------------------------- ophalen

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def http_get_json(url, timeout=15, max_bytes=512_000, headers=None):
    """Haal JSON op. Alleen https naar buiten (http alleen naar 127.0.0.1, voor
    de miner in dezelfde container). Geen omleidingen, begrensde grootte."""
    if not (url.startswith("https://") or url.startswith("http://127.0.0.1:")):
        raise SourceError("alleen https")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                               **(headers or {})})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read(max_bytes + 1)
    except urllib.error.HTTPError as e:
        err = SourceError(f"antwoord {e.code}")
        err.status = e.code
        raise err from None
    except Exception as e:                      # time-out, DNS, TLS, afgebroken
        raise SourceError(f"geen verbinding ({type(e).__name__})") from None
    if len(raw) > max_bytes:
        raise SourceError("antwoord te groot")
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise SourceError("antwoord is geen JSON") from None


def fetch_network(now, get=http_get_json):
    return parse_explorer_stats(get(EXPLORER_STATS_URL), now=now)


def fetch_pool_stats(get=http_get_json):
    return parse_pool_stats(get(POOL_API + "/stats"))


def fetch_pool_miner(address, get=http_get_json):
    return parse_pool_miner(get(f"{POOL_API}/miner/{address}"))


def fetch_price(get=http_get_json):
    return parse_noirtrade_tickers(get(NOIRTRADE_TICKERS_URL))


def send_ntfy(topic, title, message, timeout=10):
    """Stuur een melding via ntfy.sh. Mislukt het, dan is dat geen ramp: geeft
    False terug en gooit niets op."""
    if not topic:
        return False
    try:
        req = urllib.request.Request(
            f"{NTFY_SERVER}/{topic}", data=message.encode("utf-8"), method="POST",
            headers={"User-Agent": USER_AGENT, "Title": title.encode("ascii", "replace").decode("ascii"),
                     "Tags": "pick"})
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception:
        return False
