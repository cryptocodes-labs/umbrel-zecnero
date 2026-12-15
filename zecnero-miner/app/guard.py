"""Winstbewaker: pauzeert als de schatting te lang onder nul staat.

Zuivere functies op een klein toestandje (een dict dat bewaard wordt). Geen
klok en geen netwerk hier: de tijd komt als argument binnen, zodat het te
testen is.
"""

# Zit er meer dan dit tussen twee controles (Umbrel uit geweest, app gestopt),
# dan begint het tellen opnieuw: over die tussentijd weten we niets.
MAX_GAP_S = 3 * 3600


def new_state():
    return {
        "paused": False,       # door de winstbewaker gepauzeerd
        "reason": "",          # uitleg voor het dashboard
        "neg_since": None,     # sinds wanneer de schatting onafgebroken onder nul staat
        "last_check": None,    # tijdstip van de laatste controle
        "last_net_usd": None,  # laatste netto schatting in dollars per dag
        "paused_at": None,
    }


def sanitize(state):
    """Maak van iets dat uit een bestand komt weer een geldig toestandje."""
    out = new_state()
    if not isinstance(state, dict):
        return out
    if isinstance(state.get("paused"), bool):
        out["paused"] = state["paused"]
    if isinstance(state.get("reason"), str):
        out["reason"] = state["reason"][:300]
    for k in ("neg_since", "last_check", "last_net_usd", "paused_at"):
        v = state.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf"):
            out[k] = float(v)
    return out


def step(state, net_usd, now, hours, auto_resume):
    """Eén controle.

    net_usd: netto schatting in dollars per dag, of None als die niet te maken
             was (bron weg, nog geen hashrate). None telt niet mee als verlies.
    Geeft (nieuwe toestand, gebeurtenis); gebeurtenis is None, 'pause' of 'resume'.
    """
    s = sanitize(state)
    event = None
    last = s["last_check"]
    if last is not None and (now - last > MAX_GAP_S or now < last):
        s["neg_since"] = None
    s["last_check"] = float(now)

    if net_usd is None:
        return s, None

    s["last_net_usd"] = float(net_usd)

    if net_usd < 0:
        if s["neg_since"] is None:
            s["neg_since"] = float(now)
        if not s["paused"] and now - s["neg_since"] >= hours * 3600:
            s["paused"] = True
            s["paused_at"] = float(now)
            s["reason"] = (f"Gepauzeerd door de winstbewaker: de schatting staat al "
                           f"{hours} uur onder nul (stroom kost meer dan het minen opbrengt).")
            event = "pause"
        elif s["paused"]:
            s["reason"] = ("Gepauzeerd door de winstbewaker: de schatting staat onder nul "
                           "(stroom kost meer dan het minen opbrengt).")
        return s, event

    # netto nul of positief
    s["neg_since"] = None
    if s["paused"]:
        if auto_resume:
            s["paused"] = False
            s["paused_at"] = None
            s["reason"] = ""
            event = "resume"
        else:
            s["reason"] = ("Gepauzeerd door de winstbewaker. De schatting is weer positief; "
                           "automatisch hervatten staat uit. Klik op Start om verder te gaan.")
    return s, event


def manual_start(state):
    """De gebruiker klikt op Start: de pauze vervalt en het tellen begint opnieuw."""
    s = sanitize(state)
    s["paused"] = False
    s["paused_at"] = None
    s["reason"] = ""
    s["neg_since"] = None
    return s


def hours_negative(state, now):
    s = sanitize(state)
    if s["neg_since"] is None:
        return 0.0
    return max(0.0, (now - s["neg_since"]) / 3600.0)
