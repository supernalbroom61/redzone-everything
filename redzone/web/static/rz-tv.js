/* TV view: a full-screen, lean-back screen for a TV, a PC or a phone held sideways.
   Everything is reachable with a remote: arrows move between tiles, OK/Enter presses, Back/Escape leaves.
   Shortcuts: Space or Play/Pause pauses, N or Next skips, P or Previous goes back, F toggles full screen.
   It reads the same live state as the phone screens and re-renders on every update. */

import { app, ACTIONS, attr, esc, get, arr, num, games, gameById, nowS, fmtDur, status, teamVars } from "./rz-core.js?v=45";
import { patch } from "./rz-dom.js?v=45";
import { icon, logo, leagueImg } from "./rz-ui.js?v=45";
import { board } from "./rz-cards.js?v=45";
import { act } from "./rz-api.js?v=45";

let root = null;
let focusKey = "";

export const tvOpen = () => !!(root && !root.hidden);

export function openTV({ full = true } = {}) {
  if (!root) {
    root = document.createElement("div");
    root.id = "tv";
    root.className = "tv on-dark";
    root.setAttribute("role", "dialog");
    root.setAttribute("aria-label", "TV view");
    document.body.appendChild(root);
    root.addEventListener("focusin", (e) => { const k = e.target.closest("[data-tvf]"); if (k) focusKey = k.dataset.key; });
  }
  root.hidden = false;
  document.documentElement.classList.add("tv-on");
  if (location.hash !== "#tv") history.replaceState(null, "", `${location.pathname}${location.search}#tv`);
  if (full) fullscreen(true);
  renderTV();
  const first = root.querySelector(".tv-tile.on") || root.querySelector("[data-tvf]");
  if (first && !root.contains(document.activeElement)) first.focus();
}

export function closeTV() {
  if (!root) return;
  root.hidden = true;
  document.documentElement.classList.remove("tv-on");
  fullscreen(false);
  if (location.hash === "#tv") history.replaceState(null, "", `${location.pathname}${location.search}#${app.tab || "now"}`);
}

