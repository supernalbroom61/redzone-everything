/* RedZone Everything — the home screen's sports list, top to bottom:
   Fantasy Football, NFL, NCAA Football, NBA, NHL, March Madness, Golf (then Soccer, MLB).
   Tap a sport to open it: who you follow there, a search to add teams or players, and today's games
   with Must watch / Auto / Skip. Fantasy: which of your teams, and which starters, to follow.
   Plus a short list of your bets, with a link to the Bets tab. */

import { app, ACTIONS, CHANGES, INPUTS, hooks, attr, esc, get, arr, num, games, phase, store, vibrate, fmtAgo } from "./rz-core.js?v=37";
import { icon, leagueImg, sec, logo, avatar } from "./rz-ui.js?v=37";
import { toast, confirmSheet } from "./rz-sheet.js?v=37";
import { api } from "./rz-api.js?v=37";
import { row, gameRow, loadFollow } from "./rz-follow.js?v=37";
import { loadTeams, teamList } from "./rz-detail.js?v=37";

const ui = app.ui;
ui.hq = ui.hq || {};       // search text per sport
ui.hres = ui.hres || {};   // search results per sport
ui.hall = ui.hall || {};   // "show every game" per sport
const OPEN = new Set(store.get("home-open", []) || []);

export const SPORTS = [
  { k: "fantasy", title: "Fantasy Football", logo: "nfl", emo: "🏆" },
  { k: "nfl", title: "NFL", leagues: ["nfl"], emo: "🏈", add: "Add an NFL team or player" },
  { k: "ncaaf", title: "NCAA Football", leagues: ["ncaaf"], emo: "🏈", add: "Add a college team or player" },
  { k: "nba", title: "NBA", leagues: ["nba"], emo: "🏀", add: "Add an NBA team or player" },
  { k: "nhl", title: "NHL", leagues: ["nhl"], emo: "🏒", add: "Add an NHL team or player" },
  { k: "ncaa", title: "March Madness", leagues: ["ncaam", "ncaaw"], logo: "ncaam", emo: "🏀", add: "Add your bracket teams", teamWord: "bracket team" },
  { k: "golf", title: "Golf", leagues: ["golf"], emo: "⛳", add: "Add a golfer", teamWord: "golfer" },
  { k: "soccer", title: "Soccer", leagues: ["soccer"], emo: "⚽", add: "Add a club or Premier League player" },
  { k: "mlb", title: "MLB", leagues: ["mlb"], emo: "⚾", add: "Add an MLB team" },
];
const ON_LEAGUES = (S) => get(S, "mode.leagues") || {};

const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const liveIn = (lgs) => games().filter((g) => lgs.includes(g.league) && phase(g) === "live");
const todayIn = (lgs) => games().filter((g) => lgs.includes(g.league) && phase(g) !== "post")
  .sort((a, b) => (phase(a) !== "live") - (phase(b) !== "live") || (b.score || 0) - (a.score || 0) || (a.start_time || 0) - (b.start_time || 0));
const followedIn = (lgs) => arr(app.follow).filter((x) => lgs.includes(x.league));

function head(sp, summary, live, right = "") {
  const open = OPEN.has(sp.k);
  return `<button class="hs-head" data-act="hs-open" data-k="${attr(sp.k)}" aria-expanded="${open}" aria-controls="hs-${attr(sp.k)}">
    <span class="hs-logo"><span class="hs-emo" aria-hidden="true">${sp.emo}</span>${sp.k === "fantasy" ? "" : leagueImg(sp.logo || sp.leagues[0])}</span>
    <span class="grow"><b>${esc(sp.title)}</b><small class="ell">${summary}</small></span>
    ${right || (live ? `<span class="hs-live"><i class="live-dot"></i>${live} live</span>` : "")}
    <span class="hs-chev">${icon("chevron-down")}</span></button>`;
}

function searchBox(sp) {
  const q = ui.hq[sp.k] || "";
  const res = arr(ui.hres[sp.k]);
  const body = q.trim().length < 2 ? "" : ui.hres[sp.k] === undefined ? `<div class="muted fl-note">Searching…</div>`
    : res.length ? `<div class="fl-list hs-res">${res.map((x) => row(x, { following: x.following })).join("")}</div>`
      : `<div class="muted fl-note">Nothing called “${esc(q.trim())}” in ${esc(sp.title)}.</div>`;
  return `<div class="fl-search">${icon("search")}<input class="input" type="search" placeholder="${attr(sp.add)}" value="${attr(q)}" data-input="hs-q" data-k="${attr(sp.k)}" data-keep autocomplete="off" autocapitalize="off" spellcheck="false" aria-label="${attr(sp.add)}">
    ${q ? `<button class="fl-clear" data-act="hs-clear" data-k="${attr(sp.k)}" aria-label="Clear search">${icon("x")}</button>` : ""}</div>${body}`;
}

