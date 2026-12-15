"use strict";
// Dashboard van Zecnero Miner. Alles wat van de server of de miner komt, gaat
// als platte tekst het scherm op (textContent), nooit als HTML.

const $ = (id) => document.getElementById(id);
const form = $("settings");
let formDirty = false;
let formFilled = false;
let pageVersion = null;

const STATE_TEXT = {
  GESTOPT: ["Gestopt", ""],
  GEPAUZEERD: ["Gepauzeerd", "wait"],
  WACHT_OPSTART: ["Wacht na opstarten", "wait"],
  START: ["Start…", "wait"],
  DRAAIT: ["Draait", "run"],
  WACHT_NA_FOUT: ["Wacht na een fout", "bad"],
  ONBEKEND: ["Onbekend", "bad"],
};

function num(v, digits) {
  if (typeof v !== "number" || !isFinite(v)) return "–";
  return v.toLocaleString("nl-NL", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
function hs(v) {
  if (typeof v !== "number" || !isFinite(v)) return "–";
  if (v >= 1e9) return num(v / 1e9, 2) + " GH/s";
  if (v >= 1e6) return num(v / 1e6, 2) + " MH/s";
  if (v >= 1e3) return num(v / 1e3, 2) + " kH/s";
  return num(v, 0) + " H/s";
}
function diff(v) {
  if (typeof v !== "number" || !isFinite(v) || v <= 0) return "–";
  if (v >= 1e9) return num(v / 1e9, 2) + " miljard";
  if (v >= 1e6) return num(v / 1e6, 2) + " miljoen";
  return num(v, 0);
}
function zmr(v) { return (typeof v === "number" && isFinite(v)) ? num(v, 4) + " ZMR" : "–"; }
function eur(v) { return (typeof v === "number" && isFinite(v)) ? "€ " + num(v, 2) : "–"; }
function usd(v, d) { return (typeof v === "number" && isFinite(v)) ? "$ " + num(v, d === undefined ? 2 : d) : "–"; }
function when(ts) {
  if (typeof ts !== "number" || !isFinite(ts) || ts <= 0) return "–";
  return new Date(ts * 1000).toLocaleString("nl-NL", { hour: "2-digit", minute: "2-digit", day: "numeric", month: "short" });
}
function set(id, text, cls) {
  const el = $(id);
  el.textContent = text;
  if (cls !== undefined) el.className = cls;
}

function flash(text, bad) {
  const el = $("flash");
  el.textContent = text;
  el.className = "flash" + (bad ? " bad" : "");
  el.hidden = false;
  clearTimeout(flash.t);
  flash.t = setTimeout(() => { el.hidden = true; }, 8000);
}

async function post(path, body) {
  let r;
  try {
    r = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-ZMR-Dashboard": "1" },
      body: JSON.stringify(body || {}),
    });
  } catch (e) {
    return { ok: false, msg: "Geen verbinding met de app." };
  }
  try { return await r.json(); } catch (e) { return { ok: false, msg: "Onverwacht antwoord (" + r.status + ")." }; }
}

function fillForm(s) {
  form.address.value = s.address || "";
  form.pool.value = s.pool || "";
  form.pool_tls.checked = !!s.pool_tls;
  form.pool_fingerprint.value = s.pool_fingerprint || "";
  form.threads.value = s.threads;
  form.watts.value = String(s.watts).replace(".", ",");
  form.kwh_eur.value = String(s.kwh_eur).replace(".", ",");
  form.eur_usd.value = String(s.eur_usd).replace(".", ",");
  form.guard_hours.value = s.guard_hours;
  form.auto_resume.checked = !!s.auto_resume;
  form.manual_price_usd.value = String(s.manual_price_usd).replace(".", ",");
  form.ntfy_topic.value = "";
  form.ntfy_clear.checked = false;
  formFilled = true;
  formDirty = false;
}

