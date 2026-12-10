/* RedZone Everything — the home screen's sports list, top to bottom:
   Fantasy Football, NFL, NCAA Football, NBA, NHL, March Madness, Golf (then Soccer, MLB).
   Tap a sport to open it: who you follow there, a search to add teams or players, and today's games
   with Must watch / Auto / Skip. Fantasy: which of your teams, and which starters, to follow.
   Plus a short list of your bets, with a link to the Bets tab. */

import { app, ACTIONS, CHANGES, INPUTS, hooks, attr, esc, get, arr, num, games, phase, store, vibrate } from "./rz-core.js?v=36";
import { icon, leagueImg, sec } from "./rz-ui.js?v=36";
import { toast } from "./rz-sheet.js?v=36";
import { api } from "./rz-api.js?v=36";
import { row, gameRow, loadFollow } from "./rz-follow.js?v=36";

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

function sportBody(sp) {
  const mine = followedIn(sp.leagues);
  const list = todayIn(sp.leagues);
  const off = sp.leagues.every((lg) => ON_LEAGUES(app.S)[lg] === false);
  return `${off ? `<div class="hs-off">${icon("info")}<span>${esc(sp.title)} is turned off in Settings, so the TV won't go there.</span></div>` : ""}
    <div class="hs-sub">You follow</div>
    ${mine.length ? `<div class="fl-list hs-mine">${mine.map((x) => row(x, { following: true })).join("")}</div>`
      : `<div class="muted hs-none">Nobody yet. Search below: their games get a boost, and their big plays are caught live or replayed.</div>`}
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

function betsBlock(S) {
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
  return `${sec("Your sports", { key: "hs-sec" })}<div class="card hs-list" data-key="hs-list">${blocks}</div>${betsBlock(S)}`;
}

/* ---------- actions ---------- */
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