function gamesList(sp, list) {
  if (!list.length) return `<div class="muted hs-none">No ${esc(sp.title)} games left today.</div>`;
  const all = ui.hall[sp.k], shown = all ? list : list.slice(0, 4);
  return `<div class="hs-sub">Today's games <span class="muted">· Must watch, Auto or Skip</span></div>
    <div class="fl-games hs-games">${shown.map(gameRow).join("")}</div>
    ${list.length > 4 ? `<button class="btn btn--sm btn--block hs-more" data-act="hs-all" data-k="${attr(sp.k)}">${all ? "Show fewer" : `Show all ${list.length} games`}</button>` : ""}`;
}

const GROUP_OF = (sp) => sp.k;   // the Auto group with the same name as the sport row
function teamPicker(sp) {
  if (sp.k === "golf") return "";
  if (!app.teams) { loadTeams().then(rerender); return `<div class="muted hs-none">Loading teams…</div>`; }
  const mine = new Set(followedIn(sp.leagues).filter((x) => x.kind === "team").map((x) => `${x.league}:${x.id}`));
  const playing = new Set(todayIn(sp.leagues).flatMap((g) => [`${g.league}:${get(g, "home.abbr")}`, `${g.league}:${get(g, "away.abbr")}`]));
  const big = sp.leagues.some((lg) => teamList(lg).length > 40);   // college: hundreds of teams
  let rows = sp.leagues.flatMap((lg) => teamList(lg).map((t) => ({ ...t, lg, k: `${lg}:${t.abbr}` })));
  if (big && !ui.hallTeams?.[sp.k]) rows = rows.filter((t) => mine.has(t.k) || playing.has(t.k));
  rows.sort((a, b) => mine.has(b.k) - mine.has(a.k) || playing.has(b.k) - playing.has(a.k) || String(a.name).localeCompare(String(b.name)));
  const two = sp.leagues.length > 1;
  const chips = rows.map((t) => {
    const on = mine.has(t.k);
    return `<button class="tp ${on ? "on" : ""}" data-act="fl-toggle" data-on="${on ? 0 : 1}" data-kind="team" data-league="${attr(t.lg)}" data-id="${attr(t.abbr)}" data-name="${attr(t.short || t.name || t.abbr)}" aria-pressed="${on}" title="${attr(t.name)}">
      ${logo({ abbr: t.abbr, logo: t.logo || "", color: t.color || "" }, { size: 22 })}<span class="ell">${esc(t.short || t.abbr)}</span>${two ? `<small>${t.lg === "ncaaw" ? "W" : "M"}</small>` : ""}${playing.has(t.k) ? '<i class="tp-dot" title="Plays today"></i>' : ""}</button>`;
  }).join("");
  return `<div class="tp-grid">${chips || `<span class="muted hs-none">No teams playing today. Search below for yours.</span>`}</div>
    ${big ? `<button class="hs-link" data-act="hs-allteams" data-k="${attr(sp.k)}">${ui.hallTeams?.[sp.k] ? "Show only teams playing today" : "Show every team"}</button>` : ""}`;
}
function sportBody(sp) {
  const mine = followedIn(sp.leagues);
  const players = mine.filter((x) => x.kind === "player");
  const list = todayIn(sp.leagues);
  const off = sp.leagues.every((lg) => ON_LEAGUES(app.S)[lg] === false);
  const groups = arr(get(app.S, "autopilot.groups")), anyLive = groups.includes(GROUP_OF(sp));
  const nLive = liveIn(sp.leagues).length;
  return `${off ? `<div class="hs-off">${icon("info")}<span>${esc(sp.title)} is turned off in Settings, so the TV won't go there.</span></div>` : ""}
    <div class="hs-sw au-any"><div class="grow"><div class="t1">Any live ${esc(sp.k === "golf" ? "golf" : sp.title)} game</div>
      <div class="t2 muted">${anyLive ? "Auto can switch to every one" : "Off: Auto only goes to the teams and players you pick"}${nLive ? ` · ${nLive} live now` : ""}</div></div>
      <label class="switch"><input type="checkbox" data-change="hs-anylive" data-k="${attr(GROUP_OF(sp))}" ${anyLive ? "checked" : ""} aria-label="Any live ${attr(sp.title)} game"><span></span></label></div>
    <div class="hs-sub">${sp.k === "golf" ? "Your golfers" : sp.k === "ncaa" ? "Your bracket teams" : "Your teams"} <span class="muted">· tap to pick</span>
      ${mine.length ? `<button class="hs-link" data-act="hs-clearsport" data-k="${attr(sp.k)}">Deselect all</button>` : ""}</div>
    ${teamPicker(sp)}
    ${players.length || sp.k === "golf" ? `<div class="hs-sub">${sp.k === "golf" ? "Following" : "Your players"}</div>` : ""}
    ${players.length ? `<div class="fl-list hs-mine">${players.map((x) => row(x, { following: true })).join("")}</div>`
      : sp.k === "golf" ? `<div class="muted hs-none">No golfers yet. Search below.</div>` : ""}
    ${searchBox(sp)}
    ${gamesList(sp, list)}`;
}

function fantasyBody() {
  const S = app.S || {}, F = S.follow || {}, f = S.fantasy;
  const teams = arr(F.teams), roster = arr(F.roster);
  if (!teams.length && !(f && f.has_matchup)) {
    return `<div class="muted hs-none">Connect your Sleeper or ESPN league and the TV follows your starters from game to game, with your points live.</div>
      <button class="btn btn--primary btn--block" data-act="go-fantasy">${icon("plus")}Connect a fantasy league</button>
      <div class="hs-sub" style="margin-top:16px">Or just follow players</div>${searchBox({ k: "fantasy", title: "the NFL", add: "Search NFL players" })}`;
  }
  const selT = arr(get(S, "follow.teams")).filter((t) => t.on).map((t) => t.key);
  const teamRows = teams.map((t) => `<div class="hs-sw"><div class="grow"><div class="t1 ell">${esc(t.me || "My team")}</div>
      <div class="t2 muted ell">${esc(t.league)} · ${t.provider === "sleeper" ? "Sleeper" : "ESPN"}${t.sport && t.sport !== "nfl" ? ` · ${esc(t.sport.toUpperCase())}` : ""}</div></div>
      <label class="switch"><input type="checkbox" data-change="hs-fteam" data-key="${attr(t.key)}" ${t.on ? "checked" : ""} aria-label="Follow ${attr(t.me || t.league)}"><span></span></label></div>`).join("");
  const onCount = roster.filter((p) => p.on).length;
  const starters = roster.map((p) => `<div class="hs-sw"><div class="grow"><div class="t1 ell">${esc(p.name)}</div>
      <div class="t2 muted ell">${esc(p.pos)}${p.team ? ` · ${esc(p.team)}` : ""}${teams.length > 1 ? ` · ${esc(p.league)}` : ""}</div></div>
      <label class="switch"><input type="checkbox" data-change="hs-fonly" data-key="${attr(p.key)}" ${p.on ? "checked" : ""} aria-label="Follow ${attr(p.name)}"><span></span></label></div>`).join("");
  const picks = arr(app.follow).filter((x) => x.kind === "player" && x.league === "nfl");
  return `${teams.length ? `<div class="hs-sub">Your fantasy teams <span class="muted">· ${selT.length} of ${teams.length} followed</span></div><div class="fl-list">${teamRows}</div>` : ""}
    ${roster.length ? `<div class="hs-sub">Your starters <span class="muted">· following ${onCount === roster.length ? "all" : `${onCount} of ${roster.length}`}</span>
      ${onCount !== roster.length ? `<button class="hs-link" data-act="hs-fall">Follow all</button>` : ""}</div><div class="fl-list">${starters}</div>` : ""}
    <div class="hs-sub">Also follow any player</div>
    ${picks.length ? `<div class="fl-list hs-mine">${picks.map((x) => row(x, { following: true })).join("")}</div>` : ""}
    ${searchBox({ k: "fantasy", title: "the NFL", add: "Search NFL players, e.g. Chase" })}
    <button class="hs-link" style="margin-top:12px" data-act="go-fantasy">${icon("sliders")}Fantasy settings: leagues, basketball and hockey</button>`;
}

function fantasySummary(S) {
  const f = S.fantasy, n = arr(get(S, "follow.teams")).filter((t) => t.on).length;
  if (f && f.has_matchup !== false && f.me) return `${esc(f.me)} vs ${esc(f.opponent || "opponent")}${n > 1 ? ` · ${n} teams followed` : ""}`;
  return n ? plural(n, "fantasy team") : "Connect Sleeper or ESPN";
}
function fantasyScore(S) {   // your live points, right on the row
  const f = S.fantasy;
  const my = num(f && f.my_points, NaN), op = num(f && f.opp_points, NaN);
  if (!f || f.has_matchup === false || !Number.isFinite(my)) return "";
  const lead = Number.isFinite(op) ? my - op : 0;
  return `<span class="hs-score ${lead >= 0 ? "up" : "down"}"><b>${my.toFixed(1)}</b><small>${Number.isFinite(op) ? `${lead >= 0 ? "+" : ""}${lead.toFixed(1)}` : "pts"}</small></span>`;
}

export function betsBlock(S) {
  const bets = arr(S.bets);
  if (!bets.length) {
    return `${sec("Your bets", { key: "hs-sec-b" })}<button class="card hs-betnone" data-key="hs-bets" data-act="hs-go" data-tab="bets">${icon("ticket")}<span class="grow"><b>Track a bet</b><small>Spreads, totals and moneylines: the TV sweats them with you.</small></span>${icon("chevron-right")}</button>`;
  }
  const order = [...bets].sort((a, b) => (b.sweat || 0) - (a.sweat || 0));
  return `${sec("Your bets", { n: bets.length, key: "hs-sec-b", aside: `<button class="hs-link" data-act="hs-go" data-tab="bets">All bets</button>` })}
    <div class="card fl-list" data-key="hs-bets">${order.slice(0, 3).map((b) => {
      const sw = Math.max(0, Math.min(1, num(b.sweat, 0)));
      return `<button class="hs-bet" data-act="hs-go" data-tab="bets"><div class="grow"><div class="t1 ell">${esc(b.label || b.matchup)}</div>
        <div class="t2 muted ell">${esc(b.matchup)}</div></div>${sw > 0 ? `<span class="hs-sweat" style="--p:${(sw * 100).toFixed(0)}" title="How tense it is"><i></i></span>` : ""}</button>`;
    }).join("")}</div>`;
}

export function homeSports(S) {
  if (!app.follow) loadFollow();
  const on = ON_LEAGUES(S);
  const blocks = SPORTS.filter((sp) => sp.k === "fantasy" || sp.k === "ncaa" || sp.k === "golf" || !sp.leagues || on[sp.leagues[0]] !== false
    || followedIn(sp.leagues).length).map((sp) => {
    const open = OPEN.has(sp.k);
    let summary, live = 0, right = "";
    if (sp.k === "fantasy") { summary = fantasySummary(S); right = fantasyScore(S); }
    else {
      const mine = followedIn(sp.leagues);
      const t = mine.filter((x) => x.kind === "team").length, p = mine.filter((x) => x.kind === "player").length;
      const n = todayIn(sp.leagues).length;
      live = liveIn(sp.leagues).length;
      summary = [t && plural(t, sp.teamWord && sp.k !== "golf" ? sp.teamWord : "team"), p && plural(p, sp.k === "golf" ? "golfer" : "player"),
        n ? plural(n, sp.k === "golf" ? "tournament" : "game") + " today" : "no games today"].filter(Boolean).join(" · ");
    }
    return `<div class="hs ${open ? "open" : ""}" data-key="hs:${attr(sp.k)}">${head(sp, summary, live, right)}
      ${open ? `<div class="hs-body" id="hs-${attr(sp.k)}">${sp.k === "fantasy" ? fantasyBody() : sportBody(sp)}</div>` : ""}</div>`;
  }).join("");
  return `${sec("Your sports", { key: "hs-sec" })}<div class="card hs-list" data-key="hs-list">${blocks}</div>`;
}

/* ---------- what Auto switches between: games and channels ---------- */
const PRETTY_CH = { espn: "ESPN", espn2: "ESPN2", abc: "ABC", cbs: "CBS", fox: "FOX", nbc: "NBC", tnt: "TNT", tbs: "TBS", trutv: "truTV",
  nflnetwork: "NFL Network", redzone: "NFL RedZone", sundayticket: "Sunday Ticket", leaguepass: "NBA League Pass", monumental: "Monumental",
  prime: "Prime Video", peacock: "Peacock", paramount: "Paramount+", appletv: "Apple TV", golf: "Golf Channel", nbcsn: "NBC Sports" };
export function chKey(t) {
  if (!t) return "";
  const [app, ...r] = String(t).split(":"); const rest = r.join(":");
  if (app === "youtubetv") return rest.startsWith("st") ? "sundayticket" : rest.startsWith("ev:") || !rest ? "youtubetv" : rest;
  if (app === "prime") return rest || "prime";
  return app;
}
const chOf = (g) => g.channel || chKey(get(g, "where.target"));
const chLabel = (k) => PRETTY_CH[k] || String(k).toUpperCase();
function autoInfo(S) {
  const A = S.autopilot || {};
  const list = games().filter((g) => phase(g) !== "post");
  const m = {};   // the brain's list, plus any channel carrying a game on this list
  for (const c of arr(A.channels_today)) m[c.key] = { ...c };
  for (const g of list) {
    const k = chOf(g);
    if (k && !m[k]) m[k] = { key: k, label: chLabel(k), games: 0, live: 0, mine: true };
    if (k && m[k].mine) { m[k].games++; m[k].live += phase(g) === "live"; }
  }
  const chans = Object.values(m).sort((a, b) => b.live - a.live || b.games - a.games || a.label.localeCompare(b.label));
  const only = new Set(arr(A.only).length ? A.only : list.filter((g) => g.in_auto).map((g) => g.id));
  return { list, chans, only, allowed: arr(A.channels) };
}
const GROUPS = [
  ["fantasy", "Your fantasy players", "🏆"], ["myteams", "Your teams & players", "⭐"], ["bets", "Your bets", "🎟️"],
  ["nfl", "NFL", "🏈"], ["ncaaf", "NCAA Football", "🏈"], ["nba", "NBA", "🏀"], ["nhl", "NHL", "🏒"],
  ["ncaa", "March Madness", "🏀"], ["golf", "Golf", "⛳"], ["soccer", "Soccer", "⚽"], ["mlb", "MLB", "⚾"]];
const groupName = (k) => (GROUPS.find((x) => x[0] === k) || [k, k])[1];
function autoSummary(S) {
  const { only, allowed } = autoInfo(S);
  const groups = arr(get(S, "autopilot.groups"));
  const parts = [];
  if (groups.length) parts.push(groups.length <= 2 ? groups.map(groupName).join(" + ") : plural(groups.length, "group"));
  if (only.size) parts.push(plural(only.size, "game") + " you picked");
  const c = allowed.length ? (allowed.length <= 2 ? allowed.map(chLabel).join(", ") : plural(allowed.length, "channel")) : "any channel";
  return `${parts.length ? parts.join(" + ") : "Every game"} · ${c}`;
}
function groupChips(S) {
  const groups = arr(get(S, "autopilot.groups")), live = get(S, "autopilot.group_live") || {};
  const on = ON_LEAGUES(S);
  const shown = GROUPS.filter(([k]) => groups.includes(k) || ["fantasy", "myteams", "bets", "ncaa", "golf"].includes(k) || on[k] !== false);
  return `<div class="au-chips au-groups" role="group" aria-label="Groups Auto switches between">${shown.map(([k, label, emo]) => {
    const sel = groups.includes(k), n = live[k] || 0;
    return `<button class="fchip au-grp" data-act="auto-group" data-k="${attr(k)}" aria-pressed="${sel}"><span aria-hidden="true">${sel ? icon("check") : emo}</span><span>${esc(label)}</span>${n ? `<span class="n">${n} live</span>` : ""}</button>`;
  }).join("")}</div>`;
}
function autoBody(S) {
  const { list, chans, only, allowed } = autoInfo(S);
  const groups = arr(get(S, "autopilot.groups"));
  const sorted = [...list].sort((a, b) => (phase(a) !== "live") - (phase(b) !== "live") || (b.score || 0) - (a.score || 0));
  const allG = ui.autoAllGames, shownG = allG ? sorted : sorted.slice(0, 6);
  const gamesList = `<div class="fl-list">${shownG.map((g) => {
      const on = only.has(g.id), live = phase(g) === "live", k = chOf(g);
      const name = g.league === "golf" ? (g.event || g.matchup) : g.matchup;
      return `<label class="hs-sw au-g"><span class="au-lg">${leagueImg(g.league)}</span><div class="grow"><div class="t1 ell">${esc(name)}</div>
        <div class="t2 muted ell">${live ? '<i class="live-dot"></i> ' : ""}${esc(live ? (g.status_text || "Live") : (g.status_text || "Upcoming"))}${k ? ` · ${esc(chLabel(k))}` : ""}${g.muted ? " · skipped" : ""}</div></div>
        <input type="checkbox" class="au-check" data-change="auto-game" data-gid="${attr(g.id)}" ${on ? "checked" : ""} aria-label="Auto can switch to ${attr(name)}"></label>`;
    }).join("") || `<div class="muted hs-none">No games left today.</div>`}</div>
    ${sorted.length > 6 ? `<button class="btn btn--sm btn--block hs-more" data-act="auto-allgames">${allG ? "Show fewer" : `Show all ${sorted.length} games`}</button>` : ""}`;
  const chips = `<div class="au-chips">${chans.map((c) => {
      const on = allowed.includes(c.key);
      return `<button class="fchip" data-act="auto-chan" data-k="${attr(c.key)}" aria-pressed="${on}">${on ? icon("check") : ""}<span>${esc(c.label)}</span>${c.live ? `<span class="n">${c.live} live</span>` : c.games ? `<span class="n">${c.games}</span>` : ""}</button>`;
    }).join("") || `<span class="muted hs-none">No channels carrying games yet today.</span>`}</div>
    <div class="hs-none" style="margin-top:6px">${allowed.length ? `Auto only switches to ${allowed.map(chLabel).join(", ")}.` : "None picked: Auto can use any channel."}</div>`;
  return `<div class="hs-sub">Single games <span class="muted">· on top of your groups</span></div>${gamesList}
    <div class="hs-sub" style="margin-top:18px">Channels</div>${chips}
    <div class="hs-none" style="margin-top:12px">You can still pick any game yourself. This only limits where Auto switches on its own.</div>`;
}
export function autoBlock(S) {
  const open = OPEN.has("auto");
  const groups = arr(get(S, "autopilot.groups"));
  const narrowed = groups.length || autoInfo(S).only.size || arr(get(S, "autopilot.channels")).length;
  return `<div class="card au" data-key="auto-card">
    <div class="au-top"><div class="grow"><b>What Auto switches between</b><small>${esc(autoSummary(S))}</small></div>
      ${narrowed ? `<button class="hs-link" data-act="auto-clear">Clear all</button>` : ""}</div>
    ${groupChips(S)}
    <div class="hs-none au-hint">${groups.length || autoInfo(S).only.size ? "Auto only goes to games in what you picked. Saved for next time." : "Nothing picked: Auto goes to any game. Tap the groups you want."}</div>
    <div class="hs ${open ? "open" : ""}" data-key="hs:auto"><button class="hs-head au-more" data-act="hs-open" data-k="auto" aria-expanded="${open}">
      <span class="grow"><b>Single games and channels</b></span><span class="hs-chev">${icon("chevron-down")}</span></button>
    ${open ? `<div class="hs-body">${autoBody(S)}</div>` : ""}</div></div>`;
}
async function saveAuto(changes, msg) {
  try {
    const r = await api("/api/settings", { body: { changes: { autopilot: changes } } });
    if (!r || r.ok === false) toast((r && r.message) || "Not saved", "warn"); else { app.settings = null; toast(msg, "ok"); }
  } catch (e) { toast(e.message, "error"); }
}
ACTIONS["auto-group"] = (el) => {
  const k = el.dataset.k, A = app.S.autopilot = app.S.autopilot || {};
  const cur = arr(A.groups), next = cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k];
  A.groups = next;
  vibrate(10); rerender();
  saveAuto({ groups: next }, next.length ? `Auto: ${next.map(groupName).join(" + ")}` : "Auto goes to any game again");
};
ACTIONS["auto-allgames"] = () => { ui.autoAllGames = !ui.autoAllGames; rerender(); };
ACTIONS["auto-clear"] = async () => {
  const A = app.S.autopilot = app.S.autopilot || {};
  const hadGames = autoInfo(app.S).only.size;
  A.groups = []; A.channels = []; A.only = [];
  for (const g of games()) g.in_auto = false;
  rerender();
  if (hadGames) { try { await api("/api/action", { body: { action: "only_clear" } }); } catch (e) { /* the settings save below reports errors */ } }
  saveAuto({ groups: [], channels: [] }, "Cleared: Auto goes to any game, on any channel");
};
CHANGES["auto-game"] = async (el) => {
  const gid = el.dataset.gid, on = el.checked;
  const g = games().find((x) => x.id === gid);
  if (g) { g.in_auto = on; if (on) g.muted = false; }
  const A = app.S.autopilot = app.S.autopilot || {};
  A.only = on ? [...new Set([...arr(A.only), gid])] : arr(A.only).filter((x) => x !== gid);
  vibrate(10); rerender();
  try { const r = await api("/api/action", { body: { action: on ? "only" : "unonly", game_id: gid } }); toast(r.message, "ok"); }
  catch (e) { toast(e.message, "error"); }
};
async function saveChannels(list, msg) {
  const A = app.S.autopilot = app.S.autopilot || {};
  A.channels = list; rerender();
  try {
    const r = await api("/api/settings", { body: { changes: { autopilot: { channels: list } } } });
    if (!r || r.ok === false) toast((r && r.message) || "Not saved", "warn"); else { app.settings = null; toast(msg, "ok"); }
  } catch (e) { toast(e.message, "error"); }
}
ACTIONS["auto-chan"] = (el) => {
  const k = el.dataset.k, cur = arr(get(app.S, "autopilot.channels"));
  const next = cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k];
  vibrate(10);
  saveChannels(next, next.length ? `Auto uses ${next.map(chLabel).join(", ")}` : "Auto can use any channel again");
};

/* ---------- fantasy scoreboard: every fantasy team you have, one row each ---------- */
const SPORT_EMO = { nfl: "🏈", nba: "🏀", nhl: "🏒", soccer: "⚽" };
export function fantasyBoard(S) {
  const boards = arr(get(S, "fantasy.boards"));
  const fpl = S.fpl && S.fpl.gameweek ? S.fpl : null;
  if (boards.length + (fpl ? 1 : 0) < 2) return "";
  const pts = (v) => (Number.isFinite(num(v, NaN)) ? num(v).toFixed(1) : "—");
  const rows = boards.map((b) => {
    const my = num(b.my_points, NaN), op = num(b.opp_points, NaN), lead = Number.isFinite(my) && Number.isFinite(op) ? my - op : null;
    return `<div class="fb-row ${b.on ? "" : "off"}"><span class="fb-emo" aria-hidden="true">${SPORT_EMO[b.sport] || "🏆"}</span>
      <div class="grow"><div class="t1 ell">${esc(b.me || "My team")} <span class="muted">vs</span> ${esc(b.opponent || "—")}</div>
        <div class="t2 muted ell">${esc(b.league)} · ${b.provider === "sleeper" ? "Sleeper" : "ESPN"}${b.playing ? ` · <b class="fb-live"><i class="live-dot"></i>${b.playing} playing</b>` : ""}</div></div>
      <div class="fb-pts"><b>${pts(b.my_points)}</b><small class="${lead === null ? "" : lead >= 0 ? "up" : "down"}">${lead === null ? pts(b.opp_points) : `${lead >= 0 ? "+" : ""}${lead.toFixed(1)}`}</small></div>
      <label class="switch"><input type="checkbox" data-change="hs-fteam" data-key="${attr(b.key)}" ${b.on ? "checked" : ""} aria-label="Follow ${attr(b.me || b.league)}"><span></span></label></div>`;
  });
  if (fpl) {
    const playing = arr(fpl.players).filter((x) => x.playing).length;
    rows.push(`<button class="fb-row fb-fpl" data-act="go-fpl"><span class="fb-emo" aria-hidden="true">⚽</span>
      <div class="grow"><div class="t1 ell">${esc(fpl.team || "Your FPL team")}</div><div class="t2 muted ell">Fantasy Premier League · GW${esc(fpl.gameweek)}${playing ? ` · <b class="fb-live"><i class="live-dot"></i>${playing} playing</b>` : ""}</div></div>
      <div class="fb-pts"><b>${fpl.points ?? "—"}</b><small>pts</small></div></button>`);
  }
  const on = boards.filter((b) => b.on).length;
  return `${sec("Fantasy scoreboard", { n: rows.length, key: "fb-sec", aside: boards.length ? `Following ${on} of ${boards.length}` : "" })}<div class="card fl-list fb" data-key="fb">${rows.join("")}</div>`;
}

/* ---------- big plays and top players (in place of the switch log, which lives in Lab now) ---------- */
const KIND_TAG = { td: "TD", goal: "Goal", penalty_goal: "Goal", hr: "HR", turnover: "Turnover", red_card: "Red card", fg: "FG" };
const followedNames = () => new Set([...arr(app.follow).filter((x) => x.kind === "player").map((x) => x.name),
  ...arr(get(app.S, "fantasy.starters")).filter((p) => p.mine).map((p) => p.name)].map((n) => String(n).toLowerCase()));
export function bigPlays(S) {
  const list = arr(S.big_plays).slice(0, 6);
  if (!list.length) return "";
  return `${sec("Big plays", { n: list.length, key: "bp-sec", live: true })}<div class="card fl-list bp" data-key="bp">${list.map((b) => {
    const mine = !!b.mine;
    return `<button class="bp-row ${mine ? "mine" : ""}" data-act="open-game" data-gid="${attr(b.game_id)}">
      ${b.player || b.headshot ? avatar({ name: b.player, headshot: b.headshot }, { size: 40 }) : `<span class="bp-lg">${leagueImg(b.league)}</span>`}
      <div class="grow"><div class="bp-top"><span class="bp-tag k-${attr(b.kind)}">${esc(KIND_TAG[b.kind] || "Score")}</span><span class="muted ell">${esc(b.matchup)} · ${esc(fmtAgo(b.at))}</span></div>
        <div class="t1 bp-txt">${esc(mine ? b.mine : b.text)}</div>${mine ? `<div class="t2 muted ell">${esc(b.text)}</div>` : ""}</div></button>`;
  }).join("")}</div>`;
}
export function topPlayers(S) {
  const mineN = followedNames();
  const cards = [];
  for (const g of games().filter((x) => phase(x) === "live")) {
    for (const l of arr(g.leaders).slice(0, 2)) cards.push({ ...l, g, mine: mineN.has(String(l.name).toLowerCase()) });
  }
  if (!cards.length) return "";
  cards.sort((a, b) => b.mine - a.mine);
  return `${sec("Top players right now", { key: "tp-sec" })}<div class="tpl" data-key="tpl">${cards.slice(0, 10).map((l) =>
    `<button class="tpl-c ${l.mine ? "mine" : ""}" data-act="open-game" data-gid="${attr(l.g.id)}">${avatar(l, { size: 46 })}
      <b class="ell">${esc(l.short || l.name)}</b><span class="tpl-stat ell">${esc(l.stat)}</span><small class="ell">${esc(l.label)} · ${esc(l.team)}${l.mine ? " · yours" : ""}</small></button>`).join("")}</div>`;
}

/* ---------- actions ---------- */
ACTIONS["hs-allteams"] = (el) => { ui.hallTeams = { ...(ui.hallTeams || {}), [el.dataset.k]: !(ui.hallTeams || {})[el.dataset.k] }; rerender(); };
CHANGES["hs-anylive"] = async (el) => {
  const k = el.dataset.k, A = app.S.autopilot = app.S.autopilot || {};
  const cur = arr(A.groups), next = el.checked ? [...new Set([...cur, k])] : cur.filter((x) => x !== k);
  A.groups = next; vibrate(10); rerender();
  try {
    const r = await api("/api/settings", { body: { changes: { autopilot: { groups: next } } } });
    if (!r || r.ok === false) toast((r && r.message) || "Not saved", "warn");
    else { app.settings = null; toast(el.checked ? `Auto: any live ${groupName(k)} game` : `Auto: only your ${groupName(k)} picks`, "ok"); }
  } catch (e) { toast(e.message, "error"); }
};
ACTIONS["hs-clearsport"] = async (el) => {
  const sp = SPORTS.find((x) => x.k === el.dataset.k);
  const ok = await confirmSheet({ title: `Deselect all ${sp.title}?`, body: "You'll stop following every team and player here. You can pick them again any time.", ok: "Deselect all", danger: true });
  if (!ok) return;
  try {
    const r = await api("/api/follow/clear", { body: { leagues: sp.k === "fantasy" ? ["nfl"] : sp.k === "ncaa" ? ["ncaa"] : sp.leagues } });
    if (!r || r.ok === false) { toast((r && r.message) || "Not cleared", "warn"); return; }
    app.follow = arr(r.following); app.settings = null;
    toast(`Following nobody in ${sp.title}`, "ok"); rerender();
  } catch (e) { toast(e.message, "error"); }
};
const rerender = () => hooks.renderScreen(app.tab);
ACTIONS["hs-open"] = (el) => {
  const k = el.dataset.k;
  OPEN.has(k) ? OPEN.delete(k) : OPEN.add(k);
  store.set("home-open", [...OPEN]);
  vibrate(8);
  rerender();
};
ACTIONS["hs-all"] = (el) => { ui.hall[el.dataset.k] = !ui.hall[el.dataset.k]; rerender(); };
ACTIONS["hs-go"] = (el) => hooks.go(el.dataset.tab);
ACTIONS["hs-clear"] = (el) => { ui.hq[el.dataset.k] = ""; delete ui.hres[el.dataset.k]; rerender(); };
INPUTS["hs-q"] = (el) => {
  const k = el.dataset.k;
  ui.hq[k] = el.value;
  delete ui.hres[k];
  const t = INPUTS["hs-q"];
  t.timers = t.timers || {};
  clearTimeout(t.timers[k]);
  t.timers[k] = setTimeout(async () => {
    const q = (ui.hq[k] || "").trim();
    if (q.length < 2) { rerender(); return; }
    rerender();
    const sp = SPORTS.find((s) => s.k === k);
    const league = k === "fantasy" ? "nfl" : k === "ncaa" ? "ncaa" : sp.leagues[0];
    try {
      const r = await api(`/api/follow/search?q=${encodeURIComponent(q)}&league=${encodeURIComponent(league)}`);
      if (q !== (ui.hq[k] || "").trim()) return;
      let res = arr(r && r.results);
      if (k === "fantasy") res = res.filter((x) => x.kind === "player");
      ui.hres[k] = res;
    } catch (e) { ui.hres[k] = []; }
    rerender();
  }, 280);
};

async function saveFantasy(changes, msg) {
  try {
    const r = await api("/api/settings", { body: { changes: { fantasy: { follow: changes } } } });
    if (!r || r.ok === false) { toast((r && r.message) || "Not saved", "warn"); return false; }
    app.settings = null;
    vibrate(12); toast(msg, "ok");
    return true;
  } catch (e) { toast(e.message, "error"); return false; }
}
CHANGES["hs-fteam"] = async (el) => {
  const teams = arr(get(app.S, "follow.teams"));
  let sel = teams.filter((t) => t.on).map((t) => t.key);
  sel = el.checked ? [...new Set([...sel, el.dataset.key])] : sel.filter((k) => k !== el.dataset.key);
  if (!sel.length) { el.checked = true; toast("Keep at least one fantasy team (or disconnect it in Settings)", "warn"); return; }
  const t = teams.find((x) => x.key === el.dataset.key);
  for (const x of teams) x.on = sel.includes(x.key);   // show it now; the next update confirms it
  for (const b of arr(get(app.S, "fantasy.boards"))) b.on = sel.includes(b.key);
  await saveFantasy({ teams: sel.length === teams.length ? [] : sel }, `${el.checked ? "Following" : "Not following"} ${(t && (t.me || t.league)) || "team"}`);
  rerender();   // if it didn't save, the next update from the brain puts the switch back
};
CHANGES["hs-fonly"] = async (el) => {
  const roster = arr(get(app.S, "follow.roster"));
  let sel = roster.filter((p) => p.on).map((p) => p.key);
  sel = el.checked ? [...new Set([...sel, el.dataset.key])] : sel.filter((k) => k !== el.dataset.key);
  if (!sel.length) { el.checked = true; toast("Follow at least one starter", "warn"); return; }
  const p = roster.find((x) => x.key === el.dataset.key);
  for (const x of roster) x.on = sel.includes(x.key);
  await saveFantasy({ only: sel.length === roster.length ? [] : sel }, `${el.checked ? "Following" : "Not following"} ${(p && p.name) || "player"}`);
  rerender();
};
ACTIONS["hs-fall"] = async () => {
  for (const x of arr(get(app.S, "follow.roster"))) x.on = true;
  await saveFantasy({ only: [] }, "Following all your starters");
  rerender();
};
