/* RedZone Everything — Now (home) screen: mode row, the game on your TV, controls, your fantasy points,
   your sports (Fantasy Football, NFL, NCAA, NBA, NHL, March Madness, Golf), your bets, on-deck, next up,
   catch-up queue, recent switches. Plus the Focus and More sheets. */

import {
  app, ACTIONS, hooks, attr, esc, num, get, arr, games, gameById, status, pairInks, fmtAgo, fmtTime, fmtStart, nowS,
  reduceMotion, SPRING, EASE_OUT, ink, teamBy, whereLabel,
} from "./rz-core.js?v=55";
import { patch } from "./rz-dom.js?v=55";
import { icon, logo, avatar, empty, skel, sec, seg, ART, hotBadge } from "./rz-ui.js?v=55";
import { heroCard } from "./rz-cards.js?v=55";
import { openSheet, closeSheet, sheetById, confirmSheet } from "./rz-sheet.js?v=55";
import { act } from "./rz-api.js?v=55";
import { suggestCards } from "./rz-alerts.js?v=55";
import { tvsOf } from "./rz-tvsetup.js?v=55";
import { autoMode } from "./rz-auto.js?v=55";

const STATE_LABEL = { idle: "Idle", watching: "Watching", locked: "Locked in", break: "On a break", paused: "Paused",
  frozen: "Holding still", safe: "Safe mode", replay: "Replay" };
const KIND = { better: ["trend", "Better game"], break_visit: ["megaphone", "Break visit"], home: ["back", "Back home"],
  return: ["back", "Moment over"], chase: ["zap", "Catch it live"], must_see: ["flame", "Must-see"], ended: ["check", "Game ended"],
  start: ["play", "Start"], user: ["target", "You picked"], replay: ["replay", "Replay"], live: ["play", "Live"] };

/* ---------- render ----------
   Top to bottom: which TV; the "Now on TV" card (exactly what the TV shows, and why); the heads-up with its
   Stay button when Auto is about to switch; the Auto switch; then up next and missed plays. The three buttons
   (Switch game · Stay here · Skip) float at the bottom. */
export function renderNow(root) {
  const S = app.S;
  if (!S) {
    patch(root, `<div class="mode-row">${skel("pill")}</div>${skel("hero")}<div class="dock">${skel("row", 4, 'style="height:66px;border-radius:18px"')}</div>`);
    return;
  }
  const n = S.now;
  const g = n ? gameById(n.game_id) : null;
  const before = root.querySelector(".hero");
  const ghost = before && n && before.dataset.gid !== n.game_id ? before.cloneNode(true) : null;
  const html = [
    watchTop(S),
    onTvHead(S),
    n ? `<div class="hero-wrap" data-key="hero-wrap">${heroCard(n, g, S)}</div>` : idle(S),
    autoRow(S),
    headsUp(S) || watchActs(S),
    suggestCards(S),
    upNext(S),
    missedRow(S),
    `<button class="w-more" data-act="open-more" data-key="w-more">${icon("more", "ico--fill ico--sm")}More controls</button>`,
  ].join("");
  patch(root, html);
  if (ghost) heroSwitch(root, ghost);
}

/* ---------- top row: the cast button (which TV) and, only when something needs you, a status pill ---------- */
function watchTop(S) {
  const tvs = tvsOf(S);
  const cur = tvs.find((t) => t.in_use) || tvs.find((t) => t.role === "main" || t.role === "on screen") || tvs[0];
  const m = S.mode || {};
  const ok = cur && cur.state === "connected";
  const cast = `<button class="cast-btn" data-act="open-cast" aria-label="Which TV: ${attr(cur ? cur.name : "none yet")}">${icon("cast")}<span class="ell">${esc(cur ? cur.name : "Connect a TV")}</span>${cur ? `<i class="hdot ${ok ? "hdot--g" : cur.state === "unauthorized" ? "hdot--y" : "hdot--r"}"></i>` : ""}</button>`;
  let pill = "";
  if (!cur) pill = ["tv", "Connect a TV", "tvs-open", "warn"];
  else if (!ok) pill = ["alert", cur.state === "unauthorized" ? "Press Allow on the TV" : "TV isn't answering", "tvs-open", "warn"];
  else if (m.dry_run !== false) pill = ["power", "Practice mode", "go-tv", "dry"];
  const p = pill ? `<button class="w-pill w-pill--${pill[3]}" data-act="${pill[2]}">${icon(pill[0], "ico--sm")}<span>${esc(pill[1])}</span></button>` : "";
  return `<div class="w-top" data-key="w-top">${cast}${p}</div>`;
}
ACTIONS["pill-resume"] = (el) => act("resume", {}, el);
ACTIONS["tv-golive"] = () => hooks.go("settings");
ACTIONS["go-live"] = () => hooks.go("live");

