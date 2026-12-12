/* RedZone Everything — ?mock=1 design preview. Loads mock_*.json (built from real ESPN data),
   shifts timestamps to "now", and gently simulates a live night (clocks run, scores tick,
   heat moves, the TV switches games) so every animation can be seen. ?mock=1&still=1 freezes it. */

import { Q, num, nowS } from "./rz-core.js?v=54";

const J = (p) => fetch(`/static/${p}?v=54`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
let STATE = null, GAMES = null, TEAMS = null, ROSTERS = null, H = null;
let lastSwitch = 0;
let DEMO_PLAYERS = {};   // demo build: sample players to search

const CONFIG = {
  remote: { back_off: true, back_off_keys: 4, resume_after_min: 0, shortcuts: true, heads_up_s: 5 },
  mode: { dry_run: true, leagues: { nfl: true, nba: true, nhl: true, mlb: true } },
  sunday_ticket: true, market: "raleigh-durham",
  teams: { nfl: ["WSH"], nba: ["WSH"], nhl: ["WSH"], mlb: ["WSH"] },
  polling: { live_s: 10, idle_s: 300 },
  score: { neutral_cap: 0.9, personal_cap: 30, smoothing_half_life_s: 30,
    personal: { my_team: 25, bet_max: 20, fantasy_mine: 12, fantasy_opponent: 8, manual_boost: 15 },
    nfl: { two_minute_drill: 15, uncertainty: 15, player_going_off: 8 }, nhl: { power_play: 15, empty_net: 30 } },
  decider: { min_dwell_s: 45, switch_margin: 10, max_switches_per_5min: 4, min_gap_s: 20, return_tolerance: 5,
    break_destination_min: 25, chase_min_dwell_s: 20, must_see_score: 92, must_see_lead: 20 },
  replay: { enabled: true, max_age_s: 1800, clip_s: 15 },
  delay: { default: { youtubetv: 45, prime: 40 }, sigma_default: 15 },
};
const LIMITS = { "polling.live_s": [5, 60], "polling.idle_s": [30, 3600], "score.personal_cap": [0, 60],
  "decider.min_dwell_s": [10, 600], "decider.min_gap_s": [5, 300], "decider.max_switches_per_5min": [1, 20],
  score: [-100, 100], decider: [0, 1000], delay: [0, 180], replay: [0, 7200] };
// The 4th field marks a channel linked automatically (shared/built-in table), as the brain's /api/channels does.
const CHANNELS = [["espn", "ESPN", "D1vdtklRyHg"], ["espn2", "ESPN2", "Espn2Auto01", "builtin"], ["abc", "ABC", null], ["cbs", "CBS", "aB3dEfGhIjK"],
  ["fox", "FOX", "Zx9Yw8Vu7Ts"], ["nbc", "NBC", null], ["nflnetwork", "NFL Network", null], ["redzone", "NFL RedZone", "Rz0ne000001"],
  ["tnt", "TNT", null], ["nhlnetwork", "NHL Network", null], ["mlbnetwork", "MLB Network", null]].map(([key, label, code, source]) =>
  ({ key, label, code, source: code ? source || "you" : null, auto: !!source }));

function shiftTimes(data) {
  const d = nowS() - num(data.ts, nowS());
  (function walk(o) {
    if (!o || typeof o !== "object") return;
    for (const k of Object.keys(o)) {
      if (["ts", "since", "at", "start_time", "frozen_until", "server_time"].includes(k) && typeof o[k] === "number") o[k] += d;
      else walk(o[k]);
    }
  })(data);
}
const copy = (x) => JSON.parse(JSON.stringify(x));
const emit = () => { autoFlags(); mockBets(); if (H) H.state(copy(STATE)); };
/** Preview only: change the pretend brain's state from the console or a screenshot script, e.g.
    (await import("/static/rz-mock.js?v=N")).poke((S) => { S.mode.paused = true; }) */
export function poke(fn) { if (STATE) { fn(STATE, { byId, nowS }); emit(); } }
/* the brain's bets_view()/slips_view(): status and chance to cash (preview: made up from the game) */
function mockBets() {
  const fair = (p) => (p >= 0.5 ? `-${Math.round(100 * p / (1 - p))}` : `+${Math.round(100 * (1 - p) / p)}`);
  for (const b of STATE.bets || []) {
    const g = byId(b.game_id);
    b.live = !!g && g.phase === "live";
    if (b.status == null) b.status = !g ? "pending" : g.phase === "post" ? "won" : g.phase === "live" ? (b.sweat > 0.5 ? "losing" : "winning") : "pending";
    if (b.chance === undefined) b.chance = b.kind === "prop" ? null : b.status === "won" ? 1 : Math.max(0.08, Math.min(0.92, 0.75 - (b.sweat || 0) * 0.5));
    b.fair = b.chance != null && b.chance > 0 && b.chance < 1 ? fair(b.chance) : "";
  }
  const groups = {};
  for (const b of STATE.bets || []) if (b.slip) (groups[b.slip] = groups[b.slip] || []).push(b);
  STATE.slips = Object.entries(groups).filter(([, v]) => v.length > 1).map(([slip, v]) => {
    v.sort((a, c) => a.id - c.id);
    const hit = v.filter((b) => b.status === "won").length, lost = v.filter((b) => b.status === "lost").length;
    const going = v.filter((b) => !["won", "lost", "push"].includes(b.status));
    const p = lost ? 0 : going.reduce((acc, b) => acc * (b.chance == null ? 0.5 : b.chance), 1);
    return { slip, legs: v.map((b) => b.id), n: v.length, hit, lost, left: going.length, chance: Math.round(p * 1000) / 1000,
      fair: p > 0 && p < 1 ? fair(p) : "", state: lost ? "lost" : !going.length ? "won" : going.length === 1 && hit ? "last leg" : "live",
      stake: v[0].stake, to_win: v[0].to_win, odds: v[0].slip_odds };
  });
}
/* the brain's engine.auto_on(): would Auto switch to this game by itself? */
function mockChOf(g) { const [a, ...r] = String((g.where && g.where.target) || "").split(":"); const x = r.join(":"); return g.channel || (a === "youtubetv" ? (x.startsWith("st") ? "sundayticket" : x) : a === "prime" ? x || "prime" : a); }
/* the brain's fantasy group: games with a starter you follow, on a fantasy team you follow */
function mockFantasyIn(g) {
  const F = STATE.follow || {}, roster = F.roster || [];
  if (!roster.length) return (g.tags || []).some((t) => /fantasy|your (qb|wr|rb|te)/i.test(String(t.text || t)));
  const teamOn = (k) => !k || (F.teams || []).some((t) => t.key === k && t.on);
  const abbrs = [g.home && g.home.abbr, g.away && g.away.abbr];
  return roster.some((p) => p.on && teamOn(p.team_key) && (p.sport || "nfl") === g.league && abbrs.includes(p.team));
}
function mockInGroup(g, groups) {
  return groups.includes(g.league) || (groups.includes("ncaa") && ["ncaam", "ncaaw"].includes(g.league))
    || (groups.includes("myteams") && !!g.mine) || (groups.includes("fantasy") && mockFantasyIn(g))
    || (groups.includes("bets") && (STATE.bets || []).some((b) => b.game_id === g.id));
}
function autoFlags() {
  if (!STATE || !STATE.games) return;
  const A = STATE.autopilot = STATE.autopilot || {};
  const groups = A.groups || [], chans = A.channels || [];
  const picked = STATE.games.some((x) => x.in_auto) || !!A.picked;
  for (const g of STATE.games) {
    const ch = mockChOf(g);
    g.auto_on = !g.muted && (!chans.length || !ch || chans.includes(ch)) && (!(picked || groups.length) || !!g.in_auto || mockInGroup(g, groups));
  }
  const live = STATE.games.filter((g) => g.phase === "live");
  A.live = live.length; A.live_on = live.filter((g) => g.auto_on).length;
  A.everything = !picked && !groups.length && !chans.length && !STATE.games.some((g) => g.muted);
}
const byId = (id) => STATE.games.find((g) => g.id === id);
function saveAuto() {   // demo mode keeps what Auto follows in this browser
  const A = STATE.autopilot || {};
  try { localStorage.setItem("rz-mock-autopilot", JSON.stringify({ channels: A.channels || [], groups: A.groups || [], picked: !!A.picked })); } catch (e) { /* ignore */ }
}

const MOCK_ESPN = { on: false };
export async function startMock(handlers) {
  H = handlers;
  H.conn("mock");
  const [s, g, t, r] = await Promise.all([J("mock_state.json"), J("mock_game.json"), J("mock_teams.json"), J("mock_roster.json")]);
  if (!s) { H.conn("wait"); return; }
  shiftTimes(s);
  STATE = s; GAMES = g || { games: {} }; TEAMS = t || {}; ROSTERS = r || {};
  try {   // demo mode keeps what Auto switches between in this browser, as the real brain keeps it in its config
    const saved = JSON.parse(localStorage.getItem("rz-mock-autopilot") || "null");
    if (saved) { CONFIG.autopilot = saved; STATE.autopilot = { ...(STATE.autopilot || {}), ...saved }; }
  } catch (e) { /* private mode: start fresh */ }
  lastSwitch = nowS();
  STATE.popins = [];
  STATE.bet_follow = STATE.bet_follow || "helps";
  // Two TVs for the cast button (?notv=1: none yet). The user's real TV is a Samsung.
  STATE.health = STATE.health || {};
  STATE.health.sticks = Q.has("notv") ? [] : [
    { host: "10.2.8.122", name: "Big Dom", os: "Samsung S90C", state: "connected", kind: "samsung", role: "main", in_use: true },
    { host: "10.2.8.140", name: "Bedroom TV", os: "Samsung", state: "connected", kind: "samsung", role: "spare", in_use: false },
  ];
  emit();
  if (!Q.has("still")) setInterval(simulate, 9000);
  // Preview of a pop-in: a big play in another game while yours is in its finish (?popin=1 to see it at once).
  const q = (STATE.queue || [])[0];
  if (q && !Q.has("nopopin")) {
    const wait = Q.has("popin") ? 400 : 20000;
    setTimeout(() => {
      STATE.popins = [{ ...q, id: q.play_id, at: nowS(), why: "final two minutes", video: null, title: "", state: "finding" }];
      emit();
      setTimeout(() => { if (STATE.popins[0]) { STATE.popins[0] = { ...STATE.popins[0], video: "M7lc1UVf-VE", title: q.label, state: "ready" }; emit(); } }, 2500);
    }, wait);
  }
}

/* ---------- live-looking simulation ---------- */
function clockDown(g, secs) {
  const m = String(g.clock || "").match(/^(\d+):(\d\d)$/);
  if (!m) return;
  let left = Math.max(0, +m[1] * 60 + +m[2] - secs);
  g.clock = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
}
function simulate() {
  const live = STATE.games.filter((g) => g.phase === "live");
  for (const g of live) {
    if (g.league !== "mlb") clockDown(g, 12 + Math.floor(Math.random() * 25));
    g.score = Math.max(3, Math.min(99, Math.round(g.score + (Math.random() * 10 - 5))));
    g.moment = g.score;
    if (g.wp != null) g.wp = Math.max(0.02, Math.min(0.98, +(g.wp + (Math.random() * 0.08 - 0.04)).toFixed(3)));
    if (g.league === "nba" && Math.random() < 0.55) {
      const side = Math.random() < 0.5 ? "home" : "away";
      g[side].score += Math.random() < 0.35 ? 3 : 2;
    } else if (g.league === "nfl" && Math.random() < 0.12) {
      const s = g.situation || {};
      const side = g.home.abbr === s.possession ? "home" : "away";
      g[side].score += Math.random() < 0.7 ? 7 : 3;
    }
  }
  STATE.games.sort((a, b) => ({ live: 0, pre: 1, post: 2 }[a.phase] - { live: 0, pre: 1, post: 2 }[b.phase]) || b.score - a.score);
  // every ~45s the "TV" follows the hottest game (shows the hero transition)
  if (nowS() - lastSwitch > 40 && !STATE.mode.paused && !STATE.mode.locked_game) {
    autoFlags();
    const best = live.filter((g) => g.auto_on && g.id !== STATE.now.game_id).sort((a, b) => b.score - a.score)[0];
    if (best && Math.random() < 0.5 && !STATE.mode.pending_switch) headsUp(best);
  }
  syncNow();
  emit();
}
function syncNow() {
  if (!STATE.now) return;
  const g = byId(STATE.now.game_id);
  if (!g) return;
  const keep = { game_id: g.id, where: (g.where && g.where.label) || STATE.now.where, reason: STATE.now.reason,
    since: STATE.now.since, kind: STATE.now.kind, replay: STATE.now.replay };
  STATE.now = { ...copy(g), ...keep };
  for (const x of STATE.games) x.on_now = x.id === g.id;
}
/* the brain's heads-up: a banner for a few seconds before Auto switches; Stay calls it off */
function headsUp(g) {
  const s = Number((CONFIG.remote || {}).heads_up_s ?? 5);
  if (!s || !STATE.now) { switchTo(g.id, "better", g.reason || "best game on"); return; }
  STATE.mode.pending_switch = { game_id: g.id, matchup: g.matchup, at: nowS() + s, stay_on: STATE.now.matchup };
  STATE.next = { game_id: g.id, matchup: g.matchup, at: nowS() + s, headsup: true, reason: g.reason || "", why_waiting: "" };
  lastSwitch = nowS();
  setTimeout(() => {
    const p = STATE.mode.pending_switch;
    if (!p || p.game_id !== g.id) return;
    STATE.mode.pending_switch = null;
    STATE.next = null;
    switchTo(g.id, "better", g.reason || "best game on");
    emit();
  }, s * 1000);
}
function switchTo(id, kind, reason) {
  const g = byId(id);
  if (!g) return;
  lastSwitch = nowS();
  const from = STATE.now && STATE.now.game_id;
  STATE.log.unshift({ ts: nowS(), kind, to: id, matchup: g.matchup, reason, dry_run: STATE.mode.dry_run, ok: true,
    took: +(1.8 + Math.random() * 1.5).toFixed(1), logo: g.home.logo });
  STATE.log = STATE.log.slice(0, 12);
  STATE.now = { ...copy(g), game_id: id, where: (g.where && g.where.label) || "", reason, since: nowS(), kind: "live", replay: null };
  if (from) {
    const prev = byId(from);
    STATE.next = prev ? { game_id: prev.id, matchup: prev.matchup, reason: prev.reason, why_waiting: "watching for a break before going back" } : null;
  }
  syncNow();
}

/* ---------- mock endpoints ---------- */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const mineFor = (lg) => new Set(CONFIG.teams[lg] || []);
function teamsPayload() {
  const out = {};
  for (const [lg, rows] of Object.entries(TEAMS)) out[lg] = rows.map((t) => ({ ...t, mine: mineFor(lg).has(t.abbr) }));
  return out;
}
function gameForTeam(lg, id) {
  return copy(STATE.games.find((g) => g.league === lg && (g.home.id === id || g.away.id === id)) || null);
}

/* ---------- Follow tab (mirrors redzone/follow.py) ---------- */
const FL_NAMES = { nfl: "NFL", nba: "NBA", nhl: "NHL", mlb: "MLB", ncaaf: "College Football", ncaam: "Men's NCAA", ncaaw: "Women's NCAA", soccer: "Soccer", golf: "Golf" };
const FL_KEYS = { nfl: "fantasy.follow.players", ncaaf: "ncaaf.players", golf: "golf.players", soccer: "fantasy.fpl.players", nba: "nba.players", nhl: "nhl.players" };
const FL_ROSTER = ["ncaaf", "nba", "nhl"];
const cget = (path) => path.split(".").reduce((o, k) => (o && o[k] !== undefined ? o[k] : undefined), CONFIG);
function cset(path, v) { const ks = path.split("."); let o = CONFIG; for (const k of ks.slice(0, -1)) o = o[k] = o[k] || {}; o[ks[ks.length - 1]] = v; }
const flPlayer = (src, id) => (DEMO_PLAYERS[src] || []).find((p) => String(p.id) === String(id)) || {};
function flFollowing() {
  const out = [];
  for (const [lg, list] of Object.entries(CONFIG.teams || {})) for (const abbr of list || []) {
    const t = (TEAMS[lg] || []).find((r) => r.abbr === abbr) || {};
    out.push({ kind: "team", league: lg, id: abbr, name: t.name || abbr, sub: `${FL_NAMES[lg] || lg} team`, logo: t.logo || "", color: t.color || "" });
  }
  for (const id of cget("fantasy.follow.players") || []) { const p = flPlayer("fantasy", id); out.push({ kind: "player", league: "nfl", id: String(id), name: p.name || `Player ${id}`, sub: [p.pos, p.team, "NFL"].filter(Boolean).join(" · ") }); }
  for (const lg of FL_ROSTER) for (const x of cget(`${lg}.players`) || []) { const [id, name, team, pos] = String(x).split("|"); out.push({ kind: "player", league: lg, id, name: name || id, team, pos, sub: [pos, team, FL_NAMES[lg]].filter(Boolean).join(" · ") }); }
  for (const x of cget("golf.players") || []) { const [id, name] = String(x).split("|"); out.push({ kind: "player", league: "golf", id, name: name || id, sub: "Golf" }); }
  for (const id of cget("fantasy.fpl.players") || []) { const p = flPlayer("fpl", id); out.push({ kind: "player", league: "soccer", id: String(id), name: p.name || `Player ${id}`, sub: [p.pos, p.team, "Premier League"].filter(Boolean).join(" · ") }); }
  return out;
}
function flSearch(q) {
  q = q.toLowerCase().trim();
  if (q.length < 2) return [];
  const mine = new Set(flFollowing().map((x) => `${x.kind}:${x.league}:${x.id}`));
  const out = [];
  for (const [lg, rows] of Object.entries(TEAMS)) for (const t of rows || []) {
    if ((t.name || "").toLowerCase().includes(q) || (t.abbr || "").toLowerCase() === q || (t.short || "").toLowerCase().includes(q))
      out.push({ kind: "team", league: lg, id: t.abbr, name: t.name || t.abbr, team: t.abbr, sub: `${FL_NAMES[lg] || lg} team`, logo: t.logo || "", color: t.color || "" });
  }
  const P = { fantasy: ["nfl", "NFL"], ncaaf: ["ncaaf", "College Football"], golf: ["golf", "Golf"], fpl: ["soccer", "Premier League"], nba: ["nba", "NBA"], nhl: ["nhl", "NHL"] };
  for (const [src, [lg, nm]] of Object.entries(P)) for (const p of DEMO_PLAYERS[src] || []) {
    if (!p.name.toLowerCase().includes(q)) continue;
    out.push({ kind: "player", league: lg, id: String(p.id), name: p.name, team: p.team || "", pos: lg === "golf" ? "" : p.pos || "",
      sub: lg === "golf" ? ["Golf", p.event].filter(Boolean).join(" · ") : [p.pos, p.team, nm].filter(Boolean).join(" · ") });
  }
  for (const r of out) r.following = mine.has(`${r.kind}:${r.league}:${r.id}`);
  const pre = (r) => (r.name.toLowerCase().startsWith(q) ? 0 : 1);
  return out.sort((a, b) => pre(a) - pre(b) || (a.kind !== "team") - (b.kind !== "team") || a.name.localeCompare(b.name)).slice(0, 30);
}
function flSet(item, on) {
  const { kind, league: lg } = item, id = String(item.id || ""), name = String(item.name || id).replace(/\|/g, " ");
  if (!id) return { ok: false, message: "Nothing to follow" };
  if (kind === "team") {
    CONFIG.teams = CONFIG.teams || {};
    const cur = (CONFIG.teams[lg] || []).filter((x) => x !== id);
    CONFIG.teams[lg] = on ? [...cur, id] : cur;
  } else if (kind === "player" && FL_KEYS[lg]) {
    const cur = (cget(FL_KEYS[lg]) || []).map(String).filter((x) => x.split("|")[0] !== id);
    if (on) cur.push(FL_ROSTER.includes(lg) ? `${id}|${name}|${item.team || ""}|${item.pos || ""}` : lg === "golf" ? `${id}|${name}` : id);
    cset(FL_KEYS[lg], cur);
  } else return { ok: false, message: "Can't follow that" };
  applyConfig(); emit();
  return { ok: true, message: on ? `Following ${name}` : `Stopped following ${name}`, following: flFollowing() };
}

export async function mockApi(path, { method, body } = {}) {
  await sleep(140 + Math.random() * 160);
  const m = (method || (body !== undefined ? "POST" : "GET")).toUpperCase();
  const b = body || {};
  let x;
  if (path === "/api/state") return copy(STATE);
  if (path === "/api/follow/clear") {
    const want = new Set((b.leagues || []).flatMap((lg) => (lg === "ncaa" ? ["ncaam", "ncaaw"] : [lg])));
    for (const lg of want) { if (CONFIG.teams && CONFIG.teams[lg]) CONFIG.teams[lg] = []; if (FL_KEYS[lg]) cset(FL_KEYS[lg], []); }
    applyConfig(); emit();
    return { ok: true, message: "Cleared", following: flFollowing() };
  }
  if (path === "/api/follow" && m === "GET") return { ok: true, following: flFollowing() };
  if (path === "/api/follow") return flSet(b.item || {}, b.on !== false);
  if (path.startsWith("/api/follow/search?")) {
    const u = new URLSearchParams(path.split("?")[1]);
    const lg = u.get("league") || "", want = lg === "ncaa" ? ["ncaam", "ncaaw"] : lg ? [lg] : null;
    return { ok: true, results: flSearch(u.get("q") || "").filter((r) => !want || want.includes(r.league)) };
  }
  if ((x = path.match(/^\/api\/game\/([^/?]+)/))) {
    const g = byId(x[1]);
    const d = (GAMES.games && GAMES.games[x[1]]) || GAMES.default || { plays: [], wp_series: [], linescore: { home: [], away: [], labels: [] }, leaders: { home: [], away: [] }, venue: {} };
    if (!g) throw new Error("game not found");
    return { ...copy(d), game: copy(g), venue: d.venue && Object.keys(d.venue).length ? d.venue : g.venue };
  }
  if (path === "/api/teams") return teamsPayload();
  if ((x = path.match(/^\/api\/teams\/(\w+)\/(\d+)/))) {
    const [, lg, id] = x;
    const r = ROSTERS[`${lg}:${id}`];
    const base = (TEAMS[lg] || []).find((t) => t.id === id) || {};
    const team = { ...base, ...(r ? r.team : {}), mine: mineFor(lg).has(base.abbr) };
    if (!team.record) team.record = "";
    return { team, roster: r ? copy(r.roster) : [], game: gameForTeam(lg, id) };
  }
  if (path === "/api/settings" && m === "GET") return { config: copy(CONFIG), limits: copy(LIMITS), espn_login: !!MOCK_ESPN.on };
  if (path === "/api/fantasy/espn-login") {
    if (b.clear) { MOCK_ESPN.on = false; return { ok: true, message: "ESPN sign-in removed" }; }
    if (String(b.s2 || "").length < 20 || !b.swid) return { ok: false, message: "Paste both: espn_s2 is a long code, SWID looks like {ABC-123…}" };
    MOCK_ESPN.on = true; return { ok: true, message: "Saved on your computer. Your ESPN team shows up within a minute." };
  }
  if (path === "/api/settings") {
    deepMerge(CONFIG, b.changes || {}); applyConfig();
    if (b.changes && b.changes.bets && b.changes.bets.follow) STATE.bet_follow = b.changes.bets.follow;
    STATE.autopilot = { ...(STATE.autopilot || {}), channels: [...(cget("autopilot.channels") || [])], groups: [...(cget("autopilot.groups") || [])], picked: !!cget("autopilot.picked") };
    saveAuto();
    for (const b of (STATE.fantasy && STATE.fantasy.boards) || []) b.on = !((cget("fantasy.follow.teams") || []).length) || cget("fantasy.follow.teams").includes(b.key);
    const F = STATE.follow, fw = cget("fantasy.follow") || {};
    if (F) {   // what the brain would send back: which fantasy teams and starters are followed
      for (const t of F.teams || []) t.on = !(fw.teams || []).length || fw.teams.includes(t.key);
      for (const p of F.roster || []) p.on = !(fw.only || []).length || fw.only.includes(p.key);
    }
    autoFlags();
    emit(); return { ok: true, message: "Saved" };
  }
  if (path === "/api/settings/rollback") return { ok: true, message: "Undid the last change" };
  if (path === "/api/channels" && m === "GET") {
    const tonight = {};
    for (const g of STATE.games || []) { const k = String((g.where && g.where.target) || "").replace(/^youtubetv:/, ""); if (k && g.phase !== "post") (tonight[k] = tonight[k] || []).push(g.matchup); }
    return { channels: copy(CHANNELS).map((c) => ({ ...c, tonight: tonight[c.key] || [] })), overrides: {},
      prime: { tonight: (STATE.games || []).filter((g) => String((g.where && g.where.target) || "").startsWith("prime:")).map((g) => g.matchup), bare: true }, other_tonight: {},
      learn: { stick: true, running: false, learned: [], last: {} } };
  }
  if (path === "/api/channels/learn") return { ok: false, message: "Connect your Fire TV stick first (Setup → TV)" };
  if (path === "/api/remote") return { ok: true, message: "" };
  if (path === "/api/tv/find") { await new Promise((r) => setTimeout(r, 600)); return { ok: true, found: [{ ip: "192.168.1.60", name: "Living room TV", model: "QN55S90C", power: "on", paired: false }] }; }
  if (path === "/api/tv/pair") { await new Promise((r) => setTimeout(r, 800)); return { ok: true, name: "Living room TV", apps: ["youtubetv", "prime"], message: "Paired with Living room TV" }; }
  if (path === "/api/tv/test") {
    await new Promise((r) => setTimeout(r, 500));
    const back = b.resume && STATE._mockPrimeOpen && String(b.target).startsWith("youtubetv");
    STATE._mockPrimeOpen = String(b.target).startsWith("prime");
    return back ? { ok: true, took: 3, resumed: true, message: "Back in 3s (it was still open)" } : { ok: true, took: 14, message: "Sent in 14s" };
  }
  if (path === "/api/tv/use") {
    const tvs = (STATE.health && STATE.health.sticks) || [];
    const t = tvs.find((x) => x.host === b.host);
    if (!t) return { ok: false, message: "Pulse doesn't know that TV. Add it first." };
    for (const x of tvs) { x.in_use = x === t; x.role = x === t ? "main" : "spare"; }
    setTimeout(emit, 50);
    return { ok: true, message: `Now on ${t.name}`, tvs };
  }
  if (path === "/api/tv/resume") return { ok: true, message: b.on ? "Quick switching is on" : "Quick switching is off" };
  if (path === "/api/channels/remove") { const c = CHANNELS.find((c) => c.key === b.channel); if (c) c.code = null; return { ok: true, message: "Link removed" }; }
  if (path === "/api/channels/custom") { CHANNELS.push({ key: "c-x" + CHANNELS.length, label: b.name, code: "Cust0m00001", custom: true }); return { ok: true, message: "Channel saved" }; }
  if (path === "/api/channels/import") return b.save ? { ok: true, message: `Saved ${(b.keys || []).length} channels` } : { ok: true, found: [{ key: "espn2", label: "ESPN2", code: "Espn2000001", had: null }, { key: "tnt", label: "TNT", code: "Tnt00000001", had: null }], missed: ["Hallmark"] };
  if (path === "/api/channels") {
    const c = CHANNELS.find((c) => c.key === b.channel);
    const code = String(b.link || "").match(/watch\/([\w-]{6,})/);
    if (!code) return { ok: false, message: "That doesn't look like a tv.youtube.com/watch/… link" };
    if (c) Object.assign(c, { code: code[1], source: "you", auto: false });
    return { ok: true, message: `Saved (${code[1]})` };
  }
  if (path === "/api/override") {
    const g = byId(b.game_id);
    if (g) g.where = b.target ? { label: String(b.target).replace(/^youtubetv:/, "").toUpperCase() + " · YouTube TV", confidence: "sure", tunable: true, target: b.target } : g.where;
    emit();
    return { ok: true, message: "Saved — I'll remember this" };
  }
  if (path === "/api/bets/scan") {
    await new Promise((r) => setTimeout(r, 500));
    if (b.image) return { ok: false, message: "This PC can't read pictures yet. On iPhone: open the screenshot, tap the Live Text button, Select All, Copy, then paste here.", need_text: true };
    // Preview: pretend the slip names the first two live games.
    const live = STATE.games.filter((g) => g.phase === "live");
    if (!live.length || !String(b.text || "").trim()) return { ok: false, message: "Couldn't find a bet in that. Is the game on today?" };
    const [g1, g2] = live;
    const legs = [{ kind: "spread", game_id: g1.id, team: g1.home.abbr, line: -3.5, side: "", note: "", odds: -110, matchup: g1.matchup }];
    if (g2) legs.push({ kind: "total", game_id: g2.id, team: "", line: 221.5, side: "under", note: "", odds: -110, matchup: g2.matchup });
    legs.push({ kind: "prop", game_id: null, team: "", line: 49.5, side: "over", note: "Jalen Hurts 50+ Rushing Yards", odds: null, matchup: "" });
    return { ok: true, message: `Found ${legs.length} bets (1 without a game today)`, slip: { legs, stake: 10, to_win: 45, parlay: true, odds: 450 } };
  }
  if (path === "/api/bets/slip") {
    const legs = (b.slip && b.slip.legs) || [];
    const pickedOk = (b.pick || []).filter((i) => legs[i] && legs[i].game_id).length;
    const slipId = b.slip && b.slip.parlay && pickedOk > 1 ? "s" + Date.now() : null;
    let n = 0;
    for (const i of b.pick || []) {
      const l = legs[i];
      if (!l || !l.game_id) continue;
      const g = byId(l.game_id);
      const bet = { id: Date.now() % 100000 + i, game_id: l.game_id, matchup: g ? g.matchup : "", kind: l.kind, team: l.team || "", line: l.line,
        side: l.side || "", note: l.kind === "prop" ? l.note : "", sweat: g && g.phase === "live" ? 0.45 : 0,
        slip: slipId, odds: l.odds, stake: b.slip.stake, to_win: b.slip.to_win, slip_odds: slipId ? b.slip.odds : null };
      bet.label = "your bet: " + betText(bet);
      STATE.bets.unshift(bet);
      n++;
    }
    emit();
    return n ? { ok: true, message: `Added ${n} bet${n === 1 ? "" : "s"} — I'll follow the sweat` } : { ok: false, message: "Nothing to add: pick a game for each bet" };
  }
  if (path === "/api/bets" && m === "GET") return copy(STATE.bets);
  if (path === "/api/bets") {
    const g = byId(b.game_id);
    const bet = { id: Date.now() % 100000, game_id: b.game_id, matchup: g ? g.matchup : "", kind: b.kind, team: b.team || "", line: b.line,
      side: b.side || "", note: b.note || "", sweat: g && g.phase === "live" ? 0.45 : 0 };
    bet.label = "your bet: " + betText(bet);
    STATE.bets.unshift(bet);
    emit();
    return { ok: true, message: "Bet added — I'll prioritize the sweat" };
  }
  if ((x = path.match(/^\/api\/bets\/(\d+)\/result/))) {
    const t = STATE.bets.find((q) => String(q.id) === x[1]);
    if (t) t.status = b.result || "final";
    emit();
    return { ok: true, message: b.result === "won" ? "Marked as a hit" : "Marked as a miss" };
  }
  if ((x = path.match(/^\/api\/slips\/(\w+)/))) {
    STATE.bets = STATE.bets.filter((t) => t.slip !== x[1]);
    emit();
    return { ok: true, message: "Parlay removed" };
  }
  if ((x = path.match(/^\/api\/bets\/(\d+)/))) {
    STATE.bets = STATE.bets.filter((t) => String(t.id) !== x[1]);
    emit();
    return { ok: true, message: "Removed" };
  }
  if (path === "/api/lab") return labPayload();
  if (path === "/api/action") return action(b);
  return { ok: true, message: "(preview) saved" };
}

function betText(b) {
  if (b.kind === "spread") return `${b.team} ${num(b.line) > 0 ? "+" : ""}${b.line}`;
  if (b.kind === "moneyline") return `${b.team} ML`;
  if (b.kind === "total") return `${b.side === "under" ? "Under" : "Over"} ${b.line}`;
  return b.note || "Prop";
}
function deepMerge(t, s) {
  for (const [k, v] of Object.entries(s)) {
    if (v && typeof v === "object" && !Array.isArray(v)) { t[k] = t[k] || {}; deepMerge(t[k], v); } else t[k] = v;
  }
}
function applyConfig() {
  STATE.mode.dry_run = !!CONFIG.mode.dry_run;
  for (const g of STATE.games) {
    const mine = mineFor(g.league);
    g.mine = mine.has(g.home.abbr) || mine.has(g.away.abbr);
  }
}

function action(b) {
  const a = b.action, M = STATE.mode;
  const gid = b.game_id || (STATE.now && STATE.now.game_id);
  const g = byId(gid);
  let msg = "Done";
  switch (a) {
    case "stay": if (!M.pending_switch) { msg = "Nothing to call off"; break; } msg = `Staying on ${M.pending_switch.stay_on}`; M.pending_switch = null; if (STATE.next && STATE.next.headsup) STATE.next = null; lastSwitch = nowS(); break;
    case "pause": M.pending_switch = null; M.paused = true; M.state = "paused"; msg = "Auto-switching paused"; break;
    case "resume": M.paused = false; M.safe = false; M.frozen_until = null; M.state = "watching"; msg = "Back on autopilot"; break;
    case "dry_run": M.dry_run = !!b.value; CONFIG.mode.dry_run = M.dry_run; msg = b.value ? "Dry run on: the TV won't be touched" : "TV control ON"; break;
    case "focus": M.focus_game = gid; M.focus_mode = b.value || "focus"; msg = `Focused on ${g ? g.matchup : "that game"}`; if (g && STATE.now.game_id !== gid) switchTo(gid, "user", "you picked this game"); break;
    case "autopilot": M.focus_game = null; M.focus_mode = "autopilot"; msg = "Autopilot on"; break;
    case "only": case "unonly": {
      if (g) { g.in_auto = a === "only"; if (a === "only") g.muted = false; }
      const n = STATE.games.filter((x) => x.in_auto).length;
      STATE.autopilot = { ...(STATE.autopilot || {}), only: STATE.games.filter((x) => x.in_auto).map((x) => x.id) };
      msg = n ? `Auto switches between ${n} game${n === 1 ? "" : "s"}` : "Auto switches between all games again"; break;
    }
    case "suggest_dismiss": STATE.suggest = (STATE.suggest || []).filter((x) => x.game_id !== gid); msg = "OK, not adding it"; break;
    case "auto": {
      if (!g) { msg = "Pick a game"; break; }
      STATE.suggest = (STATE.suggest || []).filter((x) => x.game_id !== gid);
      if (b.value) { g.muted = false; autoFlags(); if (!g.auto_on) g.in_auto = true; msg = `Auto can switch to ${g.matchup}`; }
      else { g.in_auto = false; g.boosted = false; autoFlags(); if (g.auto_on) g.muted = true; msg = `Auto won't switch to ${g.matchup}`; }
      STATE.autopilot = { ...(STATE.autopilot || {}), only: STATE.games.filter((x) => x.in_auto).map((x) => x.id) };
      break;
    }
    case "must": {
      if (!g) { msg = "Pick a game"; break; }
      if (b.value) { g.muted = false; autoFlags(); if (!g.auto_on) g.in_auto = true; g.boosted = true; msg = `Must watch: ${g.matchup}`; }
      else { g.boosted = false; msg = `${g.matchup} is a normal game again`; }
      break;
    }
    case "auto_all":
      for (const x of STATE.games) { x.muted = false; x.in_auto = false; }
      CONFIG.autopilot = { ...(CONFIG.autopilot || {}), groups: [], picked: false };
      STATE.autopilot = { ...(STATE.autopilot || {}), only: [], groups: [], picked: false };
      saveAuto();
      msg = "Auto can switch to every game"; break;
    case "auto_mine":
      for (const x of STATE.games) { x.muted = false; x.in_auto = false; }
      CONFIG.autopilot = { ...(CONFIG.autopilot || {}), groups: ["fantasy", "myteams", "bets"], picked: false };
      STATE.autopilot = { ...(STATE.autopilot || {}), only: [], groups: ["fantasy", "myteams", "bets"], everything: false, picked: false };
      saveAuto();
      msg = "Auto follows your teams, fantasy players and bets"; break;
    case "auto_none":
      for (const x of STATE.games) { x.in_auto = false; x.boosted = false; x.muted = false; }   // start from zero
      CONFIG.autopilot = { ...(CONFIG.autopilot || {}), groups: [], picked: true };
      STATE.autopilot = { ...(STATE.autopilot || {}), only: [], groups: [], picked: true };
      saveAuto();
      msg = "Auto is off for every game: turn on the ones you want"; break;
    case "only_clear": for (const x of STATE.games) x.in_auto = false; STATE.autopilot = { ...(STATE.autopilot || {}), only: [] }; msg = "Auto switches between all games again"; break;
    case "boost": case "unboost": if (g) g.boosted = a === "boost"; msg = `${a === "boost" ? "Boosted" : "Unboosted"} ${g ? g.matchup : ""}`; break;
    case "mute": case "unmute": if (g) g.muted = a === "mute"; msg = `${a === "mute" ? "Muted" : "Unmuted"} ${g ? g.matchup : ""}`; break;
    case "lock": M.locked_game = gid; M.state = "locked"; msg = `Staying on ${g ? g.matchup : "this game"}`; break;
    case "unlock": M.locked_game = null; M.state = "watching"; msg = "Unlocked"; break;
    case "watch": if (g) switchTo(gid, "user", "you picked this game"); msg = `Switching to ${g ? g.matchup : "that game"}`; break;
    case "skip": {
      const cur = STATE.now && byId(STATE.now.game_id);
      if (cur) cur.muted = true;
      const best = STATE.games.filter((x) => x.phase === "live" && !x.muted).sort((p, q) => q.score - p.score)[0];
      if (best) switchTo(best.id, "better", best.reason || "best game on");
      msg = `Skipping ${cur ? cur.matchup : "this game"} for 5 minutes`; break;
    }
    case "back": {
      const prev = STATE.log.find((l) => l.to !== (STATE.now && STATE.now.game_id));
      if (!prev) return { ok: false, message: "Nowhere to go back to" };
      switchTo(prev.to, "user", "back to where you were");
      msg = `Back to ${prev.matchup}`; break;
    }
    case "popin_seen":
      STATE.popins = (STATE.popins || []).filter((x) => x.id !== String(b.value));
      STATE.queue = STATE.queue.filter((x) => x.play_id !== String(b.value));
      msg = "Got it — it won't replay on the TV"; break;
    case "popin_close":
      STATE.popins = (STATE.popins || []).filter((x) => x.id !== String(b.value));
      msg = "Closed — it can still replay on the TV at the next break"; break;
    case "replay": {
      STATE.popins = (STATE.popins || []).filter((x) => x.id !== String(b.value));
      const q = STATE.queue.find((x) => x.play_id === String(b.value));
      if (!q) return { ok: false, message: "That replay isn't available anymore" };
      switchTo(q.game_id, "replay", `catch-up: ${q.label}`);
      STATE.now.kind = "replay";
      STATE.now.replay = { label: q.label, game_id: q.game_id, play_id: q.play_id };
      STATE.queue = STATE.queue.filter((x) => x !== q);
      msg = `Replaying: ${q.label.slice(0, 60)}`; break;
    }
    case "vote": STATE.feedback = STATE.feedback || {}; STATE.feedback[b.value > 0 ? "up" : "down"] = num(STATE.feedback[b.value > 0 ? "up" : "down"]) + 1; msg = "Thanks — logged for training"; break;
    case "saw_it": msg = "Delay 44s (±3) for FOX · YouTube TV"; break;
    case "label": msg = `Labeled: ${b.value}`; break;
    default: return { ok: false, message: `Unknown action ${a}` };
  }
  for (const x of STATE.games) x.focus = x.id === M.focus_game;
  syncNow();
  setTimeout(emit, 60);
  return { ok: true, message: msg };
}

function labPayload() {
  return {
    backtests: [
      { title: "Sunday 1pm slate · Dec 14 (8 games)", summary: { mid_play_cuts: 0, big_plays_live: "27/82 (33%)", your_team_big_plays_live: "8/11", dead_air_pct: 20.2, switches_per_hour: 15.1, switches: 49 } },
      { title: "Sunday 4pm slate · Nov 30 (3 games)", summary: { mid_play_cuts: 0, big_plays_live: "19/29 (66%)", your_team_big_plays_live: "0/0", dead_air_pct: 35.7, switches_per_hour: 6.5, switches: 21 } },
    ],
    optimize: {
      slates: 14,
      current: { score: -1907.19, big_seen_pct: 92.4, big_live_pct: 39.0, dead_air_pct: 16.1, switches_per_hour: 26.8, mid_play_cuts: 2,
        params: { "decider.switch_margin": 10, "decider.min_dwell_s": 45, "decider.chase_min_dwell_s": 20, "replay.clip_s": 15 } },
      best: { score: -1903.05, big_seen_pct: 94.4, big_live_pct: 37.9, dead_air_pct: 12.7, switches_per_hour: 27.3, mid_play_cuts: 2,
        params: { "decider.switch_margin": 10, "decider.min_dwell_s": 60, "decider.chase_min_dwell_s": 15, "replay.clip_s": 12 } },
    },
    feedback: STATE.feedback || {},
  };
}
