/* RedZone Everything — one Auto switch per game, the same everywhere.
   Each game that isn't over gets:
     - an Auto switch: on = Auto may switch to it by itself; off = it won't (you can still watch it yourself);
     - a star: Must watch (the TV goes there whenever it's close). Starring a game turns its Auto switch on.
   These replace the old Must watch / Auto / Skip buttons. The Auto list sheet (home screen) shows every game
   with its switch, plus "Every game" and "None" to start over. */

import { app, ACTIONS, CHANGES, hooks, attr, esc, num, games, status, phase, fmtStart, vibrate } from "./rz-core.js?v=44";
import { icon, logo, leagueImg } from "./rz-ui.js?v=44";
import { openSheet, sheetById, toast } from "./rz-sheet.js?v=44";
import { api } from "./rz-api.js?v=44";

const isOn = (g) => (g.auto_on === undefined ? !g.muted : !!g.auto_on);

/** The star + Auto switch. Safe inside a tappable card: taps on it don't open the game. */
export function autoCtl(g, { label = true, star = true } = {}) {
  if (!g || phase(g) === "post") return "";
  const on = isOn(g), must = !!g.boosted && on, name = g.league === "golf" ? g.event || g.matchup : g.matchup;
  return `<span class="ac ${on ? "on" : ""}" data-act="stop">
    ${star ? `<button class="ac-star" data-act="g-must" data-gid="${attr(g.id)}" aria-pressed="${must}" aria-label="Must watch ${attr(name)}" title="Must watch">${icon("star", must ? "ico--fill" : "")}</button>` : ""}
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
  const m = autoMode(S);
  const txt = m === "all" ? "Every game" : m === "mine" ? "My stuff" : live ? `${on} of ${live} live` : "Games I pick";
  return `<button class="al-open" data-act="open-autolist" aria-label="Auto list: ${attr(txt)}">${icon("autopilot")}<span class="al-t"><small>Auto follows</small><b>${esc(txt)}</b></span></button>`;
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
    ${autoCtl(g, { label: false, star: false })}</div>`;
}
const MINE = ["fantasy", "myteams", "bets"];
export function autoMode(S) {
  const A = (S && S.autopilot) || {};
  if (A.everything) return "all";
  const g = (A.groups || []).slice().sort().join(",");
  if (g === MINE.slice().sort().join(",") && !(A.only || []).length) return "mine";
  return "picked";
}
const MODES = [
  ["mine", "star", "My stuff", "Your teams, fantasy players and bets"],
  ["all", "autopilot", "Every game", "The best moment anywhere, like RedZone"],
  ["picked", "check", "Only games I pick", "Switch on the games below"],
];

function autoSheet() {
  const S = app.S || {};
  const mode = autoMode(S);
  const list = games().filter((g) => phase(g) !== "post");
  const live = list.filter((g) => phase(g) === "live").sort((a, b) => (b.on_now - a.on_now) || num(b.score) - num(a.score));
  const later = list.filter((g) => phase(g) !== "live").sort((a, b) => num(a.start_time, 9e12) - num(b.start_time, 9e12));
  const showLater = !!app.ui.alLater;
  const on = live.filter(isOn).length;
  return `<h3>What should the TV follow?</h3>
    <div class="am-list" role="radiogroup" aria-label="What Auto follows">${MODES.map(([k, ic, t, d]) => `<button class="am ${mode === k ? "on" : ""}" role="radio" aria-checked="${mode === k}" data-act="auto-mode" data-m="${k}">
      <span class="am-ic">${icon(ic)}</span><span class="grow"><b>${t}</b><small>${d}</small></span><span class="am-dot"></span></button>`).join("")}</div>
    <div class="al-head"><h4>Live now</h4><small>${live.length ? `${on} of ${live.length} on` : "Nothing live"}</small></div>
    <div class="al-list">${live.map(row).join("") || `<p class="muted al-empty">No games live right now.</p>`}</div>
    ${later.length ? `<button class="al-more" data-act="al-later" aria-expanded="${showLater}">${icon(showLater ? "chevron-down" : "chevron-right")}Later today <span class="n">${later.length}</span></button>
      ${showLater ? `<div class="al-list">${later.slice(0, 40).map(row).join("")}</div>` : ""}` : ""}
    <p class="al-foot">Tap a game's channel to change where it's watched. Star a game on the Games tab to make it Must watch.</p>`;
}
ACTIONS["al-later"] = () => { app.ui.alLater = !app.ui.alLater; refresh(); };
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
ACTIONS["auto-mode"] = async (el) => {
  const m = el.dataset.m;
  vibrate(12);
  if (m === "all") return ACTIONS["auto-all"]();
  if (m === "picked") return ACTIONS["auto-none"]();
  const A = app.S ? (app.S.autopilot = app.S.autopilot || {}) : {};
  Object.assign(A, { everything: false, groups: MINE.slice(), only: [] });
  for (const g of games()) g.auto_on = !!g.mine || !!g.in_auto;
  refresh();
  return send("auto_mine");
};
