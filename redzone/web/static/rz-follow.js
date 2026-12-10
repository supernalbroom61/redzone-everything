/* RedZone Everything — Follow: one place to choose what the TV chases.
   1. Search any team or player, in every sport, and tap Follow.
   2. Today's games: Must watch / Auto / Skip, one tap each.
   3. Everything you follow, with a one-tap remove. */

import { app, ACTIONS, INPUTS, hooks, attr, esc, get, arr, games, status, phase, LEAGUE_NAME, initials, vibrate } from "./rz-core.js?v=36";
import { patch } from "./rz-dom.js?v=36";
import { icon, logo, leagueImg, sec, screenHead, empty } from "./rz-ui.js?v=36";
import { toast } from "./rz-sheet.js?v=36";
import { api } from "./rz-api.js?v=36";

const ui = app.ui;
ui.fq = ui.fq || "";
ui.fres = ui.fres || [];
ui.fsport = ui.fsport || "all";
const ORDER = ["nfl", "ncaaf", "nba", "ncaam", "ncaaw", "nhl", "mlb", "soccer", "golf"];
const rank = (lg) => { const i = ORDER.indexOf(lg); return i < 0 ? 99 : i; };

export async function loadFollow(force = false) {
  if (app.follow && !force) return;
  try { const r = await api("/api/follow"); app.follow = arr(r && r.following); }
  catch (e) { app.follow = app.follow || []; }
  hooks.renderScreen(app.tab);
}

const badge = (x) => (x.kind === "team"
  ? logo({ abbr: x.id, logo: x.logo || "", color: x.color || "" }, { size: 36 })
  : `<span class="fl-av" aria-hidden="true">${esc(initials(x.name) || "?")}</span>`);

export function row(x, { following }) {
  return `<div class="fl-row" data-key="r:${attr(x.kind)}:${attr(x.league)}:${attr(x.id)}">${badge(x)}
    <div class="grow"><div class="t1 ell">${esc(x.name)}</div><div class="t2 muted ell">${esc(x.sub, "")}</div></div>
    ${following
      ? `<button class="btn btn--sm fl-on" data-act="fl-toggle" data-on="0" ${data(x)} aria-label="Stop following ${attr(x.name)}">${icon("check")}Following</button>`
      : `<button class="btn btn--sm btn--primary" data-act="fl-toggle" data-on="1" ${data(x)} aria-label="Follow ${attr(x.name)}">${icon("plus")}Follow</button>`}</div>`;
}
const data = (x) => ["kind", "league", "id", "name", "team", "pos"].map((k) => `data-${k}="${attr(x[k] || "")}"`).join(" ");

function searchBlock() {
  const q = ui.fq.trim();
  const res = arr(ui.fres);
  const body = q.length < 2 ? ""
    : ui.fbusy && !res.length ? `<div class="muted fl-note">Searching every sport…</div>`
      : res.length ? `<div class="card fl-list" data-key="fl-res">${res.map((x) => row(x, { following: x.following })).join("")}</div>`
        : `<div class="muted fl-note">Nothing called “${esc(q)}”. Try a team (Commanders, Duke, Arsenal) or a player's last name.</div>`;
  return `<div class="fl-search" data-key="fl-search">${icon("search")}<input class="input" type="search" placeholder="Search teams and players, any sport" value="${attr(ui.fq)}" data-input="fl-q" data-keep autocomplete="off" autocapitalize="off" spellcheck="false" aria-label="Search teams and players">
    ${q ? `<button class="fl-clear" data-act="fl-clear" aria-label="Clear search">${icon("x")}</button>` : ""}</div>${body}`;
}

