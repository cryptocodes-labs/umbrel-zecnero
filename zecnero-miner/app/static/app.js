"use strict";
// Dashboard van Zecnero Miner. Alles wat van de server of de miner komt, gaat
// als platte tekst het scherm op (textContent), nooit als HTML.

const $ = (id) => document.getElementById(id);
const form = $("settings");
let formDirty = false;
let formFilled = false;
let pageVersion = null;
let last = null;          // de laatste status, voor de grafiekjes
let hist = null;          // de laatste geschiedenis

const STATE_TEXT = {
  GESTOPT: ["Gestopt", ""],
  GEPAUZEERD: ["Gepauzeerd", "wait"],
  WACHT_OPSTART: ["Wacht na opstarten", "wait"],
  START: ["Start…", "wait"],
  DRAAIT: ["Draait", "run"],
  WACHT_NA_FOUT: ["Wacht na een fout", "bad"],
  ONBEKEND: ["Onbekend", "bad"],
};

const NODE_TEXT = {
  UIT: ["Uit", ""],
  MAP_FOUT: ["Map niet schrijfbaar", "bad"],
  ADRES_FOUT: ["Adres geweigerd door de node", "bad"],
  START: ["Start…", "wait"],
  SYNC: ["Haalt de keten in", "wait"],
  CONTROLE: ["Controleert", "wait"],
  KLAAR: ["Klaar: solo actief", "run"],
  WACHT: ["Wacht (miner mint via de pool)", "wait"],
  FOUT: ["Fout", "bad"],
  VEROUDERD: ["Verouderd: update nodig", "bad"],
  ONBEKEND: ["Onbekend", "bad"],
};

const BLOCK_CHIP = { "rijp": "rijp", "in de keten": "keten", "ingediend": "ingediend", "geweigerd": "weg", "verweesd": "weg" };