function render(d) {
  // Na een update is deze pagina verouderd: opnieuw laden, maar niet midden in het typen.
  if (pageVersion === null) pageVersion = d.app_version;
  else if (d.app_version !== pageVersion && !formDirty) { location.reload(); return; }
  const st = STATE_TEXT[d.state] || STATE_TEXT.ONBEKEND;
  set("state", st[0], "state " + st[1]);
  set("reason", d.reason || "");
  $("btn-start").disabled = d.armed && !(d.guard && d.guard.paused);
  $("btn-stop").disabled = !d.armed;

  const notes = $("notes");
  notes.replaceChildren();
  const all = (d.notes || []).concat((d.check && d.check.notes) || []);
  if (d.check && d.check.volume_warning === true) {
    all.push("Dunne markt: het 24-uursvolume (" + usd(d.check.volume_usd_24h, 0) +
      ") is minder dan 10% van wat het netwerk per dag aan nieuwe munten maakt (" +
      usd(d.check.network_production_usd_day, 0) + "). Verkopen tegen de getoonde prijs lukt waarschijnlijk niet.");
  }
  for (const t of all) {
    const li = document.createElement("li");
    li.textContent = t;
    notes.appendChild(li);
  }

  const m = d.miner && !d.miner_stale ? d.miner : null;
  const sum = m && m.miner ? m.miner : null;
  const hr = sum ? sum.hashrate : [null, null, null];
  set("hr10", hs(hr[0])); set("hr60", hs(hr[1])); set("hr15", hs(hr[2]));
  if (sum && typeof sum.shares_good === "number") {
    set("sh-ok", num(sum.shares_good, 0));
    set("sh-bad", typeof sum.shares_total === "number" ? num(Math.max(0, sum.shares_total - sum.shares_good), 0) : "–");
  } else { set("sh-ok", "–"); set("sh-bad", "–"); }
  set("best-now", diff(sum && sum.best_diff));
  set("best-ever", diff(d.best_share) + (d.best_share && d.best_share_ts ? " (" + when(d.best_share_ts) + ")" : ""));
  set("threads", m && m.threads ? String(m.threads) : String(d.settings.threads) + " (ingesteld)");
  set("pool", (m && m.pool) || d.settings.pool);
  set("minerver", (d.miner && (d.miner.miner_version || d.miner.miner_version_error)) || "–");
  set("temp", typeof d.cpu_temp_c === "number" ? num(d.cpu_temp_c, 1) + " °C" : "niet te lezen");
  const h = d.heat;
  set("heat", !h ? "–" : typeof d.cpu_temp_c !== "number" ? "werkt nu niet" :
    h.paused ? "Gepauzeerd tot onder " + num(h.resume_c, 0) + " °C" : "Pauzeert bij " + num(h.limit_c, 0) + " °C");

  const c = d.check;
  const e = c && c.estimate;
  set("zmr-day", e ? zmr(e.zmr_day) : "–");
  set("rev-day", e && e.revenue_eur_day !== null ? eur(e.revenue_eur_day) + " (" + usd(e.revenue_usd_day) + ")" : "–");
  set("pow-day", e ? eur(e.power_eur_day) : "–");
  if (e && e.net_eur_day !== null) {
    set("net-day", eur(e.net_eur_day), e.net_eur_day < 0 ? "neg" : "pos");
  } else { set("net-day", "–", ""); }
  set("own-hs", e ? hs(e.own_hs) + " (" + (c.own_hs_source || "") + ")" : (c ? (c.own_hs_source || "–") : "–"));
  set("price", c && c.price_usd ? usd(c.price_usd, 4) + " (" + c.price_source + ")" : (c ? c.price_source : "–"));
  set("bidask", c && (c.bid_usd || c.ask_usd) ? usd(c.bid_usd, 4) + " / " + usd(c.ask_usd, 4) : "–");
  set("volume", c && typeof c.volume_usd_24h === "number" ? usd(c.volume_usd_24h, 0) : "–");
  set("fee", c ? num(c.fee_pct, 2) + " % (" + c.fee_source + ")" : "–");
  set("est-time", c ? "Schatting van " + when(c.ts) + ". Geen belofte: koers, moeilijkheid en geluk veranderen steeds." : "Nog geen schatting gemaakt.");

  const g = d.guard || {};
  set("guard-state", g.paused ? "Gepauzeerd" : "Waakt");
  set("guard-neg", num(g.hours_negative || 0, 1) + " uur");
  set("guard-hours", d.settings.guard_hours + " uur verlies");
  set("guard-auto", d.settings.auto_resume ? "Aan" : "Uit");
  set("guard-last", when(g.last_check));
  set("guard-next", when(g.next_check));
  set("guard-reason", g.reason || "");

  const n = c && c.network;
  set("net-hs", n ? hs(n.net_hs) : "–");
  set("blocktime", n ? num(n.block_time_s, 1) + " s (doel 75 s)" : "–");
  set("height", n && typeof n.height === "number" ? num(n.height, 0) : "–");
  set("share", e ? num(e.share * 100, 5) + " %" : "–");
  set("net-source", n ? "Bron: " + n.source + "." : "");
  const a = d.pool_account;
  if (!d.official_pool) {
    set("bal", "deze pool heeft geen bekende koppeling");
    set("immature", "–"); set("inflight", "–"); set("paid", "–");
  } else {
    set("bal", a ? zmr(a.balance_zmr) : "–");
    set("immature", a ? zmr(a.immature_zmr) : "–");
    set("inflight", a ? zmr(a.in_flight_zmr) : "–");
    set("paid", a ? zmr(a.paid_zmr) : "–");
  }
  set("minpay", c && c.pool && typeof c.pool.min_payout_zmr === "number" ? zmr(c.pool.min_payout_zmr) : "–");

  set("addr-saved", d.settings.address || "nog geen adres");
  set("ntfy-state", d.settings.ntfy_set ? "(nu ingesteld)" : "(nu niet ingesteld)");
  if (!formFilled || !formDirty) fillForm(d.settings);

  set("log", d.miner && d.miner.log ? d.miner.log.join("\n") : "");
  set("foot", "Zecnero Miner " + d.app_version + " · bijgewerkt " + when(d.now));
}

