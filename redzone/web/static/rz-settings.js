/* RedZone Everything — Settings: TV control (dry run), microphone, announcer, teams, leagues, fantasy,
   how it picks (sliders + every weight), YouTube TV + Sunday Ticket channels, health. */

import {
  app, ACTIONS, CHANGES, INPUTS, hooks, store, attr, esc, num, get, arr, LEAGUES, TEAM_LEAGUES, LEAGUE_NAME, gameById, matchupWords, vibrate,
} from "./rz-core.js?v=54";
import { patch } from "./rz-dom.js?v=54";
import { icon, logo, leagueImg, empty, sec, screenHead, skel, seg } from "./rz-ui.js?v=54";
import { confirmSheet, toast, openSheet, sheetById } from "./rz-sheet.js?v=54";
import { autoMode } from "./rz-auto.js?v=54";
import { api, act } from "./rz-api.js?v=54";
import { loadTeams, teamList } from "./rz-detail.js?v=54";
import { showTeams } from "./rz-games.js?v=54";
import { alertsSupported, alertsOn } from "./rz-alerts.js?v=54";
import { channelsCard, openRemote } from "./rz-channels.js?v=54";
import { tvLine } from "./rz-tvsetup.js?v=54";
import { loadFollow } from "./rz-follow.js?v=54";

const ui = app.ui;
ui.pending = ui.pending || {};
ui.announcer = store.get("announcer", false) === true;

let loading = null;
export function loadSettings(force = false) {
  if (loading) return loading;
  if (app.settings && !app.settings.error && !force) return Promise.resolve(app.settings);
  loading = Promise.all([api("/api/settings"), api("/api/channels").catch(() => null)])
    .then(([s, ch]) => { app.settings = s || {}; if (ch) app.channels = ch; ui.pending = {}; })
    .catch((e) => { app.settings = { error: e.message }; })
    .finally(() => { loading = null; hooks.renderScreen("settings"); });
  return loading;
}

const cfg = (path) => (path in ui.pending ? ui.pending[path] : get(app.settings && app.settings.config, path));
function limitFor(path) {
  const L = (app.settings && app.settings.limits) || {};
  let best = null;
  for (const k of Object.keys(L)) if ((path === k || path.startsWith(k + ".")) && (!best || k.length > best.length)) best = k;
  return best ? L[best] : null;
}
const SIMPLE = [
  ["score.personal.my_team", "Your-team boost", "How far your teams jump the line", 0, 60, 1],
  ["score.personal.bet_max", "Bet boost", "Extra priority while a bet is sweating", 0, 60, 1],
  ["decider.switch_margin", "Switch margin", "How much better a game must be to switch", 0, 30, 1],
  ["decider.min_dwell_s", "Minimum stay", "Seconds before it may leave a game", 10, 180, 5],
  ["decider.max_switches_per_5min", "Max switches / 5 min", "Hard cap on channel flipping", 1, 12, 1],
];