// ------------------------------------------------------------- opmaak
const isNum = (v) => typeof v === "number" && isFinite(v);
function num(v, digits) {
  if (!isNum(v)) return "–";
  return v.toLocaleString("nl-NL", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
// Hashrate als [getal, eenheid], zodat het grote getal en de eenheid apart kunnen.
function hsParts(v) {
  if (!isNum(v)) return ["–", ""];
  if (v >= 1e9) return [num(v / 1e9, 2), "GH/s"];
  if (v >= 1e6) return [num(v / 1e6, 2), "MH/s"];
  if (v >= 1e3) return [num(v / 1e3, 2), "kH/s"];
  return [num(v, 0), "H/s"];
}
function hs(v) { const p = hsParts(v); return p[1] ? p[0] + " " + p[1] : p[0]; }
function diff(v) {
  if (!isNum(v) || v <= 0) return "–";
  if (v >= 1e12) return num(v / 1e12, 2) + " biljoen";
  if (v >= 1e9) return num(v / 1e9, 2) + " miljard";
  if (v >= 1e6) return num(v / 1e6, 2) + " miljoen";
  return num(v, 0);
}
function pct(v) {
  if (!isNum(v)) return "–";
  if (v < 0.001) return "< 0,1 %";
  return num(v * 100, v < 0.1 ? 1 : 0) + " %";
}
function zmr(v) { return isNum(v) ? num(v, 4) + " ZMR" : "–"; }
function eur(v) { return isNum(v) ? "€ " + num(v, 2) : "–"; }
function usd(v, d) { return isNum(v) ? "$ " + num(v, d === undefined ? 2 : d) : "–"; }
function when(ts) {
  if (!isNum(ts) || ts <= 0) return "–";
  return new Date(ts * 1000).toLocaleString("nl-NL", { hour: "2-digit", minute: "2-digit", day: "numeric", month: "short" });
}
function clock(ts) {
  return new Date(ts * 1000).toLocaleTimeString("nl-NL", { hour: "2-digit", minute: "2-digit" });
}
function ago(ts, now) {
  if (!isNum(ts) || ts <= 0 || !isNum(now)) return "–";
  const s = Math.max(0, now - ts);
  if (s < 90) return Math.round(s) + "\u00a0s geleden";
  if (s < 5400) return Math.round(s / 60) + "\u00a0min geleden";
  return num(s / 3600, 1) + "\u00a0uur geleden";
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
  el.hidden = !text;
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

// -------------------------------------------------------- grafiekjes
// Een lijn met een vlak eronder, in een vaste ruimte van 600 breed. De svg
// rekt mee met de breedte van het scherm.
const W = 600;

function chartPaths(points, x0, span, height, lo, hi) {
  const H = height - 4;
  const sx = (t) => Math.max(0, Math.min(W, (t - x0) / span * W));
  const sy = (v) => 2 + H - (hi > lo ? (v - lo) / (hi - lo) : 0.5) * H;
  let line = "", area = "", seg = [];
  const flush = () => {
    if (seg.length === 0) return;
    if (seg.length === 1) seg.push([seg[0][0] + 0.5, seg[0][1]]);
    line += "M" + seg.map((p) => p[0].toFixed(1) + " " + p[1].toFixed(1)).join("L");
    area += "M" + seg[0][0].toFixed(1) + " " + height + "L" + seg.map((p) => p[0].toFixed(1) + " " + p[1].toFixed(1)).join("L") +
      "L" + seg[seg.length - 1][0].toFixed(1) + " " + height + "Z";
    seg = [];
  };
  for (const p of points) {
    if (p.v === null) { flush(); continue; }
    seg.push([sx(p.t), sy(p.v)]);
  }
  flush();
  return [line, area];
}

function drawChart(fig, points, opts) {
  const svg = fig.querySelector("svg");
  const line = svg.querySelector(".line");
  const area = svg.querySelector(".area");
  const height = svg.viewBox.baseVal.height;
  const vals = points.filter((p) => p.v !== null).map((p) => p.v);
  fig.pts = points;
  fig.opts = opts;
  if (vals.length < 2) {
    fig.classList.add("empty");
    line.setAttribute("d", "");
    area.setAttribute("d", "");
    if (!fig.scrubbing) set(opts.readout, opts.emptyText);
    return;
  }
  fig.classList.remove("empty");
  let lo = opts.zero ? 0 : Math.min.apply(null, vals);
  let hi = Math.max.apply(null, vals);
  if (!opts.zero) { const pad = (hi - lo) * 0.15 || hi * 0.05; lo -= pad; hi += pad; }
  else hi = hi * 1.12 || 1;
  const d = chartPaths(points, opts.now - opts.span, opts.span, height, lo, hi);
  line.setAttribute("d", d[0]);
  area.setAttribute("d", d[1]);
  if (!fig.drawn) {
    fig.drawn = true;
    line.setAttribute("pathLength", "1");
    line.classList.add("draw");
    line.addEventListener("animationend", () => {
      line.classList.remove("draw");
      line.removeAttribute("pathLength");
    }, { once: true });
  }
  if (!fig.scrubbing) set(opts.readout, opts.summary(vals));
}

// Tikken of slepen over een grafiek: het dichtstbijzijnde punt.
function scrubbable(fig) {
  const cursor = fig.querySelector(".cursor");
  const show = (ev) => {
    const pts = (fig.pts || []).filter((p) => p.v !== null);
    if (pts.length < 2) return;
    const box = fig.querySelector("svg").getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (ev.clientX - box.left) / box.width));
    const t = fig.opts.now - fig.opts.span + frac * fig.opts.span;
    let best = pts[0];
    for (const p of pts) if (Math.abs(p.t - t) < Math.abs(best.t - t)) best = p;
    const x = (best.t - (fig.opts.now - fig.opts.span)) / fig.opts.span;
    cursor.style.left = (Math.max(0, Math.min(1, x)) * 100) + "%";
    cursor.hidden = false;
    fig.scrubbing = true;
    const ro = $(fig.opts.readout);
    ro.textContent = fig.opts.label(best);
    ro.classList.add("on");
  };
  const hide = () => {
    cursor.hidden = true;
    fig.scrubbing = false;
    $(fig.opts.readout).classList.remove("on");
    if (fig.opts && fig.pts) drawChart(fig, fig.pts, fig.opts);
  };
  fig.addEventListener("pointerdown", show);
  fig.addEventListener("pointermove", (ev) => { if (ev.pointerType === "mouse" || ev.buttons) show(ev); });
  fig.addEventListener("pointerleave", hide);
  fig.addEventListener("pointercancel", hide);
  fig.addEventListener("pointerup", (ev) => { if (ev.pointerType !== "mouse") setTimeout(hide, 2500); });
}

function renderCharts() {
  if (!hist) return;
  const now = hist.now;
  const hsPts = (hist.hs || []).map((r) => ({ t: r[0], v: r[1] }));
  drawChart($("fig-hs"), hsPts, {
    now: now, span: 86400, zero: true, readout: "hs-readout",
    emptyText: "De grafiek vult zich vanzelf: elke 5 minuten een punt.",
    summary: (vals) => {
      const on = vals.filter((v) => v > 0);
      return on.length ? "gemiddeld " + hs(on.reduce((a, b) => a + b, 0) / on.length) + " als hij mint" : "de laatste 24 uur niet gemind";
    },
    label: (p) => "om " + clock(p.t) + ": " + (p.v > 0 ? hs(p.v) : "mint niet"),
  });
  const net = (hist.net || []).map((r) => ({ t: r[0], v: r[1] }));
  const liveT = last && last.network ? (last.network.ts || now) : null;
  if (liveT && isNum(last.network.hashes_per_block) && (net.length === 0 || liveT > net[net.length - 1].t)) {
    net.push({ t: liveT, v: last.network.hashes_per_block });
  }
  // De keten is jong: begint de geschiedenis later dan 7 dagen geleden, dan
  // begint de grafiek bij het eerste punt.
  const week = 7 * 86400;
  const first = net.length ? net[0].t : now - week;
  const span = Math.max(3600, Math.min(week, now - first));
  set("diff-from", span < week - 3600 ? "sinds " + new Date(first * 1000).toLocaleDateString("nl-NL",
    { day: "numeric", month: "short" }) : "7 dagen geleden");
  drawChart($("fig-diff"), net, {
    now: now, span: span, zero: false, readout: "diff-readout",
    emptyText: "Nog geen geschiedenis van de explorer.",
    summary: (vals) => "van " + diff(Math.min.apply(null, vals)) + " tot " + diff(Math.max.apply(null, vals)),
    label: (p) => new Date(p.t * 1000).toLocaleString("nl-NL", { weekday: "short", hour: "2-digit", minute: "2-digit" }) +
      ": " + diff(p.v),
  });
  renderTrend();
}

// Hoeveel de moeilijkheid in 24 uur veranderde.
function renderTrend() {
  const el = $("diff-trend");
  const nw = last && last.network;
  const rows = hist && hist.net ? hist.net : [];
  if (!nw || !isNum(nw.hashes_per_block) || rows.length === 0) { set("diff-trend", "", "trend"); return; }
  const target = (nw.ts || hist.now) - 86400;
  let old = null;
  for (const r of rows) if (r[0] <= target + 3600) old = r;
  if (!old || !isNum(old[1]) || old[1] <= 0 || target - old[0] > 6 * 3600) { set("diff-trend", "", "trend"); return; }
  const change = (nw.hashes_per_block - old[1]) / old[1];
  const sign = change > 0 ? "+" : change < 0 ? "−" : "";
  el.textContent = sign + num(Math.abs(change) * 100, 1) + " % in 24 uur";
  el.className = "trend " + (change > 0.005 ? "up" : change < -0.005 ? "down" : "");
}

// ------------------------------------------------------------ status
function fillForm(s) {
  for (const r of form.querySelectorAll('input[name="mode"]')) r.checked = (r.value === (s.mode === "solo" ? "solo" : "pool"));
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

function renderThreads(d, m) {
  const cpus = isNum(d.cpus) && d.cpus > 0 ? Math.min(d.cpus, 64) : 12;
  let cores = isNum(d.cores) && d.cores > 0 ? Math.min(d.cores, cpus) : cpus;
  const perCore = Math.max(1, Math.round(cpus / cores));
  const used = m && isNum(m.threads) ? m.threads : 0;
  const box = $("threads-cells");
  // Eén kolom per kern; de miner kiest eerst één thread op elke kern.
  if (box.childElementCount !== cores * Math.min(perCore, 2)) {
    box.replaceChildren();
    box.classList.toggle("one-row", perCore === 1);
    for (let c = 0; c < cores; c++) {
      for (let r = 0; r < Math.min(perCore, 2); r++) {
        const cell = document.createElement("span");
        cell.dataset.core = String(c);
        cell.dataset.level = String(r);
        box.appendChild(cell);
      }
    }
  }
  for (const cell of box.children) {
    const c = Number(cell.dataset.core), r = Number(cell.dataset.level);
    cell.className = r * cores + c < used ? "on" : "";
  }
  const setT = m && isNum(m.threads) ? m.threads : d.settings.threads;
  set("threads-txt", (used ? used : setT + " ingesteld") + " van " + cpus +
    (perCore > 1 ? " (" + cores + " kernen)" : ""));
}

function renderTemp(d) {
  const t = d.cpu_temp_c;
  const fill = $("temp-fill");
  if (!isNum(t)) {
    set("temp-txt", "niet te lezen");
    fill.style.width = "0%";
    return;
  }
  set("temp-txt", num(t, 1) + " °C");
  fill.style.width = (Math.max(0, Math.min(1, (t - 30) / 65)) * 100) + "%";
  fill.className = "fill" + (t >= 85 ? " hot" : t >= 75 ? " warm" : "");
}

function render(d) {
  // Na een update is deze pagina verouderd: opnieuw laden, maar niet midden in het typen.
  if (pageVersion === null) pageVersion = d.app_version;
  else if (d.app_version !== pageVersion && !formDirty) { location.reload(); return; }
  last = d;
  const solo = d.settings.mode === "solo";
  set("mode-pill", solo ? "Solo" : "Pool", "pill " + (solo ? "solo" : "pool"));

  const st = STATE_TEXT[d.state] || STATE_TEXT.ONBEKEND;
  set("state", st[0], "state");
  $("state-dot").className = "dot " + st[1];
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

  // De machine
  const m = d.miner && !d.miner_stale ? d.miner : null;
  const sum = m && m.miner ? m.miner : null;
  const hr = sum ? sum.hashrate : [null, null, null];
  const running = d.state === "DRAAIT";
  let big = null, sub = "hashrate, gemiddeld over 15 minuten";
  if (running && isNum(hr[2])) big = hr[2];
  else if (running && isNum(hr[1])) { big = hr[1]; sub = "hashrate over de laatste minuut (het kwartiergemiddelde volgt)"; }
  else if (running && isNum(hr[0])) { big = hr[0]; sub = "hashrate over 10 seconden"; }
  else if (!running) sub = "de miner mint nu niet";
  const parts = hsParts(big);
  set("hr-big", parts[0]);
  set("hr-unit", parts[1]);
  set("hr-sub", sub);
  const connected = sum && typeof sum.pool === "string" ? sum.pool : null;
  const viaNode = !!(connected && d.solo_bridge && connected.indexOf(d.solo_bridge) === 0);
  if (!running) set("via", "", "via");
  else if (viaNode) set("via", "solo via je eigen node", "via node");
  else set("via", solo ? "via de pool (reserve)" : "via de pool", "via");
  renderThreads(d, m);
  renderTemp(d);
  renderDevices(d);

  // Details van de miner
  set("hr10", hs(hr[0])); set("hr60", hs(hr[1])); set("hr15", hs(hr[2]));
  if (sum && typeof sum.shares_good === "number") {
    set("sh-ok", num(sum.shares_good, 0));
    set("sh-bad", typeof sum.shares_total === "number" ? num(Math.max(0, sum.shares_total - sum.shares_good), 0) : "–");
  } else { set("sh-ok", "–"); set("sh-bad", "–"); }
  set("best-now", diff(sum && sum.best_diff));
  set("best-ever", diff(d.best_share) + (d.best_share && d.best_share_ts ? " (" + when(d.best_share_ts) + ")" : ""));
  set("pool", viaNode ? "eigen node (solo)" : (connected || (m && m.pool) || d.settings.pool));
  set("minerver", (d.miner && (d.miner.miner_version || d.miner.miner_version_error)) || "–");
  const h = d.heat;
  set("heat", !h ? "–" : !isNum(d.cpu_temp_c) ? "werkt nu niet" :
    h.paused ? "Gepauzeerd tot onder " + num(h.resume_c, 0) + " °C" : "Pauzeert bij " + num(h.limit_c, 0) + " °C");

  // Moeilijkheid en netwerk
  const c = d.check;
  const nw = d.network || (c && c.network) || null;
  const per = nw && isNum(nw.hashes_per_block) ? nw.hashes_per_block : null;
  set("diff-big", diff(per));
  set("net-hs", nw ? hs(nw.net_hs) : "–");
  set("blocktime", nw && isNum(nw.block_time_s) ? num(nw.block_time_s, 1) + " s" : "–");
  set("height", nw && isNum(nw.height) ? num(nw.height, 0) : "–");
  if (per && isNum(d.best_share)) {
    set("best-vs", "Je beste share ooit kostte " + diff(d.best_share) + " pogingen: " +
      pct(d.best_share / per) + " van een blok. Komt een share boven de moeilijkheid uit, dan is het een blok.");
  } else set("best-vs", "");
  const parts2 = [];
  if (nw && isNum(nw.difficulty)) parts2.push("Op de explorer staat dit als " + num(nw.difficulty, 0) + " (een veelvoud van de laagste moeilijkheid).");
  if (nw) parts2.push("Bron: " + (nw.source || "explorer") + ", bijgewerkt " + ago(nw.ts || (c && c.ts), d.now) + ".");
  if (d.network_error) parts2.push(d.network_error);
  set("diff-explorer", parts2.join(" "));

  // Opbrengst
  const e = c && c.estimate;
  if (e && e.net_eur_day !== null) set("net-day", eur(e.net_eur_day), "big " + (e.net_eur_day < 0 ? "neg" : "pos"));
  else set("net-day", "–", "big");
  set("zmr-day", e ? zmr(e.zmr_day) : "–");
  set("rev-day", e && e.revenue_eur_day !== null ? eur(e.revenue_eur_day) + " (" + usd(e.revenue_usd_day) + ")" : "–");
  set("pow-day", e ? eur(e.power_eur_day) : "–");
  set("own-hs", e ? hs(e.own_hs) + " (" + (c.own_hs_source || "") + ")" : (c ? (c.own_hs_source || "–") : "–"));
  set("price", c && c.price_usd ? usd(c.price_usd, 4) + " (" + c.price_source + ")" : (c ? c.price_source : "–"));
  set("bidask", c && (c.bid_usd || c.ask_usd) ? usd(c.bid_usd, 4) + " / " + usd(c.ask_usd, 4) : "–");
  set("volume", c && isNum(c.volume_usd_24h) ? usd(c.volume_usd_24h, 0) : "–");
  set("fee", c ? num(c.fee_pct, 2) + " % (" + c.fee_source + ")" : "–");
  set("share", e ? num(e.share * 100, 5) + " %" : "–");
  set("est-time", c ? "Schatting van " + when(c.ts) + ". Geen belofte: koers, moeilijkheid en geluk veranderen steeds." : "Nog geen schatting gemaakt.");

  // Winstbewaker
  const g = d.guard || {};
  set("guard-state", g.paused ? "Gepauzeerd" : "Waakt");
  set("guard-neg", num(g.hours_negative || 0, 1) + " uur");
  set("guard-hours", d.settings.guard_hours + " uur verlies");
  set("guard-auto", d.settings.auto_resume ? "Aan" : "Uit");
  set("guard-last", when(g.last_check));
  set("guard-next", when(g.next_check));
  set("guard-reason", g.reason || "");

  // Pool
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
  set("minpay", c && c.pool && isNum(c.pool.min_payout_zmr) ? zmr(c.pool.min_payout_zmr) : "–");
  set("net-source", c && c.network ? "Netwerkcijfers voor de schatting: " + c.network.source + "." : "");

  renderNode(d, viaNode);

  set("addr-saved", d.settings.address || "nog geen adres");
  set("ntfy-state", d.settings.ntfy_set ? "(nu ingesteld)" : "(nu niet ingesteld)");
  if (!formFilled || !formDirty) fillForm(d.settings);

  set("log", d.miner && d.miner.log ? d.miner.log.join("\n") : "");
  set("foot", "Zecnero Miner " + d.app_version + ", bijgewerkt " + when(d.now));
  renderCharts();
}

// ---------------------------------------------------------- apparaten
// Deze Umbrel (eigen meting) en de andere apparaten op hetzelfde adres, zoals
// de pool ze ziet. De namen komen van buiten: alleen als tekst op het scherm.
function deviceRow(color, name, chip, sub, value, off) {
  const li = document.createElement("li");
  if (off) li.className = "off";
  const swatch = document.createElement("span");
  swatch.className = "swatch" + (color ? " " + color : "");
  const main = document.createElement("div");
  const title = document.createElement("p");
  title.className = "dev-name";
  const label = document.createElement("span");
  label.textContent = name;
  title.appendChild(label);
  if (chip) {
    const c = document.createElement("span");
    c.className = "chip " + chip[1];
    c.textContent = chip[0];
    title.appendChild(c);
  }
  const line = document.createElement("p");
  line.className = "dev-sub";
  line.textContent = sub;
  main.append(title, line);
  const hsEl = document.createElement("p");
  hsEl.className = "dev-hs";
  hsEl.textContent = value;
  li.append(swatch, main, hsEl);
  return li;
}

function renderDevices(d) {
  const v = d.devices;
  $("devices").hidden = !v;
  if (!v) return;
  const list = $("dev-list");
  const bar = $("dev-bar");
  list.replaceChildren();
  bar.replaceChildren();
  const parts = [];

  // Deze Umbrel: altijd bovenaan, met de eigen meting.
  const me = v.this || {};
  const meHs = me.running && isNum(me.hashrate) && me.hashrate > 0 ? me.hashrate : null;
  const mode = me.via === "solo" ? ["Solo", "solo"] : me.via === "pool" ? ["Pool", "pool"] : null;
  list.appendChild(deviceRow(me.running ? "c0" : "", "Deze Umbrel", me.running ? mode : null,
    me.running ? "gemeten op de Umbrel zelf" : "mint nu niet", meHs !== null ? hs(meHs) : "–", !me.running));
  if (meHs !== null) parts.push([meHs, "c0"]);

  // De andere apparaten, zoals de pool ze ziet.
  let active = me.running ? 1 : 0;
  let colors = 0;
  for (const w of v.others || []) {
    const h1 = isNum(w.hashrate_1h) && w.hashrate_1h > 0 ? w.hashrate_1h : null;
    const h = h1 !== null ? h1 : (isNum(w.hashrate) && w.hashrate > 0 ? w.hashrate : null);
    if (!w.active) {
      const sub = !v.fresh ? "geen recente cijfers van de pool" :
        isNum(w.last_share) ? "mint niet, laatste share " + ago(w.last_share, d.now) : "mint niet";
      list.appendChild(deviceRow("", w.name, null, sub, "–", true));
      continue;
    }
    active++;
    const color = "c" + (1 + (colors++ % 3));
    let sub = h === null ? "verbonden met de pool, nog geen share" :
      h1 !== null ? "gemiddeld over 1 uur, volgens de pool" : "net begonnen, schatting van de pool";
    if (isNum(w.last_share)) sub += "; laatste share " + ago(w.last_share, d.now);
    list.appendChild(deviceRow(color, w.name, ["Pool", "pool"], sub, h !== null ? hs(h) : "–", false));
    if (h !== null) parts.push([h, color]);
  }

  // Samen, en wie hoeveel bijdraagt.
  set("dev-total", isNum(v.total_hs) ? hs(v.total_hs) : "–");
  set("dev-count", active === 0 ? "er mint nu geen apparaat" : active === 1 ? "van 1 apparaat" :
    "samen, van " + active + " apparaten");
  for (const [h, color] of parts) {
    const seg = document.createElement("span");
    seg.className = color;
    seg.style.flexGrow = String(h);
    bar.appendChild(seg);
  }

  let note;
  if (!v.available) {
    note = !d.settings.address ? "Vul je uitbetaaladres in; dan zie je hier ook je andere apparaten die op dat adres minen." :
      "Andere apparaten zijn alleen te zien bij de pool van Zecnero (pool.zecnero.org).";
  } else if (!isNum(v.ts)) {
    note = v.error || "De app vraagt de pool zo welke apparaten nog meer op je adres minen.";
  } else {
    note = v.error ? v.error + " " : "";
    if (!v.fresh) note += "De cijfers van de pool zijn van " + ago(v.ts, d.now) + ".";
    else if (!(v.others || []).length) note += "De pool ziet geen ander apparaat op je adres. Mint je ook op een ander " +
      "apparaat, met hetzelfde adres en een eigen naam, dan zie je het hier binnen 5 minuten.";
    else note += "Andere apparaten zie je via de pool (bijgewerkt " + ago(v.ts, d.now) + "). Het saldo hoort bij " +
      "je adres: de pool splitst het niet uit per apparaat.";
  }
  set("dev-note", note);
}

function gate(id, state, text) {
  const li = $(id);
  li.className = state;
  if (text) li.textContent = text;
}

function renderNode(d, viaNode) {
  const solo = d.settings.mode === "solo";
  $("solo-card").hidden = !solo;
  $("node-logs").hidden = !solo;
  if (!solo) return;
  const n = d.node && !d.node_stale ? d.node : null;
  const st = n ? (NODE_TEXT[n.state] || NODE_TEXT.ONBEKEND) : ["Geen status", "bad"];
  set("node-state", st[0], st[1]);
  set("node-reason", n ? (n.reason || "") : "De node-container geeft geen recente status.");

  const so = d.solo_live || (d.check && d.check.solo);
  set("solo-chance", so ? pct(so.chance_day) : "–");
  set("solo-every", so ? num(so.days_per_block, 1) : "–");
  set("solo-30", so ? pct(so.chance_30d) : "–");

  const behind = n && isNum(n.est_height) && isNum(n.height) && n.est_height > n.height + 2;
  set("node-tip", n && isNum(n.tip_age_s) ? (n.tip_age_s < 90 ? n.tip_age_s + " s oud" :
    Math.round(n.tip_age_s / 60) + " min oud") : "–");
  set("node-shares", n ? num(n.shares || 0, 0) + (n.last_login ? ", verbonden " + ago(n.last_login, d.now) : "") : "–");
  set("node-version", n ? (n.node_version || "–").replace("zecnerod ", "") + " / " +
    (n.bridge_version || "–").replace("zecnero-bridge ", "") : "–");

  // De controles, in de volgorde waarin de bewaker ze doet. Grijs: nog niet aan de beurt.
  const on = !!(n && n.node_running);
  const ex = n && n.explorer;
  gate("gate-sync", !n ? "bad" : !on ? "" : behind || n.state === "SYNC" || n.state === "START" ? "wait" : "ok",
    n && isNum(n.height) ? (behind ? "De node haalt de keten in: blok " + num(n.height, 0) + " van ongeveer " +
      num(n.est_height, 0) : "De node is bij met de keten (blok " + num(n.height, 0) + ")") : "De node is bij met de keten");
  gate("gate-peers", !on ? "" : isNum(n.peers) && n.peers >= 2 ? "ok" : "wait",
    on && isNum(n.peers) ? n.peers + " verbindingen met andere nodes" : "Genoeg verbindingen met andere nodes");
  gate("gate-explorer", !on || !ex ? "" : ex.ok === true ? "ok" : ex.ok === false ? "bad" : "wait",
    !ex ? "Zelfde keten als de explorer" : ex.ok === true ? "Zelfde keten als de explorer (" + ago(ex.ts, d.now) + ")" :
      ex.ok === false ? "Andere keten dan de explorer: " + (ex.note || "") : "Zelfde keten als de explorer: " + (ex.note || "nog niet vergeleken"));
  gate("gate-template", !on ? "" : isNum(n.template_s) ? "ok" : "wait",
    on && isNum(n.template_s) ? "Proefblok goedgekeurd in " + num(n.template_s, 1) + " s (" + ago(n.template_ts, d.now) + ")" :
      "Proefblok goedgekeurd");
  gate("gate-bridge", !on ? "" : n.bridge_running ? "ok" : "wait",
    on && n.bridge_running ? "Brug voor de miner staat aan sinds " + clock(n.bridge_since) : "Brug voor de miner staat aan");
  gate("gate-via", !on ? "" : viaNode ? "ok" : n.bridge_running ? "wait" : "",
    viaNode ? "De miner mint via de eigen node" : "De miner mint via de eigen node (nu nog via de pool)");

  const list = $("solo-blocks");
  list.replaceChildren();
  const blocks = n && n.blocks ? n.blocks.slice(-10).reverse() : [];
  if (blocks.length === 0) {
    const li = document.createElement("li");
    li.className = "none";
    li.textContent = "Nog geen blok gevonden.";
    list.appendChild(li);
  }
  for (const b of blocks) {
    const li = document.createElement("li");
    const left = document.createElement("span");
    left.textContent = "Blok " + num(b.height, 0) + (isNum(b.conf) ? ", " + b.conf + " bevestigingen" : "") +
      (b.ts ? ", " + when(b.ts) : "");
    const chip = document.createElement("span");
    chip.className = "chip " + (BLOCK_CHIP[b.status] || "");
    chip.textContent = b.status;
    li.append(left, chip);
    list.appendChild(li);
  }
  set("node-log", n && n.log ? n.log.join("\n") : "");
  set("bridge-log", n && n.bridge_log ? n.bridge_log.join("\n") : "");
}

// --------------------------------------------------------------- laden
async function load() {
  try {
    const r = await fetch("/api/status", { cache: "no-store" });
    render(await r.json());
  } catch (e) {
    set("state", "Geen verbinding", "state");
    $("state-dot").className = "dot bad";
  }
}

async function loadHistory() {
  try {
    const r = await fetch("/api/history", { cache: "no-store" });
    hist = await r.json();
    renderCharts();
  } catch (e) { /* de grafiek wacht op de volgende keer */ }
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
  setTimeout(() => { load(); loadHistory(); }, 6000);
});

form.addEventListener("input", () => { formDirty = true; });
form.pool.addEventListener("change", () => {
  // Een vingerafdruk hoort bij één pool: bij een andere pool leegmaken.
  form.pool_fingerprint.value = "";
});
form.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  for (const el of form.querySelectorAll("[data-err]")) el.textContent = "";
  const mode = form.querySelector('input[name="mode"]:checked');
  const body = {
    mode: mode ? mode.value : "pool",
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

scrubbable($("fig-hs"));
scrubbable($("fig-diff"));
load();
loadHistory();
setInterval(load, 5000);
setInterval(loadHistory, 60000);
