"""Kleine hulpfuncties die beide containers gebruiken. Alleen de standaardbibliotheek."""

import json
import math
import os
import re
import tempfile

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean_line(raw: bytes, secret: str = "") -> str:
    """Eén regel uitvoer van een programma van derden: kleurcodes en stuurtekens
    eruit, ingekort."""
    s = raw.decode("utf-8", "replace")
    s = _ANSI_RE.sub("", s)
    s = _CTRL_RE.sub("", s).strip()
    if secret:
        s = s.replace(secret, "…")
    return s[:300]


def atomic_write(path: str, data: bytes, sync: bool = True) -> None:
    """Schrijf een bestand in één keer: eerst een tijdelijk bestand in dezelfde
    map, dan hernoemen. Een lezer ziet nooit een half bestand. sync=False slaat
    het wegschrijven naar schijf over (voor een statusbestand dat elke paar
    seconden ververst en na een stroomstoring toch niets meer zegt)."""
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            if sync:
                os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path: str, obj, sync: bool = True) -> None:
    atomic_write(path, json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8"), sync=sync)


def read_json(path: str, max_bytes: int = 256_000):
    """Lees een JSON-bestand met een grens op de grootte. Geeft None als het
    bestand ontbreekt, te groot is of geen geldige JSON bevat."""
    try:
        with open(path, "rb") as f:
            raw = f.read(max_bytes + 1)
    except OSError:
        return None
    if len(raw) > max_bytes:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def is_num(x) -> bool:
    """Een echt, eindig getal (geen bool, geen NaN, geen oneindig)."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def to_float(x):
    """Zet een getal of een tekst met een getal om naar float. Een komma als
    decimaalteken mag ('0,30'). Geeft None als het geen eindig getal is."""
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x) if math.isfinite(x) else None
    if isinstance(x, str):
        s = x.strip().replace(",", ".")
        if not s or len(s) > 40:
            return None
        try:
            v = float(s)
        except ValueError:
            return None
        return v if math.isfinite(v) else None
    return None


def host_uptime(path: str = "/proc/uptime"):
    """Seconden sinds het opstarten van de machine. In een container is dit de
    uptime van de Umbrel zelf. None als het niet te lezen is."""
    try:
        with open(path) as f:
            v = float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return v if math.isfinite(v) and v >= 0 else None