/* ---------- "Now on TV": one line that says what the TV is doing and who put it there ---------- */
const REMOTE_SAID = { pause: "Auto paused from the TV remote", resume: "Auto turned on from the TV remote",
  skip: "Skipped from the TV remote", stay: "Kept from the TV remote" };
export function onTvLine(S) {
  const n = S.now, m = S.mode || {}, c = m.last_cmd;
  const fresh = c && nowS() - num(c.at) < 20;
  if (app.conn === "wait") return ["wait", "Reconnecting · this may be out of date"];
  if (!n) return ["idle", m.paused ? "Auto is off" : "Nothing on yet"];
  if (n.switching) return ["switching", `Switching the TV to ${n.matchup || "this game"}…`];
  const p = m.pending_switch;
  if (p && num(p.at) > nowS()) return ["headsup", `Switching to ${p.matchup} in a moment`];
  if (n.kind === "replay") return ["replay", "Replay · back to live right after"];
  if (fresh && c.by === "remote" && REMOTE_SAID[c.action]) return ["remote", REMOTE_SAID[c.action]];
  if (m.paused && m.backed_off) return ["paused", `Auto paused: ${m.backed_off.why}`];
  if (m.paused) return ["paused", "Auto is off · staying on this game"];
  if ((m.locked_game && m.locked_game === n.game_id) || m.state === "locked") return ["locked", "Staying on this game"];
  if (n.picked_by === "phone") return ["you", "You picked this game"];
  if (n.picked_by === "remote") return ["you", "Picked on the TV remote"];
  return ["auto", "Auto picked this"];
}
function onTvHead(S) {
  const [k, t] = onTvLine(S);
  return `<div class="ontv ontv--${k}" data-key="ontv" role="status" aria-live="polite"><span class="ontv-l"><i></i>Now on TV</span><span class="ontv-s ell">${esc(t)}</span></div>`;
}

/* ---------- the heads-up: Auto is about to switch; one tap keeps the TV where it is ---------- */
function headsUp(S) {
  const p = get(S, "mode.pending_switch");
  if (!p || num(p.at) <= nowS()) return "";
  const g = gameById(p.game_id);
  const [ai, hi] = g ? pairInks(g.away, g.home) : ["var(--info)", "var(--info)"];
  // Floats where the three buttons are, so Stay is under your thumb wherever you've scrolled.
  return `<div class="hu" data-key="w-acts" style="--a-ink:${ai};--h-ink:${hi}" role="alert">
    <div class="hu-top">${g ? `<span class="logo-pair">${logo(g.away, { size: 28 })}${logo(g.home, { size: 28 })}</span>` : icon("skip")}
      <div class="grow"><small>Auto is switching to</small><b class="ell">${esc(p.matchup)}</b></div>
      <span class="hu-cd" data-clockdown="${num(p.at)}" data-own>${esc(countdown(p.at))}</span></div>
    <button class="hu-stay" data-act="banner-stay">${icon("pin")}Stay on ${esc(p.stay_on)}</button>
    <small class="hu-note">Or press Back on the TV remote</small>
  </div>`;
}

/* ---------- Auto: on or off, and what it follows ---------- */
function autoRow(S) {
  const A = S.autopilot || {};
  const m = S.mode || {};
  const on = !m.paused;
  const mode = autoMode(S);
  const t = mode === "all" ? "Every game" : mode === "mine" ? "My stuff" : "Games I pick";
  const sub = mode === "mine" ? "Your teams, fantasy players and bets" : mode === "all" ? "The best moment anywhere" : num(A.live) ? `${num(A.live_on)} of ${num(A.live)} live games on` : "Tap to pick the games";
  return `<div class="w-auto ${on ? "is-on" : ""}" data-key="w-auto">
    <button class="w-auto-tg" data-act="auto-toggle" role="switch" aria-checked="${on}" aria-label="Auto switching"><i></i></button>
    <button class="w-auto-txt" data-act="open-autolist"><small>Auto ${on ? "on" : "off"}</small><b class="ell">${esc(on ? t : m.backed_off ? "You're using the TV" : "Stays on this game")}</b><small class="ell">${esc(on ? sub : `Turn it on to follow ${t.toLowerCase()}`)}</small></button>
    <button class="w-follow-c" data-act="open-autolist">Change</button>
  </div>`;
}
ACTIONS["auto-toggle"] = (el) => act(get(app.S, "mode.paused") ? "resume" : "pause", {}, el);