const PICKS = [["must", "Must watch"], ["auto", "Auto"], ["skip", "Skip"]];
function pickOf(g) { return g.muted ? "skip" : g.boosted ? "must" : "auto"; }
export function gameRow(g) {
  const st = status(g);
  const cur = pickOf(g);
  const i = PICKS.findIndex(([v]) => v === cur);
  const live = phase(g) === "live";
  const who = g.league === "golf" ? `<div class="t1 ell">${esc(g.event || g.matchup)}</div>`
    : `<div class="fl-teams">${logo(g.away, { size: 22 })}<b>${esc(get(g, "away.abbr"))}</b><span class="muted">@</span>${logo(g.home, { size: 22 })}<b>${esc(get(g, "home.abbr"))}</b></div>`;
  return `<div class="fl-game ${cur}" data-key="fg:${attr(g.id)}">
    <div class="fl-gtop">${who}<span class="fl-st ${live ? "live" : ""}">${live ? '<i class="live-dot"></i>' : ""}${esc(st.text || st.clk)}</span></div>
    ${g.reason && live ? `<div class="t2 muted ell" style="font-size:12.5px;margin:2px 0 8px">${esc(g.reason)}</div>` : ""}
    <div class="seg seg--sm fl-pick" role="radiogroup" aria-label="${attr(g.matchup || "Game")}" style="--n:3;--i:${i}"><span class="seg-thumb"></span>${PICKS.map(([v, l]) =>
      `<button class="seg-btn" role="radio" aria-checked="${v === cur}" aria-selected="${v === cur}" data-act="fl-pick" data-v="${v}" data-gid="${attr(g.id)}">${v === "must" ? icon("star") : ""}${esc(l)}</button>`).join("")}</div>
  </div>`;
}

function gamesBlock() {
  const all = games().filter((g) => phase(g) !== "post").sort((a, b) =>
    (phase(a) !== "live") - (phase(b) !== "live") || rank(a.league) - rank(b.league) || (a.start_time || 0) - (b.start_time || 0));
  const sports = [...new Set(all.map((g) => g.league))].sort((a, b) => rank(a) - rank(b));
  if (!sports.includes(ui.fsport)) ui.fsport = "all";
  const shown = ui.fsport === "all" ? all : all.filter((g) => g.league === ui.fsport);
  const chips = sports.length > 1 ? `<div class="filters fl-chips" role="toolbar" aria-label="Filter by sport" data-key="fl-chips">${["all", ...sports].map((lg) =>
    `<button class="fchip" data-act="fl-sport" data-lg="${attr(lg)}" aria-pressed="${ui.fsport === lg}">${lg === "all" ? "All" : `${leagueImg(lg)}<span>${esc(LEAGUE_NAME[lg] || lg)}</span>`}</button>`).join("")}</div>` : "";
  const must = all.filter((g) => g.boosted && !g.muted).length, skip = all.filter((g) => g.muted).length;
  return `${sec("Today's games", { n: all.length || "", key: "fl-sec-g", aside: must || skip ? `${must} must watch · ${skip} skipped` : "" })}
    <p class="t2 muted fl-help" data-key="fl-help">Must watch: the TV goes there whenever it's close. Skip: it never switches there. Auto: it decides.</p>
    ${chips}${shown.length ? `<div class="fl-games" data-key="fl-games">${shown.map(gameRow).join("")}</div>`
      : `<div class="card" data-key="fl-nog">${empty("plays", "No games left today", "Upcoming games show up here on game day.", "", "empty--sm", "fl-nog")}</div>`}`;
}

function followingBlock() {
  const list = arr(app.follow);
  if (!app.follow) return `${sec("You follow", { key: "fl-sec-f" })}<div class="card card-pad muted" data-key="fl-load">Loading…</div>`;
  if (!list.length) {
    return `${sec("You follow", { key: "fl-sec-f" })}<div class="card" data-key="fl-none">${empty("roster", "Nothing yet",
      "Search above for your teams and players. Their games get a boost, and their big plays are caught live or replayed.", "", "empty--sm", "fl-none")}</div>`;
  }
  const by = {};
  for (const x of list) (by[x.league] = by[x.league] || []).push(x);
  const groups = Object.keys(by).sort((a, b) => rank(a) - rank(b));
  return `${sec("You follow", { n: list.length, key: "fl-sec-f" })}<div class="card fl-list" data-key="fl-mine">${groups.map((lg) =>
    `<div class="fl-grp">${leagueImg(lg)}<span>${esc(LEAGUE_NAME[lg] || lg)}</span></div>${by[lg].map((x) => row(x, { following: true })).join("")}`).join("")}</div>`;
}

