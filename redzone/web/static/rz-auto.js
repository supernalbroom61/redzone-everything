/* RedZone Everything — one Auto switch per game, the same everywhere.
   Each game that isn't over gets:
     - an Auto switch: on = Auto may switch to it by itself; off = it won't (you can still watch it yourself);
     - a star: Must watch (the TV goes there whenever it's close). Starring a game turns its Auto switch on.
   These replace the old Must watch / Auto / Skip buttons. The Auto list sheet (home screen) shows every game
   with its switch, plus "Every game" and "None" to start over. */

import { app, ACTIONS, CHANGES, hooks, attr, esc, num, games, status, phase, fmtStart, vibrate, LEAGUE_NAME } from "./rz-core.js?v=52";
import { icon, logo, leagueImg, hotBadge } from "./rz-ui.js?v=52";
import { openSheet, sheetById, toast } from "./rz-sheet.js?v=52";
import { api } from "./rz-api.js?v=52";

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
    <div class="grow"><div class="al-teams">${name}${g.on_now ? `<span class="al-now">On TV</span>` : ""}${hotBadge(g, { short: true })}</div>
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
  ["picked", "check", "Only games I pick", "Starts with nothing on: pick groups, players or games below"],
];

/* ---------- the sheet: what the TV follows ----------
   "Only games I pick" starts from zero. Then turn on whole groups at once (all your bet slips, your fantasy
   teams, your teams), or pick fantasy teams, single players on them, whole leagues or single games. */
const LG_GROUP = { ncaam: "ncaa", ncaaw: "ncaa" };
const LG_ORDER = ["nfl", "ncaaf", "nba", "ncaam", "ncaaw", "nhl", "mlb", "soccer", "golf"];
const groupsOf = () => new Set(((app.S && app.S.autopilot) || {}).groups || []);
const openBets = (S) => (S.bets || []).filter((b) => !["won", "lost", "push", "void"].includes(b.status));