/* ---------- the three buttons ---------- */
function watchActs(S) {
  const n = S.now;
  if (!n) return `<div class="w-acts w-acts--one" data-key="w-acts"><button class="w-act w-act--main" data-act="open-change">${icon("swap")}<span>Pick a game</span></button></div>`;
  const stay = get(S, "mode.locked_game") === n.game_id || get(S, "mode.state") === "locked";
  return `<div class="w-acts w-acts--3" data-key="w-acts">
    <button class="w-act w-act--main" data-act="open-change">${icon("swap")}<span>Switch</span></button>
    <button class="w-act ${stay ? "w-act--on" : ""}" data-act="stay-toggle" aria-pressed="${stay}">${icon(stay ? "lock" : "pin")}<span>${stay ? "Staying" : "Stay here"}</span></button>
    <button class="w-act" data-act="skip-now">${icon("skip")}<span>Skip</span></button>
  </div>`;
}
ACTIONS["stay-toggle"] = (el) => {
  const gid = get(app.S, "now.game_id");
  if (!gid) return;
  const stay = get(app.S, "mode.locked_game") === gid || get(app.S, "mode.state") === "locked";
  return act(stay ? "unlock" : "lock", { game_id: gid }, el);
};
ACTIONS["skip-now"] = (el) => { const gid = get(app.S, "now.game_id"); return gid ? act("skip", { game_id: gid }, el) : null; };

/* ---------- one "up next" row: the hidden stick's game when it has one, else the next switch ---------- */
function upNext(S) {
  if (get(S, "mode.pending_switch")) return "";   // the heads-up card above already says where it's going
  const sb = S.standby && S.standby.game_id ? S.standby : null;
  const f = nextFor(S);
  if (!sb && !f) return "";
  const g = sb ? gameById(sb.game_id) : f.g;
  const nx = f ? f.nx : null;
  const [ai, hi] = g ? pairInks(g.away, g.home) : ["var(--info)", "var(--info)"];
  const what = sb ? (sb.matchup || (g && g.matchup)) : stripMatchup(nx.reason, g ? g.matchup : nx.matchup) || (g && g.matchup);
  const why = sb ? (sb.ready ? "Ready to go on" : "Getting it ready") : nx && nx.why_waiting ? `Waiting: ${nx.why_waiting}` : "";
  return `<div class="next" data-key="next" style="--a-ink:${ai};--h-ink:${hi}" ${g ? `data-act="open-game" data-gid="${attr(g.id)}" role="button"` : ""}>
    ${g ? `<div class="logo-pair">${logo(g.away, { size: 30 })}${logo(g.home, { size: 30 })}</div>` : `<span class="pick-ic" style="width:40px;height:40px">${icon("arrow-right")}</span>`}
    <div class="grow"><div class="lbl">Up next${g && !sb ? ` · ${esc(g.matchup)}` : ""}</div>
      <div class="what ell">${esc(what)}</div>${why ? `<div class="why ell">${esc(why)}</div>` : ""}</div>
    ${sb && sb.ready ? `<span class="ready">${icon("check")}Ready</span>` : `<span class="wait-ring" aria-hidden="true"></span>`}
  </div>`;
}

/* ---------- missed big plays: one row, the list opens in a sheet ---------- */
function missedRow(S) {
  const q = arr(S.queue);
  if (!q.length) return "";
  return `<button class="w-missed" data-act="open-missed" data-key="w-missed">${icon("replay")}<span class="grow"><b>${q.length} big play${q.length === 1 ? "" : "s"} you missed</b><small>They replay on the TV at the next break</small></span>${icon("chevron-right")}</button>`;
}
ACTIONS["open-missed"] = () => openSheet({ id: "missed", live: true, label: "Big plays you missed", render: () => {
  const S = app.S || {};
  return `<h3>Big plays you missed</h3><p class="lead">Each one replays on the TV during the next break. Tap ▶ to play it now.</p>${queue(S)}`;
} });