function more() {
  const S = app.S || {};
  const f = S.fantasy, fpl = S.fpl;
  const line = (act, ic, t, d) => `<button class="fl-link" data-act="${act}">${icon(ic)}<span class="grow"><b>${esc(t)}</b><small>${esc(d)}</small></span>${icon("chevron-right")}</button>`;
  return `${sec("Fantasy and more", { key: "fl-sec-m" })}<div class="card" data-key="fl-more">
    ${line("go-fantasy", "star", "Fantasy leagues", f && f.me ? `Connected: ${f.me}` : "Sleeper or ESPN: football, basketball, hockey")}
    ${line("go-fpl", "star", "Fantasy Premier League", fpl && fpl.team ? `Connected: ${fpl.team}` : "Your FPL team ID")}
    ${line("fl-go-cfb", "sliders", "Which college games count", "Playoff, Top 25 or every game")}</div>`;
}

export function renderFollow(root) {
  if (!app.follow) loadFollow();
  patch(root, `${screenHead("Follow", "Pick the teams, players and games the TV chases")}
    ${searchBlock()}${gamesBlock()}${followingBlock()}${more()}<div style="height:16px"></div>`);
}

/* ---------- actions ---------- */
INPUTS["fl-q"] = (el) => {
  ui.fq = el.value;
  clearTimeout(INPUTS["fl-q"].t);
  INPUTS["fl-q"].t = setTimeout(async () => {
    const q = ui.fq.trim();
    if (q.length < 2) { ui.fres = []; hooks.renderScreen("follow"); return; }
    ui.fbusy = true; hooks.renderScreen("follow");
    try {
      const r = await api(`/api/follow/search?q=${encodeURIComponent(q)}`);
      if (q !== ui.fq.trim()) return;
      ui.fres = arr(r && r.results);
    } catch (e) { ui.fres = []; }
    finally { ui.fbusy = false; hooks.renderScreen("follow"); }
  }, 280);
};
ACTIONS["fl-clear"] = () => { ui.fq = ""; ui.fres = []; hooks.renderScreen("follow"); };
ACTIONS["fl-sport"] = (el) => { ui.fsport = el.dataset.lg; hooks.renderScreen("follow"); };
ACTIONS["fl-toggle"] = async (el) => {
  const d = el.dataset, on = d.on === "1";
  const item = { kind: d.kind, league: d.league, id: d.id, name: d.name, team: d.team, pos: d.pos };
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/follow", { body: { item, on } });
    if (!r || r.ok === false) { toast((r && r.message) || "Not saved", "warn"); return; }
    vibrate(15); toast(r.message, "ok");
    app.follow = arr(r.following);
    for (const x of [...ui.fres, ...Object.values(ui.hres || {}).flat()])
      if (x.kind === d.kind && x.league === d.league && x.id === d.id) x.following = on;
    app.settings = null;   // the Settings screen reloads what changed
    hooks.renderScreen(app.tab);
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};
ACTIONS["fl-pick"] = async (el) => {
  const gid = el.dataset.gid, v = el.dataset.v;
  const g = games().find((x) => x.id === gid);
  if (!g || pickOf(g) === v) return;
  const steps = v === "must" ? [g.muted && "unmute", "boost"] : v === "skip" ? [g.boosted && "unboost", "mute"]
    : [g.boosted && "unboost", g.muted && "unmute"];
  g.boosted = v === "must"; g.muted = v === "skip";   // show it now; the next update confirms it
  hooks.renderScreen(app.tab);
  vibrate(12);
  try {
    for (const a of steps.filter(Boolean)) await api("/api/action", { body: { action: a, game_id: gid } });
    toast(v === "must" ? `Must watch: ${g.matchup || "game"}` : v === "skip" ? `Skipping ${g.matchup || "game"}` : `Auto: ${g.matchup || "game"}`, "ok");
  } catch (e) { toast(e.message, "error"); }
};
ACTIONS["fl-go-cfb"] = () => { hooks.go("settings"); setTimeout(() => { const f = document.getElementById("cfb"); if (f) f.scrollIntoView({ behavior: "smooth", block: "center" }); }, 350); };
