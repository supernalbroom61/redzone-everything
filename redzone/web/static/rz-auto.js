/* RedZone Everything — one Auto switch per game, the same everywhere.
   Each game that isn't over gets:
     - an Auto switch: on = Auto may switch to it by itself; off = it won't (you can still watch it yourself);
     - a star: Must watch (the TV goes there whenever it's close). Starring a game turns its Auto switch on.
   These replace the old Must watch / Auto / Skip buttons. The Auto list sheet (home screen) shows every game
   with its switch, plus "Every game" and "None" to start over. */

import { app, ACTIONS, CHANGES, hooks, attr, esc, num, games, status, phase, fmtStart, vibrate } from "./rz-core.js?v=39";
import { icon, logo, leagueImg } from "./rz-ui.js?v=39";
import { openSheet, sheetById, toast } from "./rz-sheet.js?v=39";
import { api } from "./rz-api.js?v=39";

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

function row(g) {
  const live = phase(g) === "live", st = status(g);
  const name = g.league === "golf" ? esc(g.event || g.matchup)
    : `${logo(g.away, { size: 24 })}<b>${esc(g.away && g.away.abbr)}</b><span class="muted">@</span>${logo(g.home, { size: 24 })}<b>${esc(g.home && g.home.abbr)}</b>`;
  return `<div class="al-row ${isOn(g) ? "on" : ""}" data-key="al:${attr(g.id)}">
    <span class="al-lg">${leagueImg(g.league)}</span>
    <div class="grow"><div class="al-teams">${name}${g.on_now ? `<span class="al-now">On TV</span>` : ""}</div>
      <div class="t2 muted ell">${live ? `<i class="live-dot"></i> ${esc(st.text || "Live")}` : esc(fmtStart(g.start_time) || st.text)}${g.where && g.where.label && g.where.label !== "unknown" ? ` · ${esc(g.where.label)}` : ""}</div></div>
    ${autoCtl(g, { label: false })}</div>`;
}
function autoSheet() {
  const S = app.S || {}, A = S.autopilot || {};
  const list = games().filter((g) => phase(g) !== "post");
  const live = list.filter((g) => phase(g) === "live").sort((a, b) => num(b.score) - num(a.score));
  const later = list.filter((g) => phase(g) !== "live").sort((a, b) => num(a.start_time) - num(b.start_time));
  const groups = (A.groups || []).length;
  return `<h3>Auto list</h3>
    <p class="lead">Switch on the games Auto may switch between. ${icon("star", "ico--fill ico--xs")} = Must watch: it goes there whenever the game is close.</p>
    <div class="al-quick">
      <button class="btn btn--sm ${A.everything ? "btn--primary" : ""}" data-act="auto-all">${icon("check")}Every game</button>
      <button class="btn btn--sm" data-act="auto-none">${icon("x")}None</button>
      <button class="btn btn--sm btn--ghost" data-act="auto-groups">Groups &amp; channels${groups ? ` · ${groups}` : ""}</button>
    </div>
    ${live.length ? `<div class="sheet-sec"><h4>Live now</h4><small>${live.filter(isOn).length} of ${live.length} on</small></div><div class="al-list">${live.map(row).join("")}</div>` : ""}
    ${later.length ? `<div class="sheet-sec"><h4>Later today</h4></div><div class="al-list">${later.slice(0, 30).map(row).join("")}</div>` : ""}
    ${!list.length ? `<p class="muted">No games left today.</p>` : ""}`;
}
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