function nextFor(S) {
  const nx = S.next;
  if (!nx) return null;
  let g = nx.game_id ? gameById(nx.game_id) : null;
  if (!g && nx.reason) {
    const r = String(nx.reason);
    g = games().find((x) => x.phase === "live" && x.reason && (r.includes(x.reason) || x.reason.includes(r) || (x.matchup && r.includes(x.matchup)))) || null;
  }
  return { nx, g };
}
const stripMatchup = (r, m) => { const s = String(r || ""); return m && s.startsWith(m) ? s.slice(m.length).replace(/^\s*[·:—-]\s*/, "") : s; };

/* nothing on the TV yet: illustrated card + countdown to the first game + tonight's slate */
function idle(S) {
  const all = games();
  const up = all.filter((g) => g.phase === "pre" && g.start_time).sort((a, b) => a.start_time - b.start_time);
  const first = up.find((g) => g.mine) && up[0] && up.find((g) => g.mine).start_time - up[0].start_time < 1800 ? up.find((g) => g.mine) : up[0];
  const liveN = all.filter((g) => g.phase === "live").length;
  const title = liveN ? "Picking a game" : up.length ? "Nothing live yet" : "Quiet night";
  const body = liveN ? "Autopilot is lining up the best game on." : up.length ? "Autopilot takes over the moment the first game starts." : "No games on the schedule right now.";
  const nextCard = first ? `<div class="idle-next" data-act="open-game" data-gid="${attr(first.id)}" role="button">
      <div>${logo(first.away, { size: 52, dark: true })}<div class="ab">${esc(get(first, "away.abbr"))}</div></div>
      <div><div class="cd" data-clockdown="${num(first.start_time)}" data-own>${esc(countdown(first.start_time))}</div><div class="when">${esc(fmtStart(first.start_time))}${first.league ? ` · ${first.league.toUpperCase()}` : ""}</div></div>
      <div>${logo(first.home, { size: 52, dark: true })}<div class="ab">${esc(get(first, "home.abbr"))}</div></div>
    </div>` : "";
  const mineFirst = [...up].sort((a, b) => (b.mine - a.mine) || a.start_time - b.start_time).slice(0, 8);
  const tonight = mineFirst.length ? `${sec("Tonight", { n: up.length, key: "sec-tonight", aside: up.length > 8 ? "Your teams first" : "" })}
    <div class="card rows" data-key="tonight" data-flip>${mineFirst.map((g) => `<div class="r r--tap" data-key="t:${attr(g.id)}" data-act="open-game" data-gid="${attr(g.id)}" role="button">
      <span class="logo-pair">${logo(g.away, { size: 30 })}${logo(g.home, { size: 30 })}</span>
      <div class="grow"><div class="t1">${esc(g.matchup)}${g.mine ? ` ${icon("star", "ico--fill ico--xs")}` : ""}</div><div class="t2 ell">${esc(whereLabel(g) || "Channel not set")}</div></div>
      <span class="side">${esc(fmtTime(g.start_time))}</span></div>`).join("")}</div>` : "";
  return `<div class="idle on-dark" data-key="idle">${ART.tv("idle")}<h2>${esc(title)}</h2><p>${esc(body)}</p>${nextCard}</div>${tonight}`;
}
function countdown(ts) {
  const s = Math.max(0, num(ts) - nowS());
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = Math.floor(s % 60);
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(x).padStart(2, "0")}` : `${m}:${String(x).padStart(2, "0")}`;
}
export { countdown };

const KIND_TAG = { td: "TD", goal: "Goal", hr: "HR", turnover: "Turnover", fg: "FG", safety: "Safety", three: "3PT" };
function queue(S) {
  const q = arr(S.queue);
  const head = sec("Catch-up", { n: q.length || "", key: "sec-queue", aside: q.length ? "Plays during the next break" : "" });
  if (!q.length) {
    return `${head}<div class="card" data-key="queue-empty">${empty("replay", "All caught up", "Big plays you miss land here and replay during the next commercial.", "", "empty--sm", "q")}</div>`;
  }
  return `${head}<div class="card rows" data-key="queue" data-flip>${q.map((it) => {
    const g = gameById(it.game_id);
    const sp = g && g.spotlight && g.spotlight.play_id && g.spotlight.play_id === it.play_id ? g.spotlight : null;
    const t = sp && g ? teamBy(g, sp.team) : null;
    const media = sp
      ? `${avatar(sp, { size: 52, team: t })}${t ? `<span class="logo-badge">${logo(t, { size: 18 })}</span>` : ""}`
      : g ? `<span class="logo-pair" style="flex-direction:column;align-items:flex-start">${logo(g.away, { size: 30 })}<span style="margin:-12px 0 0 18px">${logo(g.home, { size: 30 })}</span></span>` : `<span class="avatar" style="--s:52px"><b class="on">${icon("replay")}</b></span>`;
    const tag = KIND_TAG[it.kind] || "Big play";
    return `<div class="r" data-key="q:${attr(it.play_id || it.label)}">
      <div class="q-media">${media}</div>
      <div class="grow"><div class="row" style="gap:6px"><span class="q-kind q-kind--${attr(it.kind)}">${esc(tag)}</span><span class="t2 ell" style="margin:0">${esc(it.matchup || (g && g.matchup))} · ${esc(fmtAgo(it.at))}</span></div>
        <div class="t1 clamp2" style="margin-top:4px">${esc(it.label)}</div>${it.reason ? `<div class="q-why">${icon("zap", "ico--xs")}${esc(it.reason)}</div>` : ""}</div>
      <button class="play-btn" data-act="replay" data-gid="${attr(it.game_id)}" data-play="${attr(it.play_id)}" aria-label="Play replay: ${attr(it.label)}">${icon("play")}</button>
    </div>`;
  }).join("")}</div>`;
}

export function timeline(S) {
  const log = arr(S.log).slice(0, 12);
  const allDry = log.length && log.every((l) => l.dry_run);
  const head = sec("Recent switches", { key: "sec-log", aside: allDry ? "Dry run" : "" });
  if (!log.length) return `${head}<div class="card" data-key="log-empty">${empty("timeline", "No switches yet", "Every channel change shows up here with the reason it made it.", "", "empty--sm", "tl")}</div>`;
  return `${head}<div class="card tl" data-key="log" data-flip>${log.map((l) => {
    const g = gameById(l.to);
    const [ic, kname] = KIND[l.kind] || ["tv", l.kind || "Switch"];
    return `<div class="tl-i" data-key="l:${attr(l.ts)}:${attr(l.to)}" ${g ? `data-act="open-game" data-gid="${attr(g.id)}" role="button"` : ""}>
      <span class="tl-node">${icon(ic)}</span>
      <div style="min-width:0">
        <div class="tl-top">${g ? `<span class="logo-pair">${logo(g.away, { size: 20 })}${logo(g.home, { size: 20 })}</span>` : ""}<span class="m ell">${esc(l.matchup || (g && g.matchup))}</span><span class="t">${esc(fmtTime(l.ts))}</span></div>
        <div class="tl-why">${esc(l.reason)}</div>
        <div class="tl-tags"><span class="tag tag--kind">${esc(kname)}</span>${l.dry_run && !allDry ? `<span class="tag tag--would">Would switch</span>` : ""}${l.ok === false && !l.dry_run ? `<span class="tag tag--fail">Failed</span>` : ""}${l.took ? `<span class="tag">${num(l.took).toFixed(1)}s</span>` : ""}</div>
      </div></div>`;
  }).join("")}</div>`;
}

/* ---------- hero switch: old hero fades out while a team-color sweep brings the new one in ---------- */
function heroSwitch(root, ghost) {
  const wrap = root.querySelector(".hero-wrap");
  const hero = wrap && wrap.querySelector(".hero");
  if (!wrap || !hero || reduceMotion() || document.hidden) return;
  ghost.setAttribute("data-ghost", "");
  ghost.removeAttribute("data-key");
  ghost.classList.add("hero-ghost");
  ghost.style.cssText = "position:absolute;inset:0;z-index:3;pointer-events:none;margin:0";
  wrap.appendChild(ghost);
  ghost.animate([{ opacity: 1, transform: "none", filter: "blur(0)" }, { opacity: 0, transform: "translateX(-28px) scale(.97)", filter: "blur(4px)" }],
    { duration: 420, easing: "cubic-bezier(.55,0,1,.45)", fill: "forwards" }).onfinish = () => ghost.remove();
  setTimeout(() => ghost.remove(), 900);
  hero.animate([{ opacity: 0, transform: "translateX(26px) scale(.985)" }, { opacity: 1, transform: "none" }], { duration: 620, easing: EASE_OUT, delay: 120, fill: "backwards" });
  const sweep = hero.querySelector(".hero-sweep");
  if (sweep) sweep.animate([{ opacity: 0.95, transform: "translateX(-110%)" }, { opacity: 0.95, transform: "translateX(110%)", offset: 0.85 }, { opacity: 0, transform: "translateX(120%)" }],
    { duration: 900, easing: "cubic-bezier(.65,0,.35,1)", delay: 80 });
  hero.querySelectorAll(".board-team .logo").forEach((el, i) => el.animate([{ transform: "scale(.4) rotate(-8deg)", opacity: 0 }, { transform: "none", opacity: 1 }],
    { duration: 720, easing: SPRING, delay: 260 + i * 90, fill: "backwards" }));
  hero.querySelectorAll(".board-team .pts, .hero-reason").forEach((el, i) => el.animate([{ transform: "translateY(10px)", opacity: 0 }, { transform: "none", opacity: 1 }],
    { duration: 520, easing: EASE_OUT, delay: 380 + i * 60, fill: "backwards" }));
}

/* ---------- actions ---------- */
ACTIONS["now-act"] = async (el) => {
  const a = el.dataset.a;
  const gid = get(app.S, "now.game_id");
  await act(a, gid && a !== "back" ? { game_id: gid } : {}, el);
};
ACTIONS["replay"] = (el, e) => { e && e.stopPropagation(); act("replay", { game_id: el.dataset.gid, value: el.dataset.play }, el); };

/* ---------- Switch game sheet: let Pulse pick, next best, back, or keep one game on ---------- */
function changeSheet() {
  const S = app.S || {};
  const m = S.mode || {};
  const n = S.now;
  const focused = m.focus_mode && m.focus_mode !== "autopilot" && m.focus_game;
  const mode = m.focus_mode === "focus_must_see" ? "focus_must_see" : "focus";
  const live = games().filter((g) => g.phase === "live").sort((a, b) => (b.mine - a.mine) || num(b.score) - num(a.score));
  const pre = games().filter((g) => g.phase === "pre").sort((a, b) => num(a.start_time) - num(b.start_time)).slice(0, 8);
  const row = (a, ic, t, sub, on = false) => `<button class="pick" data-act="change-pick" data-a="${a}" aria-pressed="${on}">
    <span class="pick-ic">${icon(ic)}</span><span class="grow"><span class="t1" style="display:block">${esc(t)}</span><span class="t2" style="display:block">${esc(sub)}</span></span><span class="tick">${icon("check")}</span></button>`;
  const pick = (g) => `<button class="pick" data-act="change-pick" data-gid="${attr(g.id)}" aria-pressed="${!!focused && m.focus_game === g.id}">
    <span class="logo-pair">${logo(g.away, { size: 30 })}${logo(g.home, { size: 30 })}</span>
    <span class="grow"><span class="t1" style="display:block">${esc(g.matchup)}${g.mine ? ` ${icon("star", "ico--fill ico--xs")}` : ""}${n && n.game_id === g.id ? ` <span class="on-tag">On now</span>` : ""}${hotBadge(g, { short: true })}</span><span class="t2 ell" style="display:block">${esc(g.phase === "live" ? status(g).text + (g.reason ? " · " + g.reason : "") : fmtStart(g.start_time))}</span></span>
    <span class="tick">${icon("check")}</span></button>`;
  return `<h3>Switch game</h3>
    <p class="lead">Tap a game to put it on the TV now, or let Pulse keep jumping to the best moment.</p>
    <div class="pick-list" style="margin-top:14px">
      ${row("auto", "autopilot", "Let Pulse pick", "Best game anywhere, your teams first", !focused)}
      ${n ? row("back", "back", "Go back", "To the game that was on before") : ""}
    </div>
    ${live.length ? `<div class="sheet-sec"><h4>Put this game on</h4><small>${live.length} live</small></div><div class="pick-list">${live.map(pick).join("")}</div>` : ""}
    ${pre.length ? `<div class="sheet-sec"><h4>Starting soon</h4></div><div class="pick-list">${pre.map(pick).join("")}</div>` : ""}
    <div class="sheet-sec"><h4>While one game is on</h4></div>
    ${seg([{ v: "focus", label: "Only leave at breaks" }, { v: "focus_must_see", label: "+ must-see plays" }], mode, { act: "focus-mode", label: "While one game is on" })}`;
}
ACTIONS["open-change"] = () => openSheet({ id: "change", live: true, label: "Switch game", render: changeSheet });
ACTIONS["open-focus"] = ACTIONS["open-change"];
ACTIONS["change-pick"] = async (el) => {
  const gid = el.dataset.gid, a = el.dataset.a;
  const mode = get(app.S, "mode.focus_mode") === "focus_must_see" ? "focus_must_see" : "focus";
  const now = get(app.S, "now.game_id");
  const r = gid ? await act("focus", { game_id: gid, value: mode }, el)
    : a === "auto" ? await act("autopilot", {}, el)
      : await act(a, a === "skip" && now ? { game_id: now } : {}, el);
  if (r && r.ok !== false) closeSheet(sheetById("change"));
};
ACTIONS["focus-mode"] = (el) => {
  const gid = get(app.S, "mode.focus_game");
  app.ui.focusMode = el.dataset.v;
  if (gid) act("focus", { game_id: gid, value: el.dataset.v }, el);
  else { const s = sheetById("change"); el.closest(".seg").style.setProperty("--i", el.dataset.v === "focus" ? 0 : 1); if (s) s.update(); }
};

/* ---------- More sheet ---------- */
function moreSheet() {
  const S = app.S || {};
  const n = S.now;
  const g = n ? gameById(n.game_id) : null;
  const gid = n ? n.game_id : "";
  const dis = n ? "" : "disabled";
  const tile = (a, ic, t, sub, cls = "", extra = "") => `<button class="act-tile ${cls}" data-act="more-act" data-a="${a}" data-gid="${attr(gid)}" ${extra}>${icon(ic)}<span>${esc(t)}<small>${esc(sub)}</small></span></button>`;
  const open = (act, ic, t, sub) => `<button class="act-tile" data-act="${act}">${icon(ic)}<span>${esc(t)}<small>${esc(sub)}</small></span></button>`;
  return `<h3>More controls</h3>
    <p class="lead">${n ? `On now: ${esc(n.matchup || (g && g.matchup))}` : "Nothing is on yet."}</p>
    <div class="actions-grid">
      ${open("remote-open", "grid", "Remote", "Arrows, OK, volume")}
      ${open("tv-open", "tv", "TV view", "Full screen scoreboard")}
      ${open("open-autolist", "autopilot", "Pick which games", "What Pulse switches between")}
      ${tile(g && g.boosted ? "unboost" : "boost", "flame", g && g.boosted ? "Show it less" : "Show it more", "Rank this game higher", "", dis)}
      ${tile("mute", "mute", "Never show this game", "Pulse won't switch to it", "", dis)}
      ${tile("set-channel", "tv", "Fix the channel", "If it opened the wrong one", "", dis)}
      ${tile("saw_it", "eye", "I just saw it", "Tap as a big play shows: it learns your delay")}
      ${tile("vote-up", "thumb-up", "Good switch", "Teach it what you like", "act-tile--good", dis)}
      ${tile("vote-down", "thumb-down", "Bad switch", "Teach it what to avoid", "act-tile--bad", dis)}
    </div>`;
}
ACTIONS["open-more"] = () => openSheet({ id: "more", live: true, label: "More controls", render: moreSheet });
ACTIONS["more-act"] = async (el) => {
  const a = el.dataset.a, gid = el.dataset.gid;
  if (a === "set-channel") { ACTIONS["set-channel"](el); return; }
  if (a === "mute") {
    const ok = await confirmSheet({ title: "Never show this game?", body: "Pulse won't switch to it again. You can undo this from the game's card any time.", ok: "Hide it", danger: true, ic: "mute" });
    if (!ok) return;
  }
  const map = { "vote-up": ["vote", 1], "vote-down": ["vote", -1] };
  const [action, value] = map[a] || [a, undefined];
  const extra = {};
  if (gid && action !== "saw_it") extra.game_id = gid;
  if (value !== undefined) extra.value = value;
  const r = await act(action, extra, el);
  if (r && r.ok !== false && action !== "saw_it" && action !== "pause" && action !== "resume") closeSheet(sheetById("more"));
  else if (r && r.ok !== false) { const s = sheetById("more"); if (s) s.update(); }
};

