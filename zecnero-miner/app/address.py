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


# --- unified address uitpakken (ZIP 316) ----------------------------------
# Een unified address bevat één of meer ontvangers (transparant, Sapling,
# Orchard), door elkaar gehusseld met F4Jumble. De eigen node betaalt een
# gevonden blok uit via de Orchard-ontvanger. Zonder Orchard-ontvanger kan de
# solo-stand dus niet. Dit pakt het adres uit om dat na te kijken; het vraagt
# geen sleutel en kan niets uitgeven.

TYPECODE_P2PKH, TYPECODE_P2SH, TYPECODE_SAPLING, TYPECODE_ORCHARD = 0x00, 0x01, 0x02, 0x03
_RECEIVER_LEN = {TYPECODE_P2PKH: 20, TYPECODE_P2SH: 20, TYPECODE_SAPLING: 43, TYPECODE_ORCHARD: 43}


def _convertbits(data, frombits, tobits, pad):
    acc, bits, out = 0, 0, []
    maxv = (1 << tobits) - 1
    for v in data:
        if v < 0 or v >> frombits:
            raise ValueError("ongeldige waarde")
        acc = (acc << frombits) | v
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            out.append((acc >> bits) & maxv)
    if pad:
        if bits:
            out.append((acc << (tobits - bits)) & maxv)
    elif bits >= frombits or ((acc << (tobits - bits)) & maxv):
        raise ValueError("ongeldige opvulling")
    return out


def _f4_h(i, u, length):
    import hashlib
    return hashlib.blake2b(u, digest_size=length, person=b"UA_F4Jumble_H" + bytes([i, 0, 0])).digest()


def _f4_g(i, u, length):
    import hashlib
    out = b""
    j = 0
    while len(out) < length:
        out += hashlib.blake2b(u, digest_size=64,
                               person=b"UA_F4Jumble_G" + bytes([i]) + j.to_bytes(2, "little")).digest()
        j += 1
    return out[:length]


def _xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def f4jumble(m: bytes) -> bytes:
    if not 48 <= len(m) <= 4194368:
        raise ValueError("verkeerde lengte")
    ll = min(64, len(m) // 2)
    lr = len(m) - ll
    a, b = m[:ll], m[ll:]
    x = _xor(b, _f4_g(0, a, lr))
    y = _xor(a, _f4_h(0, x, ll))
    d = _xor(x, _f4_g(1, y, lr))
    c = _xor(y, _f4_h(1, d, ll))
    return c + d


def f4jumble_inv(m: bytes) -> bytes:
    if not 48 <= len(m) <= 4194368:
        raise ValueError("verkeerde lengte")
    ll = min(64, len(m) // 2)
    lr = len(m) - ll
    c, d = m[:ll], m[ll:]
    y = _xor(c, _f4_h(1, d, ll))
    x = _xor(d, _f4_g(1, y, lr))
    a = _xor(y, _f4_h(0, x, ll))
    b = _xor(x, _f4_g(0, a, lr))
    return a + b


def _compact_size(buf, pos):
    if pos >= len(buf):
        raise ValueError("afgekapt")
    first = buf[pos]
    if first < 0xFD:
        return first, pos + 1
    size = {0xFD: 2, 0xFE: 4, 0xFF: 8}[first]
    if pos + 1 + size > len(buf):
        raise ValueError("afgekapt")
    value = int.from_bytes(buf[pos + 1:pos + 1 + size], "little")
    if value < {2: 0xFD, 4: 0x10000, 8: 0x100000000}[size]:
        raise ValueError("niet de kortste vorm")
    return value, pos + 1 + size


def ua_receivers(address: str, hrp: str = ADDRESS_HRP) -> dict:
    """De ontvangers in een unified address: {typecode: bytes}. ValueError als
    het geen geldig unified address met dit voorvoegsel is."""
    if not isinstance(address, str) or address != address.lower():
        raise ValueError("geen adres in kleine letters")
    sep = address.rfind("1")
    if address[:sep] != hrp:
        raise ValueError("verkeerd voorvoegsel")
    try:
        data = [CHARSET.index(c) for c in address[sep + 1:]]
    except ValueError:
        raise ValueError("ongeldig teken") from None
    if len(data) < 6 or not bech32m_checksum_ok(hrp, data):
        raise ValueError("controlesom klopt niet")
    raw = bytes(_convertbits(data[:-6], 5, 8, False))
    plain = f4jumble_inv(raw)
    padding = hrp.encode("ascii").ljust(16, b"\0")
    if plain[-16:] != padding:
        raise ValueError("opvulling klopt niet")
    body, pos, out, last = plain[:-16], 0, {}, -1
    while pos < len(body):
        typecode, pos = _compact_size(body, pos)
        length, pos = _compact_size(body, pos)
        if pos + length > len(body):
            raise ValueError("afgekapt")
        if typecode in out or typecode <= last:
            raise ValueError("ontvangers in verkeerde volgorde of dubbel")
        if typecode in _RECEIVER_LEN and length != _RECEIVER_LEN[typecode]:
            raise ValueError("ontvanger met verkeerde lengte")
        out[typecode] = body[pos:pos + length]
        pos += length
        last = typecode
    if not out:
        raise ValueError("geen ontvangers")
    return out


def ua_encode(receivers: dict, hrp: str) -> str:
    """Maak een unified address van ontvangers. Alleen voor tests en de
    proefstart op regtest: de app maakt zelf nooit een adres voor de gebruiker."""
    body = b""
    for typecode in sorted(receivers):
        value = receivers[typecode]
        if typecode >= 0xFD or len(value) >= 0xFD:
            raise ValueError("te groot voor deze eenvoudige encoder")
        body += bytes([typecode, len(value)]) + value
    raw = f4jumble(body + hrp.encode("ascii").ljust(16, b"\0"))
    return bech32m_encode(hrp, _convertbits(raw, 8, 5, True))


def has_orchard_receiver(address: str) -> bool:
    try:
        return TYPECODE_ORCHARD in ua_receivers(address)
    except ValueError:
        return False


def validate_solo_address(s):
    """Voor de solo-stand: een geldig adres mét Orchard-ontvanger.
    Geeft (True, adres) of (False, reden)."""
    ok, res = validate_address(s)
    if not ok:
        return ok, res
    if not has_orchard_receiver(res):
        return False, ("Dit adres heeft geen Orchard-ontvanger. De eigen node betaalt een gevonden blok "
                       "alleen uit naar een unified adres met Orchard (zoals de Zecnero-wallet het maakt). "
                       "Gebruik zo'n adres, of blijf bij de pool.")
    return True, res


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