export function renderSettings(root) {
  if (!app.settings) loadSettings();
  if (!app.teams) loadTeams();
  const S = app.S || {};
  const m = S.mode || {};
  const dry = m.dry_run !== false;
  const head = screenHead("Setup", "Everything saves to your computer");
  if (!app.follow) loadFollow();
  const tl = tvLine(S);
  const nFollow = arr(app.follow).length;
  const fanOk = !!(S.fantasy && !S.fantasy.error);
  const chs = arr(get(app.channels, "channels"));
  const nLinked = chs.filter((c) => c.code).length;
  const done = (ok) => `<span class="ck ${ok ? "ck--on" : ""}" aria-label="${ok ? "Done" : "Not done yet"}">${ok ? icon("check") : ""}</span>`;
  const item = (ok, ic, title, body, right) => `<div class="set-r ck-r">${done(ok)}<span class="ic">${icon(ic)}</span><div class="grow"><div class="t1">${title}</div><div class="t2">${body}</div></div>${right}</div>`;
  const openBtn = (k, label) => `<button class="btn btn--sm ${ui.setShow === k ? "btn--good" : "btn--ghost"}" data-act="set-show" data-k="${k}" aria-expanded="${ui.setShow === k}">${ui.setShow === k ? "Close" : label}</button>`;
  const tv = `${sec("Get set up", { key: "s-ck" })}<div class="card set" data-key="tv" id="tv-control">
    ${item(tl.ok, "tv", "Your TV", esc(tl.text), `<button class="btn btn--sm ${tl.ok ? "btn--ghost" : "btn--primary"}" data-act="${tl.ok ? "open-cast" : "tvs-open"}">${tl.ok ? "TVs" : "Set up"}</button>`)}
    ${item(!dry, "power", "Change the TV for real", dry ? "Practice mode: it shows what it <i>would</i> do. The TV isn't touched." : "On: Pulse changes channels by itself.",
      `<label class="switch switch--danger"><input type="checkbox" data-change="tv-control" ${dry ? "" : "checked"} aria-label="Change the TV for real"><span></span></label>`)}
    ${item(nFollow > 0, "star", "Teams and players", nFollow ? `Following ${nFollow}` : "Pick who Pulse chases", `<button class="btn btn--sm btn--ghost" data-go="follow">Pick</button>`)}
    ${item(true, "autopilot", "Games Pulse follows", esc(autoText(S)), `<button class="btn btn--sm btn--primary" data-act="open-autolist">Pick</button>`)}
    ${item(fanOk, "users", "Your fantasy team", fanOk ? `${esc(S.fantasy.me)}${S.fantasy.opponent ? ` vs ${esc(S.fantasy.opponent)}` : ""}` : S.fantasy && S.fantasy.error ? esc(S.fantasy.error) : "Sleeper or ESPN: Pulse follows your starters", `<button class="btn btn--sm ${fanOk ? "btn--ghost" : "btn--primary"}" data-act="open-fantasy">${fanOk ? "Edit" : "Connect"}</button>`)}
    ${item(nLinked > 0, "link", "Channels", nLinked ? `${nLinked} linked` : "Link your YouTube TV channels", openBtn("channels", nLinked ? "Edit" : "Link"))}
  </div>`;
  const everyday = `${sec("Everyday", { key: "s-every" })}<div class="card set" data-key="every">
    <div class="set-r"><span class="ic">${icon("zap")}</span><div class="grow"><div class="t1">Big plays on this phone</div>
      <div class="t2">When your game is in its finish, a big play elsewhere pops up here and the TV stays put.</div>
      <div style="margin-top:8px">${seg([["finish", "During finishes"], ["always", "Every missed play"], ["off", "Off"]].map(([v, l]) => ({ v, html: esc(l) })), cfg("popin.mode") || "finish", { act: "popin-mode", label: "Big plays on this phone" })}</div></div></div>
    <div class="set-r"><span class="ic">${icon("sound")}</span><div class="grow"><div class="t1">Announcer</div>
      <div class="t2">A short spoken callout on this phone whenever the TV switches.</div></div>
      ${ui.announcer ? `<button class="btn btn--sm btn--good" data-act="announcer-test">${icon("sound")}Test</button><button class="btn btn--sm btn--ghost" data-act="announcer-off" aria-label="Turn announcer off">Off</button>`
        : `<button class="btn btn--sm" data-act="announcer-on">Turn on</button>`}</div>
  </div>`;
  const mic = `<div class="card set" data-key="mic"><div class="set-r"><span class="ic ic--purple">${icon("mic")}</span><div class="grow"><div class="t1">Microphone calibration</div>
      <div class="t2">Listens for crowd roars to measure your delay; nothing is recorded.</div></div>
      <label class="switch"><input type="checkbox" data-change="mic" ${m.mic ? "checked" : ""} aria-label="Microphone calibration"><span></span></label></div></div>`;

  if (!app.settings || app.settings.error) {
    const body = !app.settings ? `<div class="card card-pad">${skel("line", 6, 'style="margin:12px 0"')}</div>`
      : `<div class="card">${empty("plays", "Settings didn't load", esc(app.settings.error), `<button class="btn btn--sm" data-act="settings-reload">${icon("undo")}Try again</button>`, "empty--sm", "set-err")}</div>`;
    patch(root, head + tv + everyday + body + healthSec(S));
    return;
  }

  const teams = `${sec("Your teams", { key: "s-teams", aside: "Biggest boost" })}<div class="card card-pad" data-key="teams"><div class="my-team-rows">${TEAM_LEAGUES.map((lg) => {
    const list = teamList(lg);
    const mine = list.length ? list.filter((t) => t.mine) : arr(cfg(`teams.${lg}`)).map((abbr) => ({ abbr, color: "" }));
    return `<div class="mtr">${leagueImg(lg)}<span class="lbl">${lg === "ncaam" || lg === "ncaaw" ? `${lg === "ncaam" ? "Men's" : "Women's"} NCAA<br><small class="muted">bracket picks</small>` : LEAGUE_NAME[lg]}</span><div class="chips">${mine.map((t) => `<span class="tteam">${logo(t, { size: 24 })}${esc(t.abbr)}</span>`).join("") || `<span class="dim" style="font-size:13px">None</span>`}</div>
      <button class="btn btn--sm btn--ghost" data-act="edit-teams" data-lg="${lg}" aria-label="Edit ${LEAGUE_NAME[lg]} teams">Edit</button></div>`;
  }).join("")}</div></div>`;

  const leagues = `${sec("Leagues", { key: "s-lg" })}<div class="card set" data-key="leagues">${LEAGUES.map((lg) => `<div class="set-r">${leagueImg(lg)}<div class="grow"><div class="t1">${LEAGUE_NAME[lg]}</div></div>
    <label class="switch"><input type="checkbox" data-change="league-toggle" data-lg="${lg}" ${cfg(`mode.leagues.${lg}`) === false ? "" : "checked"} aria-label="${LEAGUE_NAME[lg]}"><span></span></label></div>`).join("")}</div>`;

  const f = S.fantasy;
  const fan = `${sec("Fantasy", { key: "s-fan" })}<div class="card card-pad" data-key="fantasy" id="fantasy">
    <div class="row" style="gap:10px;margin-bottom:12px">${f && !f.error ? `<span class="hdot hdot--g"></span><span style="font-size:13.5px">Connected: <b>${esc(f.me)}</b> vs ${esc(f.opponent)}</span>`
      : f && f.error ? `<span class="hdot hdot--y"></span><span style="font-size:13.5px">${esc(f.error)}</span>` : `<span class="hdot"></span><span class="muted" style="font-size:13.5px">Not set up. Add Sleeper and/or ESPN: the TV follows your starters from game to game.</span>`}</div>
    <label class="overline" for="fan-sleeper" style="display:block;margin-bottom:6px">Sleeper username</label>
    <input id="fan-sleeper" class="input" placeholder="e.g. touchdowntom" value="${attr(cfg("fantasy.sleeper.username") ?? "")}" data-input="fan" autocomplete="off" autocapitalize="off">
    <label class="overline" for="fan-sleeper-league" style="display:block;margin:12px 0 6px">Sleeper league ID <span style="text-transform:none;letter-spacing:0;font:500 12px var(--font-ui)">(empty = all your leagues)</span></label>
    <input id="fan-sleeper-league" class="input" inputmode="numeric" placeholder="optional" value="${attr(cfg("fantasy.sleeper.league_id") ?? "")}" data-input="fan" autocomplete="off">
    <label class="overline" for="fan-league" style="display:block;margin:16px 0 6px">ESPN league ID</label>
    <input id="fan-league" class="input" inputmode="numeric" placeholder="e.g. 1234567" value="${attr(cfg("fantasy.league_id") ?? "")}" data-input="fan" autocomplete="off">
    <label class="overline" for="fan-team" style="display:block;margin:12px 0 6px">Team number <span style="text-transform:none;letter-spacing:0;font:500 12px var(--font-ui)">(0 = figure it out)</span></label>
    <input id="fan-team" class="input" inputmode="numeric" placeholder="0" value="${attr(cfg("fantasy.team_id") ?? 0)}" data-input="fan" autocomplete="off">
    <details class="adv" style="margin-top:14px"${ui.fanMore ? " open" : ""} data-keep-open><summary data-act="fan-more">Basketball and hockey ${icon("chevron-down")}</summary>
      <label class="overline" for="fan-nba-league" style="display:block;margin:10px 0 6px">ESPN fantasy basketball league ID</label>
      <input id="fan-nba-league" class="input" inputmode="numeric" placeholder="optional" value="${attr(cfg("fantasy.nba.league_id") ?? "")}" data-input="fan" autocomplete="off">
      <label class="overline" for="fan-nhl-league" style="display:block;margin:12px 0 6px">ESPN fantasy hockey league ID</label>
      <input id="fan-nhl-league" class="input" inputmode="numeric" placeholder="optional" value="${attr(cfg("fantasy.nhl.league_id") ?? "")}" data-input="fan" autocomplete="off">
      <div class="set-r"><div class="grow"><div class="t1">Sleeper basketball leagues</div><div class="t2 muted" style="font-size:12.5px">From your Sleeper username. Sleeper has no hockey.</div></div>
        <label class="switch"><input id="fan-nba-sleeper" type="checkbox" ${cfg("fantasy.nba.sleeper") === false ? "" : "checked"} aria-label="Sleeper basketball leagues"><span></span></label></div>
      <div class="overline" style="margin:12px 0 6px">NBA plays worth switching for</div>
      ${seg([["clutch", "Clutch only"], ["threes", "+ threes & dunks"], ["off", "Off"]].map(([v, l]) => ({ v, html: esc(l) })), cfg("fantasy.follow.nba_plays") || "clutch", { act: "nba-plays", label: "NBA plays" })}
      <div class="t2 muted" style="font-size:12.5px;margin-top:6px">Hockey: your players' goals and assists. Basketball: buckets in the last 2:00 of a close game (every basket would be dozens a night). Games with your players get a boost either way.</div>
    </details>
    <button class="btn btn--primary btn--block" style="margin-top:14px" data-act="fan-save">Save fantasy league</button></div>`;

  const sliders = `${sec("How it picks", { key: "s-pick" })}<div class="card set" data-key="pick">${SIMPLE.map(([path, label, help, lo, hi, step]) => {
    const lim = limitFor(path);
    const min = lim ? Math.max(lo, lim[0]) : lo, max = lim ? Math.min(hi, lim[1]) : hi;
    const v = num(cfg(path), min);
    const p = ((v - min) / Math.max(1, max - min)) * 100;
    return `<div class="slider"><div class="slider-top"><span class="t1">${esc(label)}</span><span class="val tnum" data-val-for="${attr(path)}">${esc(v)}</span></div>
      <div class="t2">${esc(help)}</div>
      <input class="range" type="range" min="${min}" max="${max}" step="${step}" value="${v}" style="--p:${p.toFixed(1)}" data-sync data-input="slider" data-path="${attr(path)}" aria-label="${attr(label)}"></div>`;
  }).join("")}
    <details class="adv"${ui.advOpen ? " open" : ""} data-keep-open><summary data-act="adv-toggle">Advanced — every weight ${icon("chevron-down")}</summary>${advanced()}</details></div>`;

  const n = Object.keys(ui.pending).length;
  const save = n ? `<div class="savebar" data-key="savebar"><div class="savebar-in"><span class="t">${n} unsaved change${n === 1 ? "" : "s"}</span>
    <button class="btn btn--sm btn--ghost" data-act="settings-discard">Discard</button><button class="btn btn--sm btn--primary" data-act="settings-save">Save</button></div></div>` : "";

  const shown = ui.setShow === "channels" ? `<div data-key="show-ch">${channelsCard()}</div>` : "";
  const adv = ui.setAdv ? teams + leagues + collegeFootballCard() + madnessGolfCard() + followCard(S.follow || {}) + fplSettings(S.fpl) + sliders
    + `<button class="btn btn--ghost btn--block" style="margin-top:10px" data-act="settings-undo" data-key="undo">${icon("undo")}Undo last save</button>`
    + sundayTicket() + sec("Microphone", { key: "s-mic" }) + mic + healthSec(S)
    + `<button class="btn btn--ghost btn--block" style="margin-top:10px" data-act="go-lab" data-key="go-lab">${icon("flask")}Lab: tune how it scores moments</button>` : "";
  patch(root, head + tv + shown + everyday + sharingCard()
    + `<button class="set-adv" data-act="set-adv" data-key="set-adv" aria-expanded="${!!ui.setAdv}">${icon("sliders")}<span class="grow"><b>Advanced</b><small>Leagues, how it picks, Sunday Ticket, health and more</small></span>${icon("chevron-down", ui.setAdv ? "rot" : "")}</button>`
    + adv
    + `<div class="foot-note" data-key="foot">Pulse · home network only</div>` + save);
}

ACTIONS["set-show"] = (el) => { ui.setShow = ui.setShow === el.dataset.k ? "" : el.dataset.k; hooks.renderScreen("settings");
  if (ui.setShow) setTimeout(() => { const c = document.querySelector(ui.setShow === "fantasy" ? '[data-key="show-fan"]' : '[data-key="show-ch"]'); if (c) c.scrollIntoView({ behavior: "smooth", block: "start" }); }, 60); };
ACTIONS["set-adv"] = () => { ui.setAdv = !ui.setAdv; hooks.renderScreen("settings"); };

function autoText(S) {
  const A = (S && S.autopilot) || {};
  const m = autoMode(S);
  return m === "all" ? "Every game, like RedZone" : m === "mine" ? "My stuff: your teams, fantasy players and bets"
    : `Only games you pick${num(A.live) ? ` · ${num(A.live_on)} of ${num(A.live)} live on` : ""}`;
}