function sw(change, data, on, label, extra = "") {
  return `<label class="switch switch--sm" data-act="stop"><input type="checkbox" data-change="${change}" ${data} ${on ? "checked" : ""} aria-label="${attr(label)}" ${extra}><span></span></label>`;
}
function grpRow(k, ic, title, sub, { open = null, expand = "" } = {}) {
  const on = groupsOf().has(k);
  return `<div class="ag-row ${on ? "on" : ""}" data-key="ag:${k}">
    ${open === null ? `<span class="ag-ic">${icon(ic)}</span>` : `<button class="ag-ic ag-exp" data-act="${expand}" aria-expanded="${open}" aria-label="Show ${attr(title)}">${icon(open ? "chevron-down" : "chevron-right")}</button>`}
    <div class="grow"><b>${esc(title)}</b><small>${sub}</small></div>
    ${sw("al-grp", `data-g="${k}"`, on, title)}</div>`;
}
function fantasyBlock(S) {
  const F = S.follow || {}, teams = (F.teams || []).filter((t) => t.sport !== "soccer");
  const grpOn = groupsOf().has("fantasy"), open = !!app.ui.alFan;
  const onTeams = grpOn ? teams.filter((t) => t.on) : [];
  const sub = !teams.length ? "Connect Sleeper or ESPN in Setup" : grpOn ? `${onTeams.length} of ${teams.length} team${teams.length === 1 ? "" : "s"}` : `${teams.length} team${teams.length === 1 ? "" : "s"} · off`;
  let out = grpRow("fantasy", "star", "My fantasy teams", esc(sub), { open: teams.length ? open : null, expand: "al-fan" });
  if (!open || !teams.length) return out;
  const roster = F.roster || [];
  out += `<div class="ag-sub">${teams.map((t) => {
    const on = grpOn && t.on, tOpen = app.ui.alTeam === t.key;
    const mine = roster.filter((p) => p.team_key ? p.team_key === t.key : p.league === t.league);
    const pOn = mine.filter((p) => p.on).length;
    const tsub = `${esc(t.league || "")}${t.provider ? ` · ${t.provider === "espn" ? "ESPN" : "Sleeper"}` : ""}${on && mine.length ? ` · ${pOn === mine.length ? "all" : `${pOn} of ${mine.length}`} players` : ""}`;
    const players = tOpen ? (on && mine.length ? `<div class="ag-pl">${mine.map((p) => `<div class="ag-row ag-row--p ${p.on ? "on" : ""}" data-key="ap:${attr(t.key)}:${attr(p.key)}">
        <div class="grow"><b>${esc(p.name)}</b><small>${esc(p.pos || "")}${p.team ? ` · ${esc(p.team)}` : ""}</small></div>
        ${sw("al-fpl", `data-key="${attr(p.key)}"`, p.on, `Follow ${p.name}`)}</div>`).join("")}</div>`
      : `<p class="ag-note">${on ? "No starters listed yet." : "Turn this team on to pick its players."}</p>`) : "";
    return `<div class="ag-row ag-row--t ${on ? "on" : ""}" data-key="at:${attr(t.key)}">
      <button class="ag-ic ag-exp" data-act="al-team" data-key="${attr(t.key)}" aria-expanded="${tOpen}" aria-label="Players on ${attr(t.me || t.league)}">${icon(tOpen ? "chevron-down" : "chevron-right")}</button>
      <div class="grow"><b>${esc(t.me || t.league)}</b><small>${tsub}</small></div>
      ${sw("al-fteam", `data-key="${attr(t.key)}"`, on, `Follow ${t.me || t.league}`)}</div>${players}`;
  }).join("")}</div>`;
  return out;
}
function leagueBlock(lg, list) {
  const k = LG_GROUP[lg] || lg, on = list.filter(isOn).length, gOn = groupsOf().has(k);
  const live = list.filter((g) => phase(g) === "live").sort((a, b) => (b.on_now - a.on_now) || num(b.score) - num(a.score));
  const hot = live.filter((g) => g.hot === "close" || g.hot === "wire").length;   // the flame: close and late
  const later = list.filter((g) => phase(g) !== "live").sort((a, b) => num(a.start_time, 9e12) - num(b.start_time, 9e12));
  const seen = app.ui.alLg = app.ui.alLg || {};
  const open = lg in seen ? seen[lg] : live.length > 0;   // leagues with live games start open; tap to open or close any
  const name = LEAGUE_NAME[lg] || lg.toUpperCase();
  return `<div class="al-lg-h ${open ? "open" : ""}" data-key="alh:${lg}">
      <button class="al-lg-tog" data-act="al-lg" data-lg="${lg}" aria-expanded="${open}" aria-label="${open ? "Close" : "Open"} the ${attr(name)} games">
        <span class="al-lg-chev">${icon(open ? "chevron-down" : "chevron-right")}</span><span class="al-lg">${leagueImg(lg)}</span>
        <span class="grow"><b>${esc(name)}</b><small>${on} of ${list.length} on${live.length ? ` · ${live.length} live` : ""}${hot ? ` · <span class="al-hot">${icon("flame", "ico--xs")}${hot} close</span>` : ""}</small></span></button>
      <span class="al-all">All</span>${sw("al-grp", `data-g="${k}"`, gOn, `Every ${name} game`)}</div>
    ${open ? `<div class="al-list">${[...live, ...later.slice(0, 12)].map(row).join("")}</div>` : ""}`;
}

