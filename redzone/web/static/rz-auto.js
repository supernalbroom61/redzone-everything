/* RedZone Everything — one Auto switch per game, the same everywhere.
   Each game that isn't over gets:
     - an Auto switch: on = Auto may switch to it by itself; off = it won't (you can still watch it yourself);
     - a star: Must watch (the TV goes there whenever it's close). Starring a game turns its Auto switch on.
   These replace the old Must watch / Auto / Skip buttons. The Auto list sheet (home screen) shows every game
   with its switch, plus "Every game" and "None" to start over. */

import { app, ACTIONS, CHANGES, hooks, attr, esc, num, games, status, phase, fmtStart, vibrate } from "./rz-core.js?v=40";
import { icon, logo, leagueImg } from "./rz-ui.js?v=40";
import { openSheet, sheetById, toast } from "./rz-sheet.js?v=40";
import { api } from "./rz-api.js?v=40";

const isOn = (g) => (g.auto_on === undefined ? !g.muted : !!g.auto_on);

/** The star + Auto switch. Safe inside a tappable card: taps on it don't open the game. */
export function autoCtl(g, { label = true } = {}) {
  if (!g || phase(g) === "post") return "";
  const on = isOn(g), must = !!g.boosted && on, name = g.league === "golf" ? g.event || g.matchup : g.matchup;
  return `<span class="ac ${on ? "on" : ""}" data-act="stop">
    <button class="ac-star" data-act="g-must" data-gid="${attr(g.id)}" aria-pressed="${must}" aria-label="Must watch ${attr(name)}" title="Must watch">${icon("star", must ? "ico--fill" : "")}</button>
    <label class="ac-sw">${label ? `<span class="ac-lbl">Auto</span>` : ""}<span class="switch switch--sm"><input type="checkbox" data-change="g-auto" data-gid="${attr(g.id)}" ${on ? "checked" : ""} aria-label="Auto can switch to ${attr(name)}"><span></span></span></label>
  </span>`;
}

async function send(action, gid, value) {
  try {
    const r = await api("/api/action", { body: { action, game_id: gid, value } });
    if (r && r.ok === false) toast(r.message || "Didn't work", "warn"); else toast((r && r.message) || "Done", "ok");
  } catch (e) { toast(e.message, "error"); }
}
const refresh = () => { hooks.renderScreen(app.tab); const s = sheetById("autolist"); if (s) s.update(); };

ACTIONS["stop"] = () => {};
CHANGES["g-auto"] = (el) => {
  const g = games().find((x) => x.id === el.dataset.gid);
  if (!g) return;
  g.auto_on = el.checked;
  g.muted = !el.checked && g.muted;
  if (!el.checked) g.boosted = false;
  vibrate(10); refresh();
  send("auto", g.id, el.checked);
};
ACTIONS["g-must"] = (el) => {
  const g = games().find((x) => x.id === el.dataset.gid);
  if (!g) return;
  const v = !(g.boosted && isOn(g));
  g.boosted = v;
  if (v) { g.auto_on = true; g.muted = false; }
  vibrate(12); refresh();
  send("must", g.id, v);
};

/* ---------- the Auto list: every game with its switch ---------- */
export function autoListButton(S) {
  const A = (S && S.autopilot) || {};
  const live = num(A.live), on = num(A.live_on);
  const txt = A.everything || !live ? "All games" : `${on} of ${live} live`;
  return `<button class="al-open" data-act="open-autolist" aria-label="Auto list: ${attr(txt)}">${icon("autopilot")}<span class="al-t"><small>Auto list</small><b>${esc(txt)}</b></span></button>`;
}
ACTIONS["open-autolist"] = () => openSheet({ id: "autolist", live: true, label: "Auto list", render: autoSheet });

function chanChip(g) {
  if (g.league === "golf" && !(g.where && g.where.tunable)) return "";
  const w = g.where || {};
  const ok = !!w.tunable;
  const label = ok ? String(w.label || "").replace(/\s*\((event link|channel|opens Prime)[^)]*\)\s*/gi, " ").trim() : (w.label && w.label !== "unknown" ? "Pick a channel" : "Pick a channel");
  return `<button class="al-ch ${ok ? "" : "al-ch--warn"}" data-act="set-channel" data-gid="${attr(g.id)}">${icon("tv")}<span class="ell">${esc(label)}</span>${icon("chevron-right")}</button>`;
}

function row(g) {
  const live = phase(g) === "live", st = status(g);
  const name = g.league === "golf" ? esc(g.event || g.matchup)
    : `${logo(g.away, { size: 24 })}<b>${esc(g.away && g.away.abbr)}</b><span class="muted">@</span>${logo(g.home, { size: 24 })}<b>${esc(g.home && g.home.abbr)}</b>`;
  return `<div class="al-row ${isOn(g) ? "on" : ""}" data-key="al:${attr(g.id)}">
    <span class="al-lg">${leagueImg(g.league)}</span>
    <div class="grow"><div class="al-teams">${name}${g.on_now ? `<span class="al-now">On TV</span>` : ""}</div>
      <div class="t2 muted ell">${live ? `<i class="live-dot"></i> ${esc(st.text || "Live")}` : esc(fmtStart(g.start_time) || st.text)}</div>
      ${chanChip(g)}</div>
    ${autoCtl(g, { label: false })}</div>`;
}
/* Sections by league, in the home screen's order. Soccer splits by competition when the game says which. */
const LG_ORDER = ["nfl", "ncaaf", "nba", "ncaam", "ncaaw", "nhl", "mlb", "soccer", "golf"];
const LG_ABBR = { nfl: "NFL", ncaaf: "NCAAF", nba: "NBA", ncaam: "NCAAM", ncaaw: "NCAAW", nhl: "NHL", mlb: "MLB", soccer: "Soccer", golf: "PGA" };
const SOCCER_ABBR = [[/premier league/i, "EPL"], [/champions league/i, "UCL"], [/major league soccer|\bmls\b/i, "MLS"],
  [/la ?liga/i, "LALIGA"], [/serie a/i, "SERIE A"], [/bundesliga/i, "BUND"], [/europa/i, "UEL"]];