function fullscreen(on) {
  try {
    if (on && !document.fullscreenElement && document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(() => {});
    if (!on && document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => {});
  } catch { /* phones without the API still get the full-window view */ }
}

/* ---------- render ---------- */
export function renderTV() {
  if (!tvOpen()) return;
  const S = app.S;
  if (!S) { patch(root, `<div class="tv-wait">Connecting…</div>`); return; }
  const m = S.mode || {};
  const n = S.now;
  const g = n ? gameById(n.game_id) : null;
  const live = games().filter((x) => x.phase === "live")
    .sort((a, b) => (b.mine ? 1 : 0) - (a.mine ? 1 : 0) || String(a.id).localeCompare(String(b.id)));   // a stable order, so the remote's position doesn't jump when the game changes
  const clock = new Date(nowS() * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  patch(root, `
    <header class="tv-top" data-key="tv-top">
      <div class="tv-brand"><svg class="tv-logo" viewBox="0 0 300 110" role="img" aria-label="Pulse"><use href="#i-logo"/></svg><small>${esc(m.paused ? "Paused" : m.focus_mode && m.focus_mode !== "autopilot" ? "Focus" : "Autopilot")}${live.length ? ` · ${live.length} live` : ""}</small></div>
      <div class="tv-hint">${icon("chevron-right", "ico--xs")}Arrows to move · OK to watch · A or ≡ turns a game's Auto on/off · Back to leave</div>
      <div class="tv-clock tnum">${esc(clock)}</div>
    </header>
    <div class="tv-main" data-key="tv-main">
      <section class="tv-now" data-key="tv-now" ${g ? `style="${teamVars(g.away, g.home, true)}"` : ""}>${nowBlock(n, g)}</section>
      <aside class="tv-side" data-key="tv-side">${fantasyBlock(S)}${playsBlock(S)}</aside>
    </div>
    ${m.pending_switch && num(m.pending_switch.at) > nowS() ? `<div class="tv-note" data-key="tv-pend">Switching to <b>${esc(m.pending_switch.matchup)}</b> in ${Math.ceil(num(m.pending_switch.at) - nowS())}s</div>`
      : m.paused && m.backed_off ? `<div class="tv-note" data-key="tv-off">Paused: ${esc(m.backed_off.why)}. Resume when you want Auto back.</div>` : ""}
    <div class="tv-ctrl" data-key="tv-ctrl">
      ${m.pending_switch && num(m.pending_switch.at) > nowS() ? btn("stay", "check", `Stay on ${m.pending_switch.stay_on}`) : ""}
      ${btn("back", "back", "Go back")}
      ${btn("skip", "skip", "Skip", !n)}
      ${btn(m.paused ? "resume" : "pause", m.paused ? "play" : "pause", m.paused ? "Resume" : "Pause")}
      ${m.focus_mode && m.focus_mode !== "autopilot" ? btn("autopilot", "autopilot", "Back to Autopilot") : ""}
      <button class="tv-btn" data-tvf data-key="tv-full" data-act="tv-full">${icon("tv")}Full screen</button>
      <button class="tv-btn" data-tvf data-key="tv-exit" data-act="tv-exit">${icon("x")}Leave TV view</button>
    </div>
    <div class="tv-games" data-key="tv-games">${live.length ? live.map((x) => tile(x, n)).join("") : `<div class="tv-empty">No games live right now.</div>`}</div>`);
  const want = focusKey && root.querySelector(`[data-key="${CSS.escape(focusKey)}"]`);
  if (want && document.activeElement !== want && root.contains(document.activeElement) === false) want.focus({ preventScroll: true });
}

const btn = (a, ic, label, disabled = false) =>
  `<button class="tv-btn" data-tvf data-key="tv-${a}" data-act="tv-act" data-a="${attr(a)}" ${disabled ? "disabled" : ""}>${icon(ic, "ico--fill")}${esc(label)}</button>`;

function nowBlock(n, g) {
  if (!n) return `<div class="tv-idle"><h2>Nothing on yet</h2><p>Autopilot takes over the moment a game goes live.</p></div>`;
  const game = g ? { ...n, ...g } : n;
  const since = num(n.since, 0);
  return `<div class="tv-now-top">${leagueImg(game.league, { dark: true })}<span class="tv-on-for">${icon("clock")}on for <b data-since="${since}">${since ? fmtDur(nowS() - since) : "—"}</b></span>
      <span class="tv-where">${icon("tv")}${esc(typeof n.where === "string" && n.where ? n.where : "")}</span></div>
    ${g ? board(game) : `<h2 class="tv-title">${esc(n.matchup || "Now playing")}</h2>`}
    <p class="tv-reason">${esc(n.reason || game.reason, "Watching the best game on.")}</p>`;
}

function tile(g, n) {
  const st = status(g);
  const on = n && n.game_id === g.id;
  const sc = (s) => (g.league === "golf" ? "" : esc(get(g, `${s}.score`), ""));
  return `<button class="tv-tile ${on ? "on" : ""}" data-tvf data-key="tv-g:${attr(g.id)}" data-act="tv-watch" data-gid="${attr(g.id)}" style="${teamVars(g.away, g.home, true)}" aria-label="Watch ${attr(g.matchup)}">
    ${g.league === "golf" ? `<div class="tv-t-golf">${esc(g.event || g.matchup)}</div>` : `
    <div class="tv-t-row">${logo(g.away, { size: 30, dark: true })}<b class="tv-ab">${esc(get(g, "away.abbr"))}</b><span class="tnum">${sc("away")}</span></div>
    <div class="tv-t-row">${logo(g.home, { size: 30, dark: true })}<b class="tv-ab">${esc(get(g, "home.abbr"))}</b><span class="tnum">${sc("home")}</span></div>`}
    <div class="tv-t-st">${on ? `<i class="live-dot"></i>On now` : esc(st.text || "Live")}<span class="tv-t-auto ${g.auto_on === false ? "off" : ""}">${g.auto_on === false ? "Auto off" : "Auto"}</span></div>
  </button>`;
}

function fantasyBlock(S) {
  const boards = arr(get(S, "fantasy.boards")).filter((b) => b.on !== false);
  if (!boards.length && S.fantasy && S.fantasy.me) boards.push({ key: "f", me: S.fantasy.me, opponent: S.fantasy.opponent, my_points: S.fantasy.my_points, opp_points: S.fantasy.opp_points });
  if (!boards.length) return "";
  const pts = (v) => (Number.isFinite(num(v, NaN)) ? num(v).toFixed(1) : "—");
  return `<h3>Fantasy</h3>${boards.slice(0, 4).map((b) => {
    const lead = num(b.my_points) - num(b.opp_points);
    return `<div class="tv-fb" data-key="tv-fb:${attr(b.key)}"><div class="grow ell">${esc(b.me || "My team")}<small class="ell">vs ${esc(b.opponent || "—")}</small></div>
      <b class="tnum">${pts(b.my_points)}</b><small class="tnum ${lead >= 0 ? "up" : "down"}">${lead >= 0 ? "+" : ""}${lead.toFixed(1)}</small></div>`;
  }).join("")}`;
}

function playsBlock(S) {
  const list = arr(S.big_plays).slice(0, 3);
  if (!list.length) return "";
  return `<h3>Big plays</h3>${list.map((b) => `<button class="tv-bp" data-tvf data-key="tv-bp:${attr(b.play_id || b.game_id)}" data-act="tv-watch" data-gid="${attr(b.game_id)}">
    <small>${esc(b.matchup)}</small><span class="clamp2">${esc(b.mine || b.text)}</span></button>`).join("")}`;
}

/* ---------- actions ---------- */
const cur = () => get(app.S, "now.game_id");
ACTIONS["tv-open"] = () => openTV();
ACTIONS["tv-exit"] = () => closeTV();
ACTIONS["tv-full"] = () => fullscreen(!document.fullscreenElement);
ACTIONS["tv-watch"] = (el) => { if (el.dataset.gid && el.dataset.gid !== cur()) act("watch", { game_id: el.dataset.gid }, el); };
ACTIONS["tv-act"] = (el) => { const a = el.dataset.a; act(a, cur() && (a === "skip" || a === "pause") ? { game_id: cur() } : {}, el); };

/* ---------- remote / keyboard ---------- */
const DIRS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
function move(dx, dy) {
  const items = [...root.querySelectorAll("[data-tvf]:not([disabled])")];
  if (!items.length) return;
  const from = root.contains(document.activeElement) ? document.activeElement : null;
  if (!from) { (root.querySelector(".tv-tile.on") || items[0]).focus(); return; }
  const r = from.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  let best = null, bestD = Infinity;
  for (const el of items) {
    if (el === from) continue;
    const q = el.getBoundingClientRect(), x = q.left + q.width / 2 - cx, y = q.top + q.height / 2 - cy;
    const along = dx ? x * dx : y * dy;   // distance in the pressed direction
    if (along <= 4) continue;
    const across = dx ? Math.abs(y) : Math.abs(x);
    const d = along + across * 2.5;      // prefer staying in the same row/column
    if (d < bestD) { bestD = d; best = el; }
  }
  if (best) { best.focus(); best.scrollIntoView({ block: "nearest", inline: "nearest" }); }
}

function key(e) {
  if (!tvOpen()) return;
  const k = e.key;
  const S = app.S || {};
  if (DIRS[k]) { e.preventDefault(); e.stopPropagation(); move(...DIRS[k]); return; }
  if (k === "Escape" || k === "Backspace" || k === "GoBack" || k === "BrowserBack") { e.preventDefault(); e.stopPropagation(); closeTV(); return; }
  if (k === " " || k === "MediaPlayPause" || k === "k") { e.preventDefault(); e.stopPropagation(); act(get(S, "mode.paused") ? "resume" : "pause", {}); return; }
  if (k === "MediaTrackNext" || k === "MediaFastForward" || k === "n") { e.preventDefault(); if (cur()) act("skip", { game_id: cur() }); return; }
  if (k === "MediaTrackPrevious" || k === "MediaRewind" || k === "p") { e.preventDefault(); act("back", {}); return; }
  if (k === "f") { e.preventDefault(); fullscreen(!document.fullscreenElement); return; }
  if (k === "a" || k === "ContextMenu") {   // the focused game's Auto switch (≡ is the menu key on a Fire TV remote)
    const t = document.activeElement && document.activeElement.closest && document.activeElement.closest(".tv-tile");
    const g = t && gameById(t.dataset.gid);
    if (g) {
      e.preventDefault();
      const on = g.auto_on === false;
      g.auto_on = on;
      act("auto", { game_id: g.id, value: on });
      renderTV();
    }
    return;
  }
  if (k === "Enter" && !root.contains(document.activeElement)) { e.preventDefault(); move(0, 1); }
}
document.addEventListener("keydown", key, true);
document.addEventListener("fullscreenchange", () => renderTV());
window.addEventListener("hashchange", () => { if (location.hash === "#tv") openTV({ full: false }); else if (tvOpen()) closeTV(); });