function advanced() {
  const c = (app.settings && app.settings.config) || {};
  return ["score", "decider", "replay", "delay", "break_lengths_s", "polling"].filter((g) => c[g]).map((g) => {
    const leaves = [];
    (function walk(o, p) {
      for (const [k, v] of Object.entries(o || {})) {
        const path = p ? `${p}.${k}` : k;
        if (v && typeof v === "object" && !Array.isArray(v)) walk(v, path);
        else if (typeof v === "number") leaves.push(path);
      }
    })(c[g], g);
    return `<div class="adv-g"><h5>${esc(g.replace(/_/g, " "))}</h5>${leaves.map((path) => {
      const lim = limitFor(path);
      return `<div class="adv-r"><label for="adv-${attr(path)}">${esc(path.slice(g.length + 1).replace(/_/g, " ").replace(/\./g, " › "))}</label>
        <input id="adv-${attr(path)}" class="${path in ui.pending ? "changed" : ""}" inputmode="decimal" value="${attr(cfg(path))}" data-sync data-change="adv" data-path="${attr(path)}" ${lim ? `data-min="${lim[0]}" data-max="${lim[1]}"` : ""}></div>`;
    }).join("")}</div>`;
  }).join("");
}

function sundayTicket() {
  return `${sec("Sunday Ticket", { key: "s-st", aside: "16 game channels" })}<div class="card card-pad" data-key="st">
    <label class="overline" for="st-links" style="display:block;margin-bottom:8px">Paste all 16 Sunday Ticket channel links</label>
    <textarea id="st-links" class="input" rows="4" style="height:auto;padding:12px 14px;resize:vertical;font-size:14px" placeholder="One link per line — tv.youtube.com/watch/…" autocapitalize="off" spellcheck="false"></textarea>
    <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:12px">
      <button class="btn" data-act="st-save">${icon("link")}Save links</button>
      <button class="btn" data-act="st-scan">${icon("wand")}Scan now</button></div>
    <p class="dim" style="margin:10px 2px 0;font-size:12.5px;line-height:1.4">Scanning flips through the Sunday Ticket channels on the TV to learn which game is on which.</p></div>`;
}

const SRC_NAME = { espn_scoreboard: "ESPN scoreboard", espn_summary: "ESPN play-by-play", nhl: "NHL feed", nba: "NBA feed", espn_fastcast: "ESPN push" };
function healthSec(S) {
  const h = S.health || {};
  const rows = [];
  for (const s of arr(h.sources)) {
    const cls = s.benched ? "r" : !s.ok ? "y" : num(s.age_s, 999) > 60 ? "y" : "g";
    const nm = SRC_NAME[s.name] || String(s.name || "").replace(/^espn[:_]/i, "ESPN ").replace(/_/g, " ");
    rows.push(`<div class="health-r"><span class="hdot hdot--${cls}"></span><div class="grow"><div class="t1">${esc(nm)}</div>${s.benched ? `<div class="t2" style="color:var(--danger-ink)">Benched after errors</div>` : ""}</div>
      <span class="meta">${s.age_s != null ? `${Math.round(s.age_s)}s ago` : "—"}${num(s.errors) ? ` · ${num(s.errors)} err` : ""}</span></div>`);
  }
  for (const st of arr(h.sticks)) {
    const cls = st.state === "connected" ? "g" : st.state === "unauthorized" ? "y" : "r";
    rows.push(`<div class="health-r"><span class="hdot hdot--${cls}"></span><div class="grow"><div class="t1">${esc(st.name || st.host)}${st.role ? ` <span class="dim" style="font-weight:500">· ${esc(st.role)}</span>` : ""}</div><div class="t2">${esc(st.os, "")}${st.host ? ` · ${esc(st.host)}` : ""}</div></div>
      <span class="meta">${esc(st.state === "unauthorized" ? "Approve on TV" : st.state)}</span></div>`);
  }
  if (h.tv) {
    const ok = /on|connected|ok/i.test(h.tv.state || "");
    rows.push(`<div class="health-r"><span class="hdot ${ok ? "hdot--g" : h.tv.state && h.tv.state !== "unknown" ? "hdot--y" : ""}"></span><div class="grow"><div class="t1">TV</div></div><span class="meta">${esc(h.tv.state)}</span></div>`);
  }
  if (h.adb !== undefined) rows.push(`<div class="health-r"><span class="hdot ${h.adb ? "hdot--g" : "hdot--r"}"></span><div class="grow"><div class="t1">ADB (stick control)</div></div><span class="meta">${h.adb ? "ready" : "missing"}</span></div>`);
  const race = Object.entries(h.race || {});
  if (race.length) {
    rows.push(`<div class="health-r"><span class="hdot"></span><div class="grow"><div class="t1">Fastest feed</div><div class="t2">${race.sort((a, b) => num(get(b[1], "first")) - num(get(a[1], "first")))
      .map(([k, v]) => `${esc(SRC_NAME[k] || k)}: first ${num(get(v, "first"))}× · +${num(get(v, "avg_lag_s")).toFixed(1)}s`).join("<br>")}</div></div></div>`);
  }
  return `${sec("Health", { key: "s-health" })}<div class="card set" data-key="health">${rows.join("") || `<div class="health-r"><span class="hdot"></span><span class="muted" style="font-size:13px">Waiting for the first health report…</span></div>`}</div>`;
}