function lgKey(g) {
  if (g.league === "soccer") {
    const t = `${g.tournament || ""} ${g.event || ""}`;
    const hit = SOCCER_ABBR.find(([re]) => re.test(t));
    if (hit) return `soccer:${hit[1]}`;
  }
  return g.league;
}
const lgLabel = (k) => (k.startsWith("soccer:") ? k.slice(7) : LG_ABBR[k] || String(k).toUpperCase());
const lgRank = (k) => { const i = LG_ORDER.indexOf(k.split(":")[0]); return (i < 0 ? 99 : i) * 10 + (k.includes(":") ? 1 : 0); };

function section(k, list) {
  const live = list.filter((g) => phase(g) === "live").sort((a, b) => num(b.score) - num(a.score));
  const later = list.filter((g) => phase(g) !== "live").sort((a, b) => num(a.start_time) - num(b.start_time));
  const on = list.filter(isOn).length, all = on === list.length, lg = k.split(":")[0];
  return `<div class="al-lg-sec" data-key="alsec:${attr(k)}">
    <div class="al-lghead">
      <span class="al-lg">${leagueImg(lg)}</span>
      <h4>${esc(lgLabel(k))}</h4>
      <small>${live.length ? `${live.length} live · ` : ""}${on} of ${list.length} on</small>
      <label class="ac-sw" title="All ${attr(lgLabel(k))} games"><span class="switch switch--sm"><input type="checkbox" data-change="lg-auto" data-lg="${attr(k)}" ${all ? "checked" : ""} aria-label="Auto can switch to every ${attr(lgLabel(k))} game"><span></span></span></label>
    </div>
    <div class="al-list">${live.concat(later).slice(0, 40).map(row).join("")}</div></div>`;
}

function autoSheet() {
  const S = app.S || {}, A = S.autopilot || {};
  const list = games().filter((g) => phase(g) !== "post");
  const by = new Map();
  for (const g of list) { const k = lgKey(g); if (!by.has(k)) by.set(k, []); by.get(k).push(g); }
  const keys = [...by.keys()].sort((a, b) => lgRank(a) - lgRank(b) || a.localeCompare(b));
  const groups = (A.groups || []).length;
  return `<h3>Auto list</h3>
    <p class="lead">Switch on the leagues and games Auto may switch between. ${icon("star", "ico--fill ico--xs")} = Must watch: it goes there whenever the game is close.</p>
    <div class="al-quick">
      <button class="btn btn--sm ${A.everything ? "btn--primary" : ""}" data-act="auto-all">${icon("check")}Every game</button>
      <button class="btn btn--sm" data-act="auto-none">${icon("x")}None</button>
      <button class="btn btn--sm btn--ghost" data-act="auto-groups">Groups &amp; channels${groups ? ` · ${groups}` : ""}</button>
    </div>
    ${keys.length > 1 ? `<div class="al-jump">${keys.map((k) => `<button class="chip" data-act="al-jump" data-lg="${attr(k)}">${esc(lgLabel(k))}</button>`).join("")}</div>` : ""}
    ${keys.map((k) => section(k, by.get(k))).join("")}
    ${!list.length ? `<p class="muted">No games left today.</p>` : ""}`;
}
ACTIONS["al-jump"] = (el) => {
  const sec = document.querySelector(`[data-key="alsec:${CSS.escape(el.dataset.lg)}"]`);
  if (sec) sec.scrollIntoView({ behavior: "smooth", block: "start" });
};
CHANGES["lg-auto"] = async (el) => {
  const k = el.dataset.lg, on = el.checked;
  const list = games().filter((g) => phase(g) !== "post" && lgKey(g) === k);
  for (const g of list) { g.auto_on = on; if (on) g.muted = false; else g.boosted = false; }
  vibrate(12); refresh();
  try {
    await Promise.all(list.map((g) => api("/api/action", { body: { action: "auto", game_id: g.id, value: on } })));
    toast(`${on ? "Auto on" : "Auto off"} for ${list.length} ${lgLabel(k)} ${list.length === 1 ? "game" : "games"}`, "ok");
  } catch (e) { toast(e.message, "error"); }
};
ACTIONS["auto-all"] = async () => {
  for (const g of games()) { g.auto_on = true; g.muted = false; }
  if (app.S && app.S.autopilot) Object.assign(app.S.autopilot, { everything: true, groups: [], only: [] });
  vibrate(12); refresh();
  await send("auto_all");
};
ACTIONS["auto-none"] = async () => {
  for (const g of games()) if (phase(g) !== "post") { g.auto_on = false; g.boosted = false; }
  if (app.S && app.S.autopilot) Object.assign(app.S.autopilot, { everything: false, groups: [], only: [], live_on: 0 });
  vibrate(12); refresh();
  await send("auto_none");
};
ACTIONS["auto-groups"] = () => {
  const s = sheetById("autolist");
  if (s) s.close();
  hooks.go("now");
  setTimeout(() => { const el = document.querySelector('[data-key="auto-card"]'); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }, 250);
};
