"""Warmtebeveiliging: pauzeert het minen als de processor te heet wordt.

Zuivere functies, net als de winstbewaker: temperatuur en tijd komen als
argument binnen, zodat het te testen is.

- 88 graden of meer, 30 seconden achter elkaar: pauzeren.
- 95 graden of meer: meteen pauzeren.
- Verder gaan onder de 75 graden, en nooit binnen 5 minuten na het pauzeren.
"""

LIMIT_C = 88.0
CRITICAL_C = 95.0
RESUME_C = 75.0
HOT_FOR_S = 30
MIN_PAUSE_S = 300
MAX_GAP_S = 60          # langer niet gemeten: het tellen begint opnieuw


def new_state():
    return {"paused": False, "hot_since": None, "paused_at": None, "last": None, "temp": None}


def step(state, temp, now):
    """Eén meting. temp is None als de sensor niet te lezen is.
    Geeft (nieuwe toestand, gebeurtenis): None, 'pause' of 'resume'."""
    s = dict(state)
    last = s["last"]
    if last is not None and (now < last or now - last > MAX_GAP_S):
        s["hot_since"] = None
    s["last"] = now
    s["temp"] = temp

    if s["paused"]:
        if s["paused_at"] is None or now < s["paused_at"]:     # klok teruggezet
            s["paused_at"] = now
        # Niet te lezen: gepauzeerd blijven. We weten niet of het is afgekoeld.
        if temp is not None and temp < RESUME_C and now - s["paused_at"] >= MIN_PAUSE_S:
            s.update(paused=False, paused_at=None, hot_since=None)
            return s, "resume"
        return s, None

    if temp is None or temp < LIMIT_C:
        s["hot_since"] = None
        return s, None
    if s["hot_since"] is None:
        s["hot_since"] = now
    if temp >= CRITICAL_C or now - s["hot_since"] >= HOT_FOR_S:
        s.update(paused=True, paused_at=now, hot_since=None)
        return s, "pause"
    return s, None


def reason(state):
    if not state["paused"]:
        return ""
    t = state["temp"]
    nu = f"nu {t:.0f} °C" if t is not None else "temperatuur nu niet te lezen"
    return (f"Gepauzeerd door de warmtebeveiliging ({nu}). Gaat vanzelf verder onder "
            f"{RESUME_C:.0f} °C, op zijn vroegst na {MIN_PAUSE_S // 60} minuten.")