/* ---------- College football: teams and players you pick (not fantasy) ---------- */
const CFB_SCOPES = [["playoff", "Playoff & bowls"], ["ranked", "+ Top 25"], ["all", "All Division I"]];
function cfbPicks() {
  return arr(cfg("ncaaf.players")).map((x) => { const [id, name, team, pos] = String(x).split("|"); return { id, name: name || id, team: team || "", pos: pos || "", raw: x }; });
}
function collegeFootballCard() {
  const picks = cfbPicks();
  const ids = picks.map((p) => p.id);
  const results = arr(ui.cfbResults);
  return `${sec("College football", { key: "s-cfb" })}<div class="card card-pad" data-key="cfb" id="cfb">
    <div class="overline" style="margin-bottom:6px">Games to watch</div>
    ${seg(CFB_SCOPES.map(([v, l]) => ({ v, html: esc(l) })), cfg("ncaaf.scope") || "ranked", { act: "ncaaf-scope", label: "College football games" })}
    <div class="t2 muted" style="font-size:12.5px;margin-top:6px">The Playoff and bowl games, your teams and your players' teams always count. Upsets in the making (an unranked team or a big underdog ahead or within a score late) jump the line.</div>
    <button class="btn btn--sm" style="margin-top:10px" data-act="edit-teams" data-lg="ncaaf">${icon("star")}Your college teams</button>
    <div class="overline" style="margin:18px 0 6px">Players to follow</div>
    <input class="input" placeholder="Search this week's teams, e.g. Arch Manning" value="${attr(ui.cfbQ || "")}" data-input="cfb-q" autocomplete="off" autocapitalize="off" aria-label="Search college football players">
    ${results.length ? `<div style="margin-top:6px">${results.map((p) => `<div class="set-r" style="min-height:44px;padding:6px 0"><div class="grow"><div class="t1">${esc(p.name)}</div><div class="t2 muted" style="font-size:12.5px">${esc([p.pos, p.team, p.jersey ? `#${p.jersey}` : ""].filter(Boolean).join(" · "))}</div></div>
      ${ids.includes(p.id) ? `<span class="muted" style="font-size:13px">Following</span>` : `<button class="btn btn--sm" data-act="ncaaf-add" data-id="${attr(p.id)}" data-name="${attr(p.name)}" data-team="${attr(p.team)}" data-pos="${attr(p.pos)}">Follow</button>`}</div>`).join("")}</div>`
      : ui.cfbQ && ui.cfbQ.trim().length >= 2 && !ui.cfbBusy ? `<div class="muted" style="font-size:13px;margin-top:8px">No player by that name on this week's teams. Or open a team (Games → Teams → College Football) and follow from its roster.</div>` : ""}
    ${picks.length ? `<div class="overline" style="margin:14px 0 2px">Your players</div>${picks.map((p) => `<div class="set-r" style="min-height:44px;padding:6px 0"><div class="grow"><div class="t1">🏈 ${esc(p.name)}</div><div class="t2 muted" style="font-size:12.5px">${esc([p.pos, p.team].filter(Boolean).join(" · "))}</div></div>
      <button class="btn btn--sm" data-act="ncaaf-remove" data-id="${attr(p.id)}">Remove</button></div>`).join("")}`
      : `<div class="t2 muted" style="font-size:12.5px;margin-top:8px">Their touchdowns, big plays and turnovers are caught live or replayed, and their game gets a boost while they have the ball (more in the red zone).</div>`}
  </div>`;
}
ACTIONS["ncaaf-scope"] = (el) => { setPending("ncaaf.scope", el.dataset.v); rerender(); };
INPUTS["cfb-q"] = (el) => {
  ui.cfbQ = el.value;
  clearTimeout(INPUTS["cfb-q"].t);
  INPUTS["cfb-q"].t = setTimeout(async () => {
    const q = (ui.cfbQ || "").trim();
    if (q.length < 2) { ui.cfbResults = []; rerender(); return; }
    ui.cfbBusy = true;
    try {
      const r = await api(`/api/ncaaf/players?q=${encodeURIComponent(q)}`);
      if (q !== (ui.cfbQ || "").trim()) return;
      ui.cfbResults = arr(r && r.players);
    } catch (e) { ui.cfbResults = []; }
    finally { ui.cfbBusy = false; rerender(); }
  }, 300);
};
async function saveCfb(list, msg) {
  try {
    const r = await api("/api/settings", { body: { changes: { ncaaf: { players: list } } } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast(msg, "ok"); vibrate(15);
    app.settings = null; await loadSettings(true);
  } catch (e) { toast(e.message, "error"); }
}
ACTIONS["ncaaf-add"] = (el) => {
  const d = el.dataset;
  const keep = cfbPicks().filter((p) => p.id !== d.id).map((p) => p.raw);
  saveCfb([...keep, [d.id, d.name, d.team, d.pos || ""].join("|")], `Following ${d.name}`);
};
ACTIONS["ncaaf-remove"] = (el) => {
  const p = cfbPicks().find((x) => x.id === el.dataset.id);
  saveCfb(cfbPicks().filter((x) => x.id !== el.dataset.id).map((x) => x.raw), `Stopped following ${p ? p.name : "player"}`);
};

/* ---------- March Madness + golf: teams and golfers you pick (not fantasy) ---------- */
const SCOPES = [["tournament", "Tournament only"], ["ranked", "+ Top 25"], ["all", "Every game"]];
function golfPicks() {
  return arr(cfg("golf.players")).map((x) => { const [id, ...n] = String(x).split("|"); return { id, name: n.join("|") || id, raw: x }; });
}
function madnessGolfCard() {
  const scope = cfg("ncaam.scope") || "ranked";
  const picks = golfPicks();
  const ids = picks.map((p) => p.id);
  const results = arr(ui.golfResults);
  return `${sec("March Madness & golf", { key: "s-mm" })}<div class="card card-pad" data-key="madness" id="madness">
    <div class="overline" style="margin-bottom:6px">College basketball games to watch</div>
    ${seg(SCOPES.map(([v, l]) => ({ v, html: esc(l) })), scope, { act: "ncaam-scope", label: "College games" })}
    <div class="t2 muted" style="font-size:12.5px;margin-top:6px">Men's: NCAA tournament games and your bracket picks always count. Women's: NCAA tournament games only. Upsets in the making (an underdog ahead or close late) jump the line.</div>
    <div class="row" style="gap:8px;margin-top:10px;flex-wrap:wrap"><button class="btn btn--sm" data-act="edit-teams" data-lg="ncaam">${icon("star")}Men's bracket picks</button>
    <button class="btn btn--sm" data-act="edit-teams" data-lg="ncaaw">${icon("star")}Women's bracket picks</button></div>
    <div class="overline" style="margin:18px 0 6px">Golfers to follow</div>
    <input class="input" placeholder="Search this week's field, e.g. Scheffler" value="${attr(ui.golfQ || "")}" data-input="golf-q" autocomplete="off" autocapitalize="off" aria-label="Search golfers">
    ${results.length ? `<div style="margin-top:6px">${results.map((p) => `<div class="set-r" style="min-height:44px;padding:6px 0"><div class="grow"><div class="t1">${esc(p.name)}</div><div class="t2 muted" style="font-size:12.5px">${esc([p.pos, p.to_par, p.event].filter(Boolean).join(" · "))}</div></div>
      ${ids.includes(p.id) ? `<span class="muted" style="font-size:13px">Following</span>` : `<button class="btn btn--sm" data-act="golf-add" data-id="${attr(p.id)}" data-name="${attr(p.name)}">Follow</button>`}</div>`).join("")}</div>`
      : ui.golfQ && ui.golfQ.trim().length >= 2 && !ui.golfBusy ? `<div class="muted" style="font-size:13px;margin-top:8px">No golfer by that name in this week's tournaments.</div>` : ""}
    ${picks.length ? `<div class="overline" style="margin:14px 0 2px">Your golfers</div>${picks.map((p) => `<div class="set-r" style="min-height:44px;padding:6px 0"><div class="grow"><div class="t1">⛳ ${esc(p.name)}</div></div>
      <button class="btn btn--sm" data-act="golf-remove" data-id="${attr(p.id)}">Remove</button></div>`).join("")}`
      : `<div class="t2 muted" style="font-size:12.5px;margin-top:8px">Their tournament gets a boost while they're on the course (a big one when they're in contention on the weekend), and you get a banner on the TV for every birdie.</div>`}
  </div>`;
}
ACTIONS["ncaam-scope"] = (el) => { setPending("ncaam.scope", el.dataset.v); rerender(); };
INPUTS["golf-q"] = (el) => {
  ui.golfQ = el.value;
  clearTimeout(INPUTS["golf-q"].t);
  INPUTS["golf-q"].t = setTimeout(async () => {
    const q = (ui.golfQ || "").trim();
    if (q.length < 2) { ui.golfResults = []; rerender(); return; }
    ui.golfBusy = true;
    try {
      const r = await api(`/api/golf/players?q=${encodeURIComponent(q)}`);
      if (q !== (ui.golfQ || "").trim()) return;
      ui.golfResults = arr(r && r.players);
    } catch (e) { ui.golfResults = []; }
    finally { ui.golfBusy = false; rerender(); }
  }, 250);
};
async function saveGolfers(list, msg) {
  try {
    const r = await api("/api/settings", { body: { changes: { golf: { players: list } } } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast(msg, "ok"); vibrate(15);
    app.settings = null; await loadSettings(true);
  } catch (e) { toast(e.message, "error"); }
}
ACTIONS["golf-add"] = (el) => {
  const keep = golfPicks().filter((p) => p.id !== el.dataset.id).map((p) => p.raw);
  saveGolfers([...keep, `${el.dataset.id}|${el.dataset.name}`], `Following ${el.dataset.name}`);
};
ACTIONS["golf-remove"] = (el) => {
  const p = golfPicks().find((x) => x.id === el.dataset.id);
  saveGolfers(golfPicks().filter((x) => x.id !== el.dataset.id).map((x) => x.raw), `Stopped following ${p ? p.name : "golfer"}`);
};

/* ---------- Fantasy Premier League: your squad by team id, plus any players you pick ---------- */
function fplSettings(F) {
  const picks = arr(cfg("fantasy.fpl.players")).map(String);
  const results = arr(ui.fplResults);
  const known = new Map(arr(F && F.players).map((p) => [String(p.id), p]));
  const status = F && F.error ? `<span class="hdot hdot--y"></span><span style="font-size:13.5px">${esc(F.error)}</span>`
    : F && F.team ? `<span class="hdot hdot--g"></span><span style="font-size:13.5px">Connected: <b>${esc(F.team)}</b>${F.gameweek ? ` · GW${esc(F.gameweek)}` : ""}</span>`
      : `<span class="hdot"></span><span class="muted" style="font-size:13.5px">Not set up. Your FPL squad's goals, assists and cards get the TV's attention; your captain counts double.</span>`;
  const sw = (path, label, def) => `<div class="set-r"><div class="grow"><div class="t1">${esc(label)}</div></div>
    <label class="switch"><input type="checkbox" data-change="fpl-toggle" data-path="${attr(path)}" ${(cfg(path) ?? def) ? "checked" : ""} aria-label="${attr(label)}"><span></span></label></div>`;
  return `${sec("Fantasy Premier League", { key: "s-fpl" })}<div class="card card-pad" data-key="fpl-set" id="fpl">
    <div class="row" style="gap:10px;margin-bottom:12px">${status}</div>
    <label class="overline" for="fpl-team" style="display:block;margin-bottom:6px">FPL team ID <span style="text-transform:none;letter-spacing:0;font:500 12px var(--font-ui)">(the number in your Points page's web address)</span></label>
    <input id="fpl-team" class="input" inputmode="numeric" placeholder="e.g. 1234567" value="${attr(cfg("fantasy.fpl.team_id") || "")}" autocomplete="off">
    <button class="btn btn--primary btn--block" style="margin-top:12px" data-act="fpl-save">Save FPL team</button>
    ${sw("fantasy.fpl.bench", "Follow my bench too", false)}${sw("fantasy.fpl.cards", "Banners for yellow and red cards", true)}
    <div class="overline" style="margin:16px 0 6px">Other players to follow</div>
    <input class="input" placeholder="Search the Premier League, e.g. Saka" value="${attr(ui.fplQ || "")}" data-input="fpl-q" autocomplete="off" autocapitalize="off" aria-label="Search Premier League players">
    ${results.length ? `<div style="margin-top:6px">${results.map((p) => `<div class="set-r" style="min-height:44px;padding:6px 0"><div class="grow"><div class="t1">${esc(p.name)}</div><div class="t2 muted" style="font-size:12.5px">${esc(p.pos)} · ${esc(p.team)}</div></div>
      ${picks.includes(String(p.id)) ? `<span class="muted" style="font-size:13px">Following</span>` : `<button class="btn btn--sm" data-act="fpl-add" data-id="${attr(p.id)}" data-name="${attr(p.name)}">Follow</button>`}</div>`).join("")}</div>`
      : ui.fplQ && ui.fplQ.trim().length >= 2 && !ui.fplBusy ? `<div class="muted" style="font-size:13px;margin-top:8px">No Premier League player by that name.</div>` : ""}
    ${picks.length ? picks.map((id) => { const p = known.get(id) || {}; return `<div class="set-r" style="min-height:44px;padding:6px 0"><div class="grow"><div class="t1">⚽ ${esc(p.name || (ui.fplNames || {})[id] || `Player ${id}`)}</div></div>
      <button class="btn btn--sm" data-act="fpl-remove" data-id="${attr(id)}">Remove</button></div>`; }).join("") : ""}
  </div>`;
}
async function saveFpl(changes, msg) {
  try {
    const r = await api("/api/settings", { body: { changes: { fantasy: { fpl: changes } } } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast(msg, "ok"); vibrate(15);
    app.settings = null; await loadSettings(true);
  } catch (e) { toast(e.message, "error"); }
}
ACTIONS["fpl-save"] = () => {
  const v = parseInt(((document.getElementById("fpl-team") || {}).value || "0").replace(/\D/g, "") || "0", 10);
  saveFpl({ team_id: Number.isFinite(v) ? v : 0 }, v ? "Saved — loading your squad" : "FPL team removed");
};
CHANGES["fpl-toggle"] = (el) => {
  const key = el.dataset.path.split(".").pop();
  saveFpl({ [key]: el.checked }, "Saved");
};
INPUTS["fpl-q"] = (el) => {
  ui.fplQ = el.value;
  clearTimeout(INPUTS["fpl-q"].t);
  INPUTS["fpl-q"].t = setTimeout(async () => {
    const q = (ui.fplQ || "").trim();
    if (q.length < 2) { ui.fplResults = []; rerender(); return; }
    ui.fplBusy = true;
    try {
      const r = await api(`/api/fpl/players?q=${encodeURIComponent(q)}`);
      if (q !== (ui.fplQ || "").trim()) return;
      ui.fplResults = arr(r && r.players);
      if (r && r.ok === false) toast(r.message, "warn");
    } catch (e) { ui.fplResults = []; }
    finally { ui.fplBusy = false; rerender(); }
  }, 250);
};
ACTIONS["fpl-add"] = (el) => {
  ui.fplNames = { ...(ui.fplNames || {}), [el.dataset.id]: el.dataset.name };
  const keep = arr(cfg("fantasy.fpl.players")).map(String).filter((x) => x !== el.dataset.id);
  saveFpl({ players: [...keep, el.dataset.id] }, `Following ${el.dataset.name}`);
};
ACTIONS["fpl-remove"] = (el) => {
  saveFpl({ players: arr(cfg("fantasy.fpl.players")).map(String).filter((x) => x !== el.dataset.id) }, "Removed");
};
ACTIONS["go-fpl"] = () => { hooks.go("settings"); setTimeout(() => { const f = document.getElementById("fpl"); if (f) f.scrollIntoView({ behavior: "smooth", block: "center" }); }, 350); };

/* ---------- who to follow: which fantasy teams, which of your starters, any players you pick ---------- */
const sameSet = (a, b) => a.length === b.length && a.every((x) => b.includes(x));
function followCard(F) {
  const teams = arr(F.teams), roster = arr(F.roster), picks = arr(F.picks);
  const selTeams = cfg("fantasy.follow.teams") || [];
  const only = cfg("fantasy.follow.only") || [];
  const teamRows = teams.length > 1 ? `<div class="overline" style="margin:4px 0 2px">Fantasy teams</div>${teams.map((t) => {
    const on = !selTeams.length || selTeams.includes(t.key);
    return `<div class="set-r"><div class="grow"><div class="t1">${esc(t.me || "My team")}</div><div class="t2 muted" style="font-size:12.5px">${esc(t.league)} · ${esc(t.provider === "sleeper" ? "Sleeper" : "ESPN")}${t.sport && t.sport !== "nfl" ? ` · ${esc(t.sport.toUpperCase())}` : ""}</div></div>
      <label class="switch"><input type="checkbox" data-change="follow-team" data-key="${attr(t.key)}" ${on ? "checked" : ""} aria-label="Follow ${attr(t.me || t.league)}"><span></span></label></div>`;
  }).join("")}` : "";
  const players = roster.length ? `<div class="overline" style="margin:14px 0 2px">Your starters <span style="text-transform:none;letter-spacing:0;font:500 12px var(--font-ui)">(${only.length ? `following ${roster.filter((p) => only.includes(p.key)).length} of ${roster.length}` : "following all"})</span></div>
    ${roster.map((p) => `<div class="set-r" style="min-height:48px;padding:8px 0"><div class="grow"><div class="t1">${esc(p.name)}</div><div class="t2 muted" style="font-size:12.5px">${esc(p.pos)} · ${esc(p.team)}${teams.length > 1 ? ` · ${esc(p.league)}` : ""}</div></div>
      <label class="switch"><input type="checkbox" data-change="follow-only" data-key="${attr(p.key)}" ${!only.length || only.includes(p.key) ? "checked" : ""} aria-label="Follow ${attr(p.name)}"><span></span></label></div>`).join("")}
    ${only.length ? `<button class="btn btn--sm" style="margin-top:6px" data-act="follow-all">Follow all my starters</button>` : ""}` : "";
  const results = arr(ui.followResults);
  const pickIds = picks.map((p) => p.id);
  const extra = `<div class="overline" style="margin:16px 0 6px">Also follow any player</div>
    <input class="input" placeholder="Search players, e.g. Chase" value="${attr(ui.followQ || "")}" data-input="follow-q" autocomplete="off" autocapitalize="off" aria-label="Search players">
    ${results.length ? `<div style="margin-top:6px">${results.map((p) => `<div class="set-r" style="min-height:44px;padding:6px 0"><div class="grow"><div class="t1">${esc(p.name)}</div><div class="t2 muted" style="font-size:12.5px">${esc(p.pos)} · ${esc(p.team)}</div></div>
      ${pickIds.includes(p.id) ? `<span class="muted" style="font-size:13px">Following</span>` : `<button class="btn btn--sm" data-act="follow-add" data-id="${attr(p.id)}">Follow</button>`}</div>`).join("")}</div>` : ui.followQ && ui.followQ.length >= 2 && !ui.followBusy ? `<div class="muted" style="font-size:13px;margin-top:8px">${esc(ui.followMsg || "No players found")}</div>` : ""}
    ${picks.length ? `<div class="overline" style="margin:14px 0 2px">Your picks</div>${picks.map((p) => `<div class="set-r" style="min-height:44px;padding:6px 0"><div class="grow"><div class="t1">${esc(p.name)}</div><div class="t2 muted" style="font-size:12.5px">${esc(p.pos)}${p.team ? ` · ${esc(p.team)}` : ""}</div></div>
      <button class="btn btn--sm" data-act="follow-remove" data-id="${attr(p.id)}">Remove</button></div>`).join("")}` : ""}`;
  const errs = arr(F.errors).map((e) => `<div class="t2" style="font-size:12.5px;color:var(--break-ink);margin-bottom:6px">${esc(e)}</div>`).join("");
  return `${sec("Who to follow", { key: "s-follow" })}<div class="card card-pad" data-key="follow" id="follow">
    <div class="muted" style="font-size:13px;margin-bottom:8px">When a player you follow scores, breaks a big play or turns it over, the TV goes there live if it's safe, or saves it as a replay. Players you choose here also pull the TV toward their game while they have the ball.</div>
    ${errs}${teamRows}${players}${extra}</div>`;
}
CHANGES["follow-team"] = (el) => {
  const all = arr(get(app.S, "follow.teams")).map((t) => t.key);
  const cur = cfg("fantasy.follow.teams") || [];
  let sel = cur.length ? [...cur] : [...all];
  sel = el.checked ? [...new Set([...sel, el.dataset.key])] : sel.filter((k) => k !== el.dataset.key);
  if (!sel.length) { el.checked = true; toast("Keep at least one team, or use Your picks only", "warn"); return; }
  setPending("fantasy.follow.teams", sameSet(sel, all) ? [] : sel);
  rerender();
};
CHANGES["follow-only"] = (el) => {
  const all = arr(get(app.S, "follow.roster")).map((p) => p.key);
  const cur = cfg("fantasy.follow.only") || [];
  let sel = cur.length ? [...cur] : [...all];
  sel = el.checked ? [...new Set([...sel, el.dataset.key])] : sel.filter((k) => k !== el.dataset.key);
  if (!sel.length) { el.checked = true; toast("Follow at least one starter (turn fantasy off by clearing your league)", "warn"); return; }
  setPending("fantasy.follow.only", sameSet(sel, all) ? [] : sel);
  rerender();
};
ACTIONS["follow-all"] = () => { setPending("fantasy.follow.only", []); rerender(); };
INPUTS["follow-q"] = (el) => {
  ui.followQ = el.value;
  clearTimeout(INPUTS["follow-q"].t);
  INPUTS["follow-q"].t = setTimeout(async () => {
    const q = ui.followQ.trim();
    if (q.length < 2) { ui.followResults = []; rerender(); return; }
    ui.followBusy = true;
    try {
      const r = await api(`/api/fantasy/players?q=${encodeURIComponent(q)}`);
      if (q !== (ui.followQ || "").trim()) return;   // typed more meanwhile
      ui.followResults = arr(r && r.players);
      ui.followMsg = r && r.ok === false ? r.message : "";
    } catch (e) { ui.followResults = []; ui.followMsg = e.message; }
    finally { ui.followBusy = false; rerender(); }
  }, 300);
};
async function savePicks(ids, msg) {
  try {
    const r = await api("/api/settings", { body: { changes: { fantasy: { follow: { players: ids } } } } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast(msg, "ok"); vibrate(15);
    app.settings = null; await loadSettings(true);
  } catch (e) { toast(e.message, "error"); }
}
ACTIONS["follow-add"] = (el) => {
  const ids = (get(app.settings, "config.fantasy.follow.players") || []).filter((x) => x !== el.dataset.id);
  const p = arr(ui.followResults).find((x) => x.id === el.dataset.id);
  savePicks([...ids, el.dataset.id], `Following ${p ? p.name : "player"}`);
};
ACTIONS["follow-remove"] = (el) => {
  const ids = (get(app.settings, "config.fantasy.follow.players") || []).filter((x) => x !== el.dataset.id);
  savePicks(ids, "Removed");
};

/* ---------- sharing the TV with Auto (remote.*) ---------- */
function sharingCard() {
  const on = (k, d = true) => (cfg(`remote.${k}`) ?? d) !== false;
  const resume = num(cfg("remote.resume_after_min"), 0), heads = num(cfg("remote.heads_up_s"), 5);
  const sw = (k, title, body) => `<div class="set-r"><div class="grow"><div class="t1">${title}</div><div class="t2">${body}</div></div>
    <label class="switch"><input type="checkbox" data-change="remote-toggle" data-k="${k}" ${on(k) ? "checked" : ""} aria-label="${attr(title)}"><span></span></label></div>`;
  return `${sec("Sharing the TV", { key: "s-share" })}<div class="card set" data-key="share" id="sharing">
    ${sw("back_off", "Back off when I use the TV", "Opening another app, going to the home screen, changing the channel or browsing with the remote pauses Auto.")}
    ${on("back_off") ? `<div class="set-r set-r--col"><div class="t1">Turn Auto back on</div>
      ${seg([[0, "When I tap Resume"], [5, "After 5 min"], [15, "After 15 min"]].map(([v, l]) => ({ v: String(v), html: esc(l) })), String([0, 5, 15].includes(resume) ? resume : 0), { act: "remote-resume", label: "Turn Auto back on" })}<div class="t2">Timed options count once you're back on a game.</div></div>` : ""}
    ${sw("shortcuts", "Remote shortcuts", "Hold ▶❚❚ on the Fire TV remote to pause or resume Auto. Hold ⏩ to skip the game. Short presses work as usual.")}
    <div class="set-r set-r--col"><div class="t1">Heads-up before switching</div><div class="t2">A banner on the TV says where it's going. Press Back on the remote, or Stay on this phone, to stay.</div>
      ${seg([[0, "Off"], [3, "3 s"], [5, "5 s"], [8, "8 s"]].map(([v, l]) => ({ v: String(v), html: esc(l) })), String([0, 3, 5, 8].includes(heads) ? heads : 5), { act: "remote-heads", label: "Heads-up before switching" })}</div>
    ${firstNightRow()}
    ${multiviewRow()}
    ${tvGraphicsRows()}
    <div class="set-r"><div class="grow"><div class="t1">Phone alerts</div><div class="t2">${alertsSupported() ? "When a game you care about starts and Auto isn't switching to it: tap to add it." : "This browser can't show alerts here. You'll still see the card on Now."}</div></div>
      ${alertsSupported() ? (alertsOn() ? `<button class="btn btn--sm btn--ghost" data-act="alerts-off">Turn off</button>` : `<button class="btn btn--sm" data-act="alerts-on">${icon("bell")}Turn on</button>`) : ""}</div>
    <div class="t2 muted set-foot">Back off, shortcuts and the heads-up need the Pulse app on a Fire TV stick (not adb). On a Samsung TV, the heads-up and Stay are on this page..</div>
  </div>`;
}
/* First night on the stick (first_night.enabled, redzone/firstnight.py): careful switching plus a log to send. */
function firstNightRow() {
  const on = cfg("first_night.enabled") === true;
  return `<div class="set-r"><span class="ic">${icon("tv")}</span><div class="grow"><div class="t1">First night: play it safe</div>
      <div class="t2">Stays on each game longer, replays only must-see plays, no several-games-at-once, still cuts in for a score. Every switch is written to data\\first_night_log.txt: send that file to Claude after the night. Turns off by itself when the Fire TV test passes.</div></div>
    <label class="switch"><input type="checkbox" data-change="first-night-toggle" ${on ? "checked" : ""} aria-label="First night: play it safe"><span></span></label></div>`;
}
CHANGES["first-night-toggle"] = async (el) => {
  try {
    const r = await api("/api/settings", { body: { changes: { first_night: { enabled: el.checked } } } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast(el.checked ? "First night: on (careful switching)" : "First night: off (your own settings)", "ok"); vibrate(10);
    await loadSettings(true); rerender();
  } catch (e) { toast(e.message, "error"); }
};
/* Several games at once (multiview.*): YouTube TV's own Multiview on the Fire TV stick; see docs/MULTIVIEW.md. */
function multiviewRow() {
  const on = cfg("multiview.enabled") === true;
  const mvState = (app.S && app.S.multiview) || {};
  const note = cfg("first_night.enabled") === true ? `<div class="t2 muted">Off while "First night" is on.</div>`
    : mvState.note ? `<div class="t2 muted">Last try: ${esc(mvState.note)}</div>` : "";
  return `<div class="set-r"><span class="ic">${icon("tv")}</span><div class="grow"><div class="t1">Show several games at once</div>
      <div class="t2">When 2 to 4 games you follow are close at the same time, the TV shows them together in YouTube TV's Multiview, with the sound on the hottest one. A scoring chance goes full screen, then back. Needs YouTube TV on a Fire TV stick.</div>${note}</div>
    <label class="switch"><input type="checkbox" data-change="multiview-toggle" ${on ? "checked" : ""} aria-label="Show several games at once"><span></span></label></div>`;
}
CHANGES["multiview-toggle"] = async (el) => {
  try {
    const r = await api("/api/settings", { body: { changes: { multiview: { enabled: el.checked } } } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast(el.checked ? "Several games at once: on" : "Several games at once: off", "ok"); vibrate(10);
    await loadSettings(true); rerender();
  } catch (e) { toast(e.message, "error"); }
};
/* TV graphics drawn by the Pulse app on a Fire TV / Google TV stick (agent.*); a Samsung TV can't draw over the video. */
function tvGraphicsRows() {
  const g = (k, d) => { const v = cfg(`agent.${k}`); return v === undefined || v === null ? d : v !== false; };
  const sw = (k, d, title, body) => `<div class="set-r"><div class="grow"><div class="t1">${title}</div><div class="t2">${body}</div></div>
    <label class="switch"><input type="checkbox" data-change="agent-toggle" data-k="${k}" ${g(k, d) ? "checked" : ""} aria-label="${attr(title)}"><span></span></label></div>`;
  return sw("bumper", true, "Game card on each switch", "On a Fire TV stick: a broadcast-style card (\"RED ZONE · WSH 1st &amp; Goal at PHI 4\") covers the moment the next game loads.")
    + sw("scorebug", false, "Score strip on the TV", "On a Fire TV stick: a small score and what's up next in the corner, all the time.");
}
CHANGES["agent-toggle"] = async (el) => {
  const k = el.dataset.k;
  const names = { bumper: "Game card on each switch", scorebug: "Score strip on the TV" };
  try {
    const r = await api("/api/settings", { body: { changes: { agent: { [k]: el.checked } } } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast(`${names[k] || k}: ${el.checked ? "on" : "off"}`, "ok"); vibrate(10);
    await loadSettings(true); rerender();
  } catch (e) { toast(e.message, "error"); }
};
async function saveRemote(changes, msg) {
  try {
    const r = await api("/api/settings", { body: { changes: { remote: changes } } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast(msg, "ok"); vibrate(10);
    await loadSettings(true); rerender();
  } catch (e) { toast(e.message, "error"); }
}
CHANGES["remote-toggle"] = (el) => {
  const k = el.dataset.k;
  const names = { back_off: "Backing off when you use the TV", shortcuts: "Remote shortcuts" };
  saveRemote({ [k]: el.checked }, `${names[k] || k}: ${el.checked ? "on" : "off"}`);
};
ACTIONS["remote-resume"] = (el) => {
  const v = +el.dataset.v;
  saveRemote({ resume_after_min: v }, v ? `Auto turns back on after ${v} min on a game` : "Auto stays paused until you tap Resume");
};
ACTIONS["remote-heads"] = (el) => {
  const v = +el.dataset.v;
  saveRemote({ heads_up_s: v }, v ? `${v}-second heads-up before each switch` : "No heads-up: Auto switches straight away");
};

ACTIONS["popin-mode"] = async (el) => {
  const v = el.dataset.v;
  try {
    const r = await api("/api/settings", { body: { changes: { popin: { mode: v } } } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast(v === "off" ? "No pop-ups: missed plays replay on the TV" : v === "always" ? "Every big play you miss pops up here" : "Big plays pop up here while your game is in its finish", "ok");
    await loadSettings(true); rerender();
  } catch (e) { toast(e.message, "error"); }
};

/* ---------- pending changes ---------- */
function setPending(path, value) {
  const orig = get(app.settings && app.settings.config, path);
  if (JSON.stringify(orig) === JSON.stringify(value)) delete ui.pending[path];
  else ui.pending[path] = value;
}
function nested() {
  const out = {};
  for (const [path, v] of Object.entries(ui.pending)) {
    const parts = path.split(".");
    let node = out;
    parts.slice(0, -1).forEach((p) => { node = node[p] = node[p] || {}; });
    node[parts[parts.length - 1]] = v;
  }
  return out;
}
const rerender = () => hooks.renderScreen("settings");

/* ---------- handlers ---------- */
CHANGES["tv-control"] = async (el) => {
  const wantTv = el.checked;
  if (wantTv) {
    const ok = await confirmSheet({ title: "Let it control your TV?", body: "It will change channels on your TV by itself — never mid-play. You can switch back to dry run any time.", ok: "Control my TV", ic: "power" });
    if (!ok) { el.checked = false; return; }
  }
  const r = await act("dry_run", { value: !wantTv });
  if (!r || r.ok === false) el.checked = !wantTv;
};
CHANGES["mic"] = async (el) => { const r = await act("mic", { value: el.checked }); if (!r || r.ok === false) el.checked = !el.checked; };
CHANGES["league-toggle"] = (el) => { setPending(`mode.leagues.${el.dataset.lg}`, el.checked); rerender(); };
CHANGES["adv"] = (el) => {
  const v = parseFloat(el.value);
  const path = el.dataset.path;
  if (!Number.isFinite(v)) { toast("That needs to be a number", "warn"); el.value = cfg(path); return; }
  const lo = el.dataset.min !== undefined ? +el.dataset.min : -Infinity, hi = el.dataset.max !== undefined ? +el.dataset.max : Infinity;
  if (v < lo || v > hi) { toast(`Keep it between ${lo} and ${hi}`, "warn"); el.value = cfg(path); return; }
  setPending(path, v); rerender();
};
INPUTS["slider"] = (el) => {
  const v = Number(el.value);
  const lbl = document.querySelector(`[data-val-for="${CSS.escape(el.dataset.path)}"]`);
  if (lbl) lbl.textContent = v;
  el.style.setProperty("--p", (((v - +el.min) / Math.max(1, +el.max - +el.min)) * 100).toFixed(1));
  setPending(el.dataset.path, v);
  clearTimeout(INPUTS.slider.t);
  INPUTS.slider.t = setTimeout(rerender, 250);
};
INPUTS["fan"] = () => { /* read on save */ };
ACTIONS["adv-toggle"] = (el) => { setTimeout(() => { ui.advOpen = !!el.closest("details").open; }, 0); };
ACTIONS["settings-save"] = async (el) => {
  if (!Object.keys(ui.pending).length) return;
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/settings", { body: { changes: nested() } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast((r && r.message) || "Saved", "ok"); vibrate(15);
    app.settings = null; ui.pending = {};
    await loadSettings(true);
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};
ACTIONS["settings-discard"] = () => { ui.pending = {}; rerender(); toast("Changes discarded"); };
ACTIONS["settings-undo"] = async () => {
  const ok = await confirmSheet({ title: "Undo your last save?", body: "Settings go back to how they were before it.", ok: "Undo", ic: "undo" });
  if (!ok) return;
  try { const r = await api("/api/settings/rollback", { body: {} }); toast((r && r.message) || "Undone", r && r.ok === false ? "warn" : "ok"); app.settings = null; loadSettings(true); }
  catch (e) { toast(e.message, "error"); }
};
ACTIONS["settings-reload"] = () => { app.settings = null; loadSettings(true); };
ACTIONS["edit-teams"] = (el) => { showTeams(el.dataset.lg); hooks.go("games"); };
ACTIONS["fan-more"] = (el) => { setTimeout(() => { ui.fanMore = !!el.closest("details").open; }, 0); };
ACTIONS["nba-plays"] = (el) => { setPending("fantasy.follow.nba_plays", el.dataset.v); rerender(); };
ACTIONS["go-fantasy"] = () => { hooks.go("settings"); setTimeout(() => { const f = document.getElementById("fantasy"); if (f) f.scrollIntoView({ behavior: "smooth", block: "center" }); }, 350); };
ACTIONS["go-tv"] = () => { hooks.go("settings"); setTimeout(() => { const f = document.getElementById("tv-control"); if (f) f.scrollIntoView({ behavior: "smooth", block: "start" }); }, 350); };
ACTIONS["fan-save"] = async (el) => {
  const has = (id) => !!document.getElementById(id);
  const val = (id) => ((document.getElementById(id) || {}).value || "").trim();
  const fantasy = {};
  if (has("fan-sleeper")) fantasy.sleeper = { username: val("fan-sleeper"), league_id: val("fan-sleeper-league") };
  if (has("fan-league")) {
    const team = parseInt(val("fan-team") || "0", 10);
    fantasy.league_id = val("fan-league");
    fantasy.team_id = Number.isFinite(team) ? team : 0;
  }
  if (has("fan-nba-league")) fantasy.nba = { league_id: val("fan-nba-league") };
  if (has("fan-nba-sleeper")) fantasy.nba = { ...(fantasy.nba || {}), sleeper: document.getElementById("fan-nba-sleeper").checked };
  if (has("fan-nhl-league")) fantasy.nhl = { league_id: val("fan-nhl-league") };
  if (fantasy.sleeper && !fantasy.sleeper.username && ui.fanWhere === "sleeper") { toast("Type your Sleeper username first", "warn"); return; }
  if ("league_id" in fantasy && !fantasy.league_id && ui.fanWhere === "espn") { toast("Type your ESPN league ID first", "warn"); return; }
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/settings", { body: { changes: { fantasy } } });
    const ok = !r || r.ok !== false;
    toast(ok ? "Saved. Your team shows up here within a minute." : (r.message || "Not saved"), ok ? "ok" : "warn");
    if (ok) { app.settings = null; await loadSettings(true); const sh = sheetById("fantasy"); if (sh) sh.update(); }
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};
ACTIONS["fan-espn-login"] = async (el) => {
  const s2 = ((document.getElementById("fan-s2") || {}).value || "").trim();
  const swid = ((document.getElementById("fan-swid") || {}).value || "").trim();
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/fantasy/espn-login", { body: el.dataset.clear ? { clear: true } : { s2, swid } });
    toast((r && r.message) || "Saved", r && r.ok === false ? "warn" : "ok");
    if (r && r.ok !== false) { await loadSettings(true); const sh = sheetById("fantasy"); if (sh) sh.update(); }
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};
ACTIONS["fan-where"] = (el) => { ui.fanWhere = el.dataset.w; const sh = sheetById("fantasy"); if (sh) sh.update(); };
ACTIONS["fan-private"] = () => { ui.fanPrivate = !ui.fanPrivate; const sh = sheetById("fantasy"); if (sh) sh.update(); };
ACTIONS["open-fantasy"] = () => {
  if (!app.settings) loadSettings();
  if (!ui.fanWhere) ui.fanWhere = cfg("fantasy.league_id") && !cfg("fantasy.sleeper.username") ? "espn" : "sleeper";
  openSheet({ id: "fantasy", live: true, label: "Your fantasy team", render: fantasySheet });
};

/* ---------- Connect your fantasy team: pick Sleeper or ESPN, then just the fields that one needs ---------- */
function fantasySheet() {
  const S = app.S || {};
  if (!app.settings) return `<h3>Your fantasy team</h3>${skel("line", 4, 'style="margin:12px 0"')}`;
  const f = S.fantasy;
  const boards = arr(get(S, "fantasy.boards"));
  const sl = String(cfg("fantasy.sleeper.username") || ""), es = String(cfg("fantasy.league_id") || "");
  const where = ui.fanWhere || "sleeper";
  const tab = (w, label, on) => `<button class="fan-pick ${where === w ? "on" : ""}" data-act="fan-where" data-w="${w}" aria-pressed="${where === w}"><b>${label}</b><small>${on ? `${icon("check", "ico--xs")} Connected` : "Not connected"}</small></button>`;
  const status = f && !f.error && (f.me || boards.length)
    ? `<div class="fan-ok">${icon("check")}<span>Following ${boards.length > 1 ? `${boards.length} teams` : `<b>${esc(f.me)}</b>${f.opponent ? ` vs ${esc(f.opponent)}` : ""}`}. Their plays get the TV.</span></div>`
    : f && f.error ? `<div class="fan-warn">${icon("alert")}<span>${esc(f.error)}</span></div>` : "";
  const sleeper = `<label class="overline" for="fan-sleeper">Sleeper username</label>
    <input id="fan-sleeper" class="input" placeholder="e.g. touchdowntom" value="${attr(sl)}" autocomplete="off" autocapitalize="off" spellcheck="false">
    <p class="fan-help">In the Sleeper app, tap your picture in the top left. Your username is under your name. Pulse finds every league you're in.</p>
    <details class="adv" data-keep-open><summary>Only one league? ${icon("chevron-down")}</summary>
      <label class="overline" for="fan-sleeper-league" style="margin-top:10px">Sleeper league ID</label>
      <input id="fan-sleeper-league" class="input" inputmode="numeric" placeholder="Empty: all your leagues" value="${attr(cfg("fantasy.sleeper.league_id") ?? "")}" autocomplete="off">
      <p class="fan-help">In the league, tap ⚙ League settings, then scroll down: the long number at the bottom.</p></details>`;
  const espn = `<label class="overline" for="fan-league">ESPN league ID</label>
    <input id="fan-league" class="input" inputmode="numeric" placeholder="e.g. 1234567" value="${attr(es)}" autocomplete="off">
    <p class="fan-help">Open your league on <b>fantasy.espn.com</b> in a browser. The address has <b>leagueId=1234567</b>: type that number.</p>
    <label class="overline" for="fan-team">Your team number <span class="dim">(optional)</span></label>
    <input id="fan-team" class="input" inputmode="numeric" placeholder="0 = find it for me" value="${attr(cfg("fantasy.team_id") || "")}" autocomplete="off">
    <p class="fan-help">On your team's page the address also has <b>teamId=3</b>. Leave it empty if you added your ESPN sign-in below.</p>
    <button class="fan-priv" data-act="fan-private" aria-expanded="${!!ui.fanPrivate}">${icon("lock", "ico--sm")}<span class="grow">Private league? ${app.settings.espn_login ? "<b>Sign-in saved</b>" : "Add your ESPN sign-in"}</span>${icon("chevron-down", ui.fanPrivate ? "rot" : "")}</button>
    ${ui.fanPrivate ? `<div class="fan-privbox">
      <p class="fan-help">Most leagues are private. ESPN only shows them to you, so Pulse needs two codes from your browser. They're saved on your PC only.</p>
      <ol class="fan-steps"><li>On your PC, open <b>fantasy.espn.com</b> in Chrome and sign in.</li>
        <li>Press <b>F12</b>, choose <b>Application</b>, then <b>Cookies</b> → <b>https://fantasy.espn.com</b>.</li>
        <li>Copy the value of <b>espn_s2</b> and of <b>SWID</b> into the boxes below.</li></ol>
      <label class="overline" for="fan-s2">espn_s2</label><input id="fan-s2" class="input" placeholder="AEB…long code" autocomplete="off" autocapitalize="off" spellcheck="false">
      <label class="overline" for="fan-swid" style="margin-top:10px">SWID</label><input id="fan-swid" class="input" placeholder="{1A2B3C4D-…}" autocomplete="off" autocapitalize="off" spellcheck="false">
      <div class="row" style="gap:8px;margin-top:12px"><button class="btn btn--primary" data-act="fan-espn-login">Save sign-in</button>${app.settings.espn_login ? `<button class="btn btn--ghost" data-act="fan-espn-login" data-clear="1">Remove</button>` : ""}</div></div>` : ""}
    <details class="adv" data-keep-open><summary>Basketball and hockey ${icon("chevron-down")}</summary>
      <label class="overline" for="fan-nba-league" style="margin-top:10px">ESPN fantasy basketball league ID</label>
      <input id="fan-nba-league" class="input" inputmode="numeric" placeholder="optional" value="${attr(cfg("fantasy.nba.league_id") ?? "")}" autocomplete="off">
      <label class="overline" for="fan-nhl-league" style="margin-top:10px">ESPN fantasy hockey league ID</label>
      <input id="fan-nhl-league" class="input" inputmode="numeric" placeholder="optional" value="${attr(cfg("fantasy.nhl.league_id") ?? "")}" autocomplete="off"></details>`;
  return `<h3>Your fantasy team</h3>
    <p class="lead">Pulse follows your starters from game to game and puts their big plays on the TV.</p>
    ${status}
    <div class="sheet-sec"><h4>Where do you play?</h4><small>You can connect both</small></div>
    <div class="fan-picks">${tab("sleeper", "Sleeper", !!sl || boards.some((x) => String(x.key || "").startsWith("sleeper")))}${tab("espn", "ESPN", !!es || boards.some((x) => String(x.key || "").startsWith("espn")))}</div>
    <div class="fan-form">${where === "sleeper" ? sleeper : espn}
      <button class="btn btn--primary btn--block btn--lg" style="margin-top:16px" data-act="fan-save">Save ${where === "sleeper" ? "Sleeper" : "ESPN"}</button></div>
    ${boards.length || f ? `<button class="btn btn--ghost btn--block" style="margin-top:10px" data-go="follow">Choose which teams and players to follow</button>` : ""}`;
}

ACTIONS["st-save"] = async (el) => {
  const ta = document.getElementById("st-links");
  const text = ta ? ta.value.trim() : "";
  if (!text) { toast("Paste the Sunday Ticket links first", "warn"); return; }
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/channels/sunday-ticket", { body: { links: text } });
    toast((r && r.message) || "Saved", r && r.ok === false ? "warn" : "ok");
    if (r && r.ok !== false && ta) ta.value = "";
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};
ACTIONS["st-scan"] = (el) => act("scan_st", {}, el);

/* ---------- announcer: short ORIGINAL callouts in a generic system voice ---------- */
const SPEAK = [
  [/\s*·\s*/g, ", "], [/&/g, " and "], [/\bQ([1-4])\b/g, (m, q) => ["", "the first", "the second", "the third", "the fourth"][q] + " quarter"],
  [/\bOT\b/g, "overtime"], [/\b(\d+):(\d\d)\b/g, (m, a, b) => (a === "0" ? `${Number(b)} seconds` : `${a} ${b}`)],
  [/\bopp\b/gi, "the opponent's"], [/\bML\b/g, "moneyline"], [/\bvs\b/g, "versus"], [/—/g, ". "], [/\s@\s/g, " at "],
];
export const speakable = (t) => SPEAK.reduce((s, [re, rep]) => s.replace(re, rep), String(t || ""));
export function say(text) {
  if (!("speechSynthesis" in window)) return;
  try {
    const u = new SpeechSynthesisUtterance(text);
    u.rate = 1.04; u.pitch = 1; u.volume = 1; u.lang = "en-US";
    speechSynthesis.cancel();
    speechSynthesis.speak(u);
  } catch { /* no voice */ }
}
export function announce(n) {
  if (!ui.announcer || !n) return;
  const g = gameById(n.game_id) || n;
  const lead = n.kind === "replay" ? "Catch-up replay." : `Now on: ${matchupWords(g) || n.matchup || "a new game"}.`;
  say(`${lead} ${speakable(String(n.reason || "").replace(/^garbage time\s*[—–-]\s*/i, ""))}`);
}
ACTIONS["announcer-on"] = () => { ui.announcer = true; store.set("announcer", true); say("Announcer on. I'll call out every switch."); rerender(); };
ACTIONS["announcer-off"] = () => { ui.announcer = false; store.set("announcer", false); try { speechSynthesis.cancel(); } catch { /* none */ } rerender(); };
ACTIONS["announcer-test"] = () => { const n = get(app.S, "now"); if (n) announce(n); else say("Announcer is on. Nothing is live yet."); };

ACTIONS["go-lab"] = () => hooks.go("lab");