function autoSheet() {
  const S = app.S || {};
  const mode = autoMode(S);
  const list = games().filter((g) => phase(g) !== "post");
  const by = {};
  for (const g of list) (by[g.league] = by[g.league] || []).push(g);
  const lgs = Object.keys(by).sort((a, b) => ((by[b].some((g) => phase(g) === "live") - by[a].some((g) => phase(g) === "live"))
    || (LG_ORDER.indexOf(a) + 99 * (LG_ORDER.indexOf(a) < 0)) - (LG_ORDER.indexOf(b) + 99 * (LG_ORDER.indexOf(b) < 0))));
  const on = list.filter(isOn).length;
  const nb = openBets(S), betGames = new Set(nb.map((b) => b.game_id || b.game)).size;
  const zero = mode === "picked" && !on;
  return `<h3>What should the TV follow?</h3>
    <div class="am-list" role="radiogroup" aria-label="What Auto follows">${MODES.map(([k, ic, t, d]) => `<button class="am ${mode === k ? "on" : ""}" role="radio" aria-checked="${mode === k}" data-act="auto-mode" data-m="${k}">
      <span class="am-ic">${icon(ic)}</span><span class="grow"><b>${t}</b><small>${d}</small></span><span class="am-dot"></span></button>`).join("")}</div>
    ${zero ? `<p class="ag-zero">${icon("info")}Nothing picked yet, so the TV stays put. Turn on a group or a game below.</p>` : ""}
    <div class="al-head"><h4>All at once</h4><small>${mode === "all" ? "Turning one on narrows it down" : "Whole groups"}</small></div>
    <div class="ag card">
      ${grpRow("bets", "ticket", "All my bet slips", nb.length ? `${nb.length} open bet${nb.length === 1 ? "" : "s"} · ${betGames} game${betGames === 1 ? "" : "s"}` : "No open bets yet")}
      ${fantasyBlock(S)}
      ${grpRow("myteams", "users", "My teams", "Teams and players you follow")}
    </div>
    <div class="al-head"><h4>Games by league</h4><small>${on} of ${list.length} on</small></div>
    ${lgs.length > 1 ? (() => { const seen = app.ui.alLg || {}, anyOpen = lgs.some((lg) => (lg in seen ? seen[lg] : by[lg].some((g) => phase(g) === "live")));
      return `<button class="al-lgs" data-act="al-lgs" data-v="${anyOpen ? 0 : 1}">${icon(anyOpen ? "minus" : "plus")}${anyOpen ? "Close all leagues" : "Open all leagues"}</button>`; })() : ""}
    ${lgs.map((lg) => leagueBlock(lg, by[lg])).join("") || `<p class="muted al-empty">No games today.</p>`}
    <p class="al-foot">Tap a game's channel to change where it's watched. Star a game on the Scores tab to make it Must watch.</p>`;
}

