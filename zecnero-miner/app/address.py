"""Controle van wat de gebruiker invult: uitbetaaladres, pool, vingerafdruk, ntfy.

Een Zecnero unified address is Bech32m met het voorvoegsel 'nu' (dus 'nu1…'),
zoals ZIP 316 dat voor Zcash met 'u' doet. We controleren het voorvoegsel, de
tekens, de lengte en de controlesom. Dat vangt typfouten en adressen van een
ander netwerk af. Of het adres ook echt van jou is, kan geen controle zien.
"""

import re

CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_BECH32M_CONST = 0x2BC830A3
ADDRESS_HRP = "nu"
# Een unified address met alleen een Orchard-ontvanger is 107 tekens. Met meer
# ontvangers wordt het langer. Ruime grenzen, zodat een geldig adres niet strandt.
ADDRESS_MIN_LEN = 90
ADDRESS_MAX_LEN = 600

OFFICIAL_POOL = "stratum.zecnero.org:3334"
OFFICIAL_POOL_PLAIN = "stratum.zecnero.org:3333"
# Vingerafdruk (SHA-256) van het certificaat van de officiële pool, van
# zecnero.org/mine. Op 15-12-2026 vergeleken met het certificaat dat de pool
# zelf aanbiedt: gelijk.
OFFICIAL_FINGERPRINT = "7b9008238d300004c54c1aa4652eaeca6a75263f0bbc0fb37216f329b5fbeb19"

_POOL_RE = re.compile(r"^([a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?):([0-9]{1,5})$")
_FP_RE = re.compile(r"^[0-9a-f]{64}$")
_NTFY_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


def _polymod(values) -> int:
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for v in values:
        top = chk >> 25
        chk = ((chk & 0x1FFFFFF) << 5) ^ v
        for i in range(5):
            if (top >> i) & 1:
                chk ^= gen[i]
    return chk


def _hrp_expand(hrp: str):
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def bech32m_checksum_ok(hrp: str, data) -> bool:
    return _polymod(_hrp_expand(hrp) + list(data)) == _BECH32M_CONST


def bech32m_encode(hrp: str, data) -> str:
    """Alleen voor tests: maak een tekst met een geldige controlesom."""
    values = _hrp_expand(hrp) + list(data)
    mod = _polymod(values + [0] * 6) ^ _BECH32M_CONST
    checksum = [(mod >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(CHARSET[d] for d in list(data) + checksum)


def looks_like_secret(s: str) -> bool:
    """Lijkt dit op een seed (reeks woorden) of een private key? Dan weigeren we
    het en bewaren of loggen we het nergens."""
    if not isinstance(s, str):
        return False
    words = [w for w in re.split(r"\s+", s.strip()) if w]
    if len(words) >= 8 and all(re.fullmatch(r"[A-Za-z]{2,12}", w) for w in words):
        return True
    t = s.strip()
    if re.fullmatch(r"[0-9a-fA-F]{64}", t):
        return True
    if t.lower().startswith(("secret-", "xprv", "zxviews", "uview")):
        return True
    return False


def validate_address(s):
    """Geeft (True, adres) of (False, reden in het Nederlands)."""
    if not isinstance(s, str):
        return False, "Geen adres ingevuld."
    if looks_like_secret(s):
        return False, ("Dit lijkt op een seed of een private key. Vul die hier nooit in: "
                       "deze app heeft alleen je ontvangstadres (nu1…) nodig.")
    a = s.strip()
    if not a:
        return False, "Geen adres ingevuld."
    if re.search(r"\s", a):
        return False, "Er staan spaties of regeleinden in het adres."
    if "." in a:
        return False, "Vul alleen het adres in, zonder punt en werknaam erachter."
    low = a.lower()
    if low.startswith("nutest1"):
        return False, "Dit is een testnet-adres (nutest1…). Testnet-munten zijn niets waard."
    if a.startswith("N1") or low.startswith("nm"):
        return False, "Dit is een transparant adres. De pool betaalt alleen uit naar een unified adres (nu1…)."
    if low.startswith(("u1", "zs1", "t1", "t3")):
        return False, "Dit is een Zcash-adres, geen Zecnero-adres (nu1…)."
    if not low.startswith(ADDRESS_HRP + "1"):
        return False, "Een Zecnero-uitbetaaladres begint met nu1."
    if a != low:
        return False, "Het adres hoort helemaal uit kleine letters te bestaan."
    if not (ADDRESS_MIN_LEN <= len(a) <= ADDRESS_MAX_LEN):
        return False, f"Het adres heeft een onverwachte lengte ({len(a)} tekens)."
    body = a[len(ADDRESS_HRP) + 1:]
    try:
        data = [CHARSET.index(c) for c in body]
    except ValueError:
        return False, "Er staat een teken in het adres dat daar niet kan voorkomen."
    if not bech32m_checksum_ok(ADDRESS_HRP, data):
        return False, "De controlesom klopt niet: waarschijnlijk een typfout of een afgekapt adres."
    return True, a


def validate_pool(s):
    """host:poort, alleen kleine letters, cijfers, punt en streepje. Zo kan de
    waarde nooit als losse optie bij de miner terechtkomen."""
    if not isinstance(s, str):
        return False, "Geen pool ingevuld."
    p = s.strip().lower()
    for prefix in ("stratum+tcp://", "stratum+ssl://", "stratum+tls://"):
        if p.startswith(prefix):
            p = p[len(prefix):]
    m = _POOL_RE.match(p)
    if not m or ".." in m.group(1):
        return False, "Vul de pool in als host:poort, bijvoorbeeld stratum.zecnero.org:3334."
    port = int(m.group(2))
    if not (1 <= port <= 65535):
        return False, "De poort moet tussen 1 en 65535 liggen."
    return True, f"{m.group(1)}:{port}"


def validate_fingerprint(s):
    if s is None:
        return True, ""
    if not isinstance(s, str):
        return False, "Ongeldige vingerafdruk."
    f = s.strip().lower().replace(":", "")
    if f == "":
        return True, ""
    if not _FP_RE.match(f):
        return False, "De vingerafdruk van het certificaat bestaat uit 64 tekens (0-9, a-f)."
    return True, f


def validate_ntfy_topic(s):
    if s is None:
        return True, ""
    if not isinstance(s, str):
        return False, "Ongeldig ntfy-onderwerp."
    t = s.strip()
    if t == "":
        return True, ""
    if not _NTFY_RE.match(t):
        return False, "Het ntfy-onderwerp mag 6 tot 64 letters, cijfers, - en _ bevatten."
    return True, t
