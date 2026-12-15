"""Korte geschiedenis van de eigen hashrate, voor het grafiekje op het dashboard.

Elke 5 minuten één punt, de laatste 24 uur, dus hooguit 288 punten. Wat van
schijf komt, wordt gecontroleerd voordat het gebruikt wordt: een kapot of vreemd
bestand geeft gewoon een lege grafiek, nooit een fout. (De geschiedenis van de
moeilijkheid komt niet van hier maar van de explorer.)
"""

import math

HS_EVERY_S = 300
HS_KEEP_S = 24 * 3600
# Een meting die net iets te vroeg komt (de lus loopt per 5 s) telt toch.
SLACK_S = 30
MAX_VALUE = 1e30


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _value(x):
    """Een meetwaarde: getal >= 0, of None voor 'onbekend' (een gat in de lijn).
    False betekent: ongeldig."""
    if x is None:
        return None
    return float(x) if _num(x) and 0 <= x < MAX_VALUE else False


def clean_rows(rows, now, keep_s):
    """Alleen rijen [tijd, waarde] met een redelijke tijd, oplopend, zonder dubbele."""
    out = []
    if not isinstance(rows, list):
        return out
    for row in rows[-2000:]:
        if not isinstance(row, list) or len(row) != 2 or not _num(row[0]):
            continue
        ts = int(row[0])
        if not (now - keep_s <= ts <= now + 300):
            continue
        v = _value(row[1])
        if v is False:
            continue
        if out and ts <= out[-1][0]:
            continue
        out.append([ts, v])
    return out


class History:
    def __init__(self):
        self.hs = []        # [tijd, hashrate of None]

    @classmethod
    def load(cls, obj, now):
        h = cls()
        if isinstance(obj, dict):
            h.hs = clean_rows(obj.get("hs"), now, HS_KEEP_S)
        return h

    def to_json(self):
        return {"v": 1, "hs": self.hs}

    def add_hs(self, now, value):
        """Geeft True als er een punt bij kwam (en het dus bewaard moet worden)."""
        v = _value(value)
        if v is False:
            return False
        if self.hs and now - self.hs[-1][0] < HS_EVERY_S - SLACK_S:
            return False
        self.hs.append([int(now), v])
        self.hs = [r for r in self.hs if r[0] >= now - HS_KEEP_S]
        return True