async function load() {
  try {
    const r = await fetch("/api/status", { cache: "no-store" });
    render(await r.json());
  } catch (e) {
    set("state", "Geen verbinding", "state bad");
  }
}

$("btn-start").addEventListener("click", async () => {
  const r = await post("/api/start");
  flash(r.msg || "", !r.ok);
  load();
});
$("btn-stop").addEventListener("click", async () => {
  const r = await post("/api/stop");
  flash(r.msg || "", !r.ok);
  load();
});
$("btn-refresh").addEventListener("click", async () => {
  const r = await post("/api/refresh");
  flash(r.msg || "", !r.ok);
  setTimeout(load, 6000);
});

form.addEventListener("input", () => { formDirty = true; });
form.pool.addEventListener("change", () => {
  // Een vingerafdruk hoort bij één pool: bij een andere pool leegmaken.
  form.pool_fingerprint.value = "";
});
form.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  for (const el of form.querySelectorAll("[data-err]")) el.textContent = "";
  const body = {
    address: form.address.value,
    pool: form.pool.value,
    pool_tls: form.pool_tls.checked,
    pool_fingerprint: form.pool_fingerprint.value,
    threads: form.threads.value,
    watts: form.watts.value,
    kwh_eur: form.kwh_eur.value,
    eur_usd: form.eur_usd.value,
    guard_hours: form.guard_hours.value,
    auto_resume: form.auto_resume.checked,
    manual_price_usd: form.manual_price_usd.value,
  };
  if (form.ntfy_clear.checked) body.ntfy_topic = "";
  else if (form.ntfy_topic.value.trim() !== "") body.ntfy_topic = form.ntfy_topic.value;
  const r = await post("/api/settings", body);
  set("save-msg", r.msg || "");
  if (r.ok) {
    formDirty = false;
    formFilled = false;
  } else if (r.errors) {
    for (const key of Object.keys(r.errors)) {
      const el = form.querySelector('[data-err="' + key + '"]');
      if (el) el.textContent = r.errors[key];
    }
  }
  load();
});

load();
setInterval(load, 5000);