/* ---------- saving the groups, fantasy teams and players ---------- */
async function saveChanges(changes, msg) {
  try {
    const r = await api("/api/settings", { body: { changes } });
    if (!r || r.ok === false) { toast((r && r.message) || "Not saved", "warn"); return false; }
    app.settings = null;
    toast(msg, "ok");
    return true;
  } catch (e) { toast(e.message, "error"); return false; }
}
function setGroups(gs) {   // any group choice means "only what I pick" from now on
  const A = app.S ? (app.S.autopilot = app.S.autopilot || {}) : {};
  Object.assign(A, { groups: [...gs], picked: true, everything: false });
  return { groups: [...gs], picked: true };
}
CHANGES["al-grp"] = async (el) => {
  const k = el.dataset.g, gs = groupsOf();
  if (el.checked) gs.add(k); else gs.delete(k);
  if (/^(nfl|ncaaf|nba|nhl|mlb|soccer|golf|ncaa)$/.test(k)) for (const g of games()) if ((LG_GROUP[g.league] || g.league) === k && el.checked) { g.auto_on = true; g.muted = false; }
  vibrate(10); refresh();
  const names = { bets: "your bet slips", fantasy: "your fantasy teams", myteams: "your teams" };
  const nm = names[k] || `every ${LEAGUE_NAME[k] || (k === "ncaa" ? "NCAA" : k.toUpperCase())} game`;
  await saveChanges({ autopilot: setGroups(gs) }, `${el.checked ? "Following" : "Not following"} ${nm}`);
  refresh();
};
ACTIONS["al-lg"] = (el) => {
  const seen = app.ui.alLg = app.ui.alLg || {}, lg = el.dataset.lg;
  seen[lg] = el.getAttribute("aria-expanded") !== "true";
  vibrate(8); refresh();
};
ACTIONS["al-lgs"] = (el) => {   // open or close every league at once
  const v = el.dataset.v === "1", seen = app.ui.alLg = app.ui.alLg || {};
  for (const g of games()) seen[g.league] = v;
  vibrate(8); refresh();
};
ACTIONS["al-fan"] = () => { app.ui.alFan = !app.ui.alFan; refresh(); };
ACTIONS["al-team"] = (el) => { app.ui.alTeam = app.ui.alTeam === el.dataset.key ? null : el.dataset.key; refresh(); };
CHANGES["al-fteam"] = async (el) => {
  const F = (app.S && app.S.follow) || {}, teams = (F.teams || []).filter((t) => t.sport !== "soccer"), gs = groupsOf();
  const was = gs.has("fantasy") ? teams.filter((t) => t.on).map((t) => t.key) : [];
  let sel = el.checked ? [...new Set([...was, el.dataset.key])] : was.filter((k) => k !== el.dataset.key);
  if (sel.length) gs.add("fantasy"); else { gs.delete("fantasy"); sel = teams.map((t) => t.key); }   // none left: the group goes off
  for (const t of teams) t.on = sel.includes(t.key);
  for (const b of (app.S.fantasy && app.S.fantasy.boards) || []) b.on = sel.includes(b.key);
  if (el.checked) app.ui.alTeam = el.dataset.key;   // show its players right away
  const t = teams.find((x) => x.key === el.dataset.key);
  vibrate(10); refresh();
  await saveChanges({ autopilot: setGroups(gs), fantasy: { follow: { teams: sel.length === teams.length ? [] : sel } } },
    `${el.checked ? "Following" : "Not following"} ${(t && (t.me || t.league)) || "that team"}`);
  refresh();
};
CHANGES["al-fpl"] = async (el) => {
  const roster = ((app.S && app.S.follow) || {}).roster || [], gs = groupsOf();
  let sel = roster.filter((p) => p.on).map((p) => p.key);
  sel = el.checked ? [...new Set([...sel, el.dataset.key])] : sel.filter((k) => k !== el.dataset.key);
  if (el.checked) gs.add("fantasy");
  if (!sel.length) { gs.delete("fantasy"); sel = roster.map((p) => p.key); }   // nobody left: the group goes off
  for (const p of roster) p.on = sel.includes(p.key);
  const p = roster.find((x) => x.key === el.dataset.key);
  vibrate(10); refresh();
  await saveChanges({ autopilot: setGroups(gs), fantasy: { follow: { only: sel.length === roster.length ? [] : sel } } },
    `${el.checked ? "Following" : "Not following"} ${(p && p.name) || "that player"}`);
  refresh();
};
ACTIONS["al-later"] = () => { app.ui.alLater = !app.ui.alLater; refresh(); };
ACTIONS["auto-all"] = async () => {
  for (const g of games()) { g.auto_on = true; g.muted = false; }
  if (app.S && app.S.autopilot) Object.assign(app.S.autopilot, { everything: true, groups: [], only: [], picked: false });
  vibrate(12); refresh();
  await send("auto_all");
};
ACTIONS["auto-none"] = async () => {
  for (const g of games()) if (phase(g) !== "post") { g.auto_on = false; g.boosted = false; g.muted = false; }
  if (app.S && app.S.autopilot) Object.assign(app.S.autopilot, { everything: false, groups: [], only: [], live_on: 0, picked: true });
  vibrate(12); refresh();
  await send("auto_none");
};
ACTIONS["auto-mode"] = async (el) => {
  const m = el.dataset.m;
  vibrate(12);
  if (m === "all") return ACTIONS["auto-all"]();
  if (m === "picked") return ACTIONS["auto-none"]();
  const A = app.S ? (app.S.autopilot = app.S.autopilot || {}) : {};
  Object.assign(A, { everything: false, groups: MINE.slice(), only: [], picked: false });
  for (const g of games()) g.auto_on = !!g.mine || !!g.in_auto;
  refresh();
  return send("auto_mine");
};
