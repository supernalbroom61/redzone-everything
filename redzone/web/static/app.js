/* RedZone Everything — phone UI entry point.
   Vanilla ES modules, no build step. Live state arrives over SSE the moment it changes (rz-api.js); every screen renders an HTML
   string that rz-dom.js patch()es into the live DOM by key, so animations, scroll and open sheets survive.
   Cache-busting: index.html and every import carry the same ?v=N — bump them all together when shipping changes. */

import {
  app, ACTIONS, CHANGES, INPUTS, hooks, store, MOCK, Q, esc, num, get, arr, gameById, nowS, fmtDur, fmtCountdown,
  installImages, reduceMotion, pairInks, markMine, vibrate,
} from "./rz-core.js?v=56";
import { patch, flash } from "./rz-dom.js?v=56";
import { icon } from "./rz-ui.js?v=56";
import { startStream, act } from "./rz-api.js?v=56";
import { updateSheets, topSheet, closeSheet, toast } from "./rz-sheet.js?v=56";
import { renderNow, countdown } from "./rz-now.js?v=56";
import { renderLive } from "./rz-live.js?v=56";
import { renderGames } from "./rz-games.js?v=56";
import { renderFollow, loadFollow } from "./rz-follow.js?v=56";
import { renderBets } from "./rz-bets.js?v=56";
import { renderLab, loadLab } from "./rz-lab.js?v=56";
import { renderSettings, announce } from "./rz-settings.js?v=56";
import { loadTeams } from "./rz-detail.js?v=56";
import { openTV, renderTV } from "./rz-tv.js?v=56";
import { notifyNew } from "./rz-alerts.js?v=56";
import { updatePopin } from "./rz-popin.js?v=56";
import { checkImport, refreshChannels } from "./rz-channels.js?v=56";
import "./rz-tvsetup.js?v=56";

const TABS = ["now", "live", "follow", "games", "bets", "settings", "lab"];
const BAR = ["now", "live", "bets", "settings"];  // Watch · Scores · Bets · Setup: the only tabs in the bar
const PARENT = { games: "live", follow: "settings", lab: "settings" };   // opened from a tab, with a Back button
const BAR_NAME = { now: "Watch", live: "Scores", bets: "Bets", settings: "Setup" };
const SCREENS = { now: renderNow, live: renderLive, follow: renderFollow, games: renderGames, bets: renderBets, lab: renderLab, settings: renderSettings };
const scrollY = {};
const $ = (id) => document.getElementById(id);

/* ---------- rendering ---------- */
function renderScreen(tab) {
  if (tab !== app.tab) return; // hidden screens render when shown
  const root = $(`scr-${tab}`);
  try { SCREENS[tab](root); } catch (e) { console.error(`render ${tab}`, e); }
}
function render() {
  markMine(app.S);
  chrome();
  renderScreen(app.tab);
  updateSheets();
  renderTV();
}
hooks.render = render;
hooks.renderScreen = renderScreen;
hooks.go = (t) => go(t);
ACTIONS["subback"] = (el) => go(el.dataset.to || "now");

function chrome() {
  const S = app.S;
  const m = (S && S.mode) || {};
  const dry = $("dry-pill");
  dry.hidden = !S || m.dry_run === false || app.tab === "now";   // Watch has its own "Practice mode" pill
  // tab bar: live dot on Now, sweating-bets pip
  const live = !!(S && S.now);
  $("tabbar").querySelector(".tab-live").hidden = !live;
  const pip = $("tabbar").querySelector(".tab-pip");
  const sweat = arr(S && S.bets).filter((b) => num(b.sweat) >= 0.5).length;
  pip.hidden = !sweat;
  pip.textContent = sweat || "";
  banners(S, m);
}

function banners(S, m) {
  const out = [];
  const b = (kind, ic, title, body, btn = "") => `<div class="banner banner--${kind}" data-key="b:${kind}">${icon(ic)}<div class="grow"><b>${esc(title)}</b>${body}</div>${btn}</div>`;
  const resume = `<button class="btn btn--sm" data-act="banner-resume">Resume</button>`;
  if (S) {
    const watch = app.tab === "now";   // Watch shows Paused and the heads-up itself: the "Now on TV" line, the Auto switch, the heads-up card
    if (m.safe) out.push(b("safe", "shield", "Safe mode", "Too many errors in a row, so it stopped switching. Check Health in Settings.", resume));
    else if (m.frozen_until && num(m.frozen_until) > nowS()) out.push(b("frozen", "snow", "Holding still", `It caught itself flip-flopping. Back to normal in <span data-clockdown="${num(m.frozen_until)}" data-own>${esc(countdown(m.frozen_until))}</span>.`, resume));
    else if (watch) { /* shown on the Watch screen itself */ }
    else if (m.paused && m.backed_off) out.push(b("paused", "tv", "Paused: you're using the TV",
      `${esc(cap(m.backed_off.why))}. ${m.backed_off.resume_after_min ? `Auto turns back on after ${num(m.backed_off.resume_after_min)} min on a game, or tap Resume.` : "Tap Resume, or hold ▶❚❚ on the remote, when you want Auto back."}`, resume));
    else if (m.paused) out.push(b("paused", "pause", "Auto-switching paused", "It'll stay right here until you resume.", resume));
    if (!watch && m.pending_switch && num(m.pending_switch.at) > nowS()) out.push(b("switching", "skip", `Switching to ${m.pending_switch.matchup}`,
      `in <span data-clockdown="${num(m.pending_switch.at)}" data-own>${esc(countdown(m.pending_switch.at))}</span>. Press Back on the remote or tap Stay.`,
      `<button class="btn btn--sm" data-act="banner-stay">Stay on ${esc(m.pending_switch.stay_on)}</button>`));
    if (m.control_note) out.push(b("paused", "alert", "Heads up", esc(m.control_note)));
  }
  patch($("banners"), out.join(""));
}

/* ---------- state ---------- */
function applyState(s, from = "") {
  if (!s || typeof s !== "object") return;
  s.games = arr(s.games);
  const prev = app.S;
  const st = num(s.server_time || s.ts, 0);
  if (!MOCK && st) { const k = st - Date.now() / 1000; if (Math.abs(k) < 86400) app.skew = k; }
  app.prev = prev;
  app.S = s;
  const events = diff(prev, s);
  render();
  play(events);
  if (from !== "local") mirror(prev, s);
  notifyNew(s);
  updatePopin(s);
}

/* What happened on the TV side, said on the phone: a buzz when Auto announces a switch, and a note when
   someone used a shortcut on the TV remote. */
function mirror(a, b) {
  if (!a || !b) return;
  const pa = get(a, "mode.pending_switch.game_id"), pb = get(b, "mode.pending_switch.game_id");
  if (pb && pb !== pa) vibrate([18, 60, 18]);
  const ca = get(a, "mode.last_cmd"), cb = get(b, "mode.last_cmd");
  if (cb && cb.by === "remote" && app.tab !== "now" && (!ca || ca.at !== cb.at) && nowS() - num(cb.at) < 10) {   // Watch says it in its "Now on TV" line
    const said = { pause: "Auto paused from the TV remote", resume: "Auto is back on (TV remote)", skip: "Skipped from the TV remote" }[cb.action];
    if (said) toast(said, "info");
  }
}

function diff(a, b) {
  const ev = { scored: [], switched: false };
  if (!a) return ev;
  const old = new Map(arr(a.games).map((g) => [g.id, g]));
  for (const g of b.games) {
    const o = old.get(g.id);
    if (!o || g.phase !== "live") continue;
    for (const side of ["away", "home"]) {
      if (num(get(g, `${side}.score`), 0) > num(get(o, `${side}.score`), 0)) ev.scored.push({ id: g.id, side });
    }
  }
  const pa = a.now ? `${a.now.game_id}|${a.now.kind}` : "", pb = b.now ? `${b.now.game_id}|${b.now.kind}` : "";
  ev.switched = pa !== pb && !!b.now;
  return ev;
}

function play(ev) {
  if (ev.switched) announce(app.S.now);
  if (reduceMotion()) return;
  for (const { id, side } of ev.scored) {
    const g = gameById(id);
    if (!g) continue;
    const [ai, hi] = pairInks(g.away, g.home);
    const color = side === "home" ? hi : ai;
    document.querySelectorAll(`[data-key="g:${CSS.escape(id)}"] > .gc-fx`).forEach((el) => flash(el, color));
    const hero = document.querySelector(`.hero[data-gid="${CSS.escape(id)}"] > .hero-fx`);
    if (hero) flash(hero, color);
  }
}

/* ---------- navigation ---------- */
function go(tab, { initial = false } = {}) {
  if (!TABS.includes(tab)) tab = "now";
  const from = app.tab;
  if (!initial && from === tab) { window.scrollTo({ top: 0, behavior: reduceMotion() ? "auto" : "smooth" }); return; }
  scrollY[from] = window.scrollY;
  app.tab = tab;
  document.body.dataset.tab = tab;   // Watch puts toasts at the top, clear of the Stay and Skip buttons
  store.set("tab", tab);
  if (location.hash.slice(1) !== tab) history.replaceState(null, "", `${location.pathname}${location.search}#${tab}`);
  const dir = PARENT[from] === tab || BAR.indexOf(PARENT[tab] || tab) < BAR.indexOf(PARENT[from] || from) ? "back" : "fwd";
  for (const s of document.querySelectorAll(".screen")) {
    const on = s.dataset.screen === tab;
    if (on) s.dataset.dir = dir;
    s.hidden = !on;
  }
  const bar = $("tabbar");
  const owner = PARENT[tab] || tab;
  bar.style.setProperty("--i", BAR.indexOf(owner));
  for (const b of bar.querySelectorAll(".tab")) b.setAttribute("aria-selected", String(b.dataset.go === owner));
  const back = $("subback");
  back.hidden = !PARENT[tab];
  back.dataset.to = PARENT[tab] || "";
  back.querySelector("span").textContent = PARENT[tab] ? BAR_NAME[PARENT[tab]] : "Back";
  if (!initial && PARENT[tab]) scrollY[tab] = 0;
  if (tab === "lab") loadLab();
  if (tab === "follow") loadFollow(true);
  renderScreen(tab);
  if (app.S) chrome();   // the banners depend on the tab (Watch shows Paused and the heads-up itself)
  window.scrollTo({ top: initial ? 0 : scrollY[tab] || 0 });
}

/* ---------- live timers (1s) ---------- */
function tick() {
  for (const el of document.querySelectorAll("[data-since]")) {
    const s = num(el.dataset.since);
    const t = s ? fmtDur(nowS() - s) : "—";
    if (el.textContent !== t) el.textContent = t;
  }
  for (const el of document.querySelectorAll("[data-countdown]")) {
    const t = fmtCountdown(el.dataset.countdown);
    if (el.textContent !== t) el.textContent = t;
  }
  for (const el of document.querySelectorAll("[data-clockdown]")) {
    const t = countdown(el.dataset.clockdown);
    if (el.textContent !== t) el.textContent = t;
  }
}

/* ---------- connection pill ---------- */
function conn(state) {
  const el = $("conn");
  if (app.conn !== state) { app.conn = state; if (app.S && app.tab === "now") renderScreen("now"); }
  if (el.dataset.state === state) return;
  el.dataset.state = state;
  el.querySelector("span").textContent = { live: "Live", wait: "Reconnecting", mock: "Preview" }[state] || "Connecting";
}

/* ---------- one delegated listener per event type ---------- */
function installEvents() {
  document.addEventListener("click", (e) => {
    const el = e.target.closest("[data-act], [data-go]");
    if (!el || el.disabled || el.getAttribute("aria-disabled") === "true") return;
    if (el.dataset.go) { e.preventDefault(); while (topSheet()) closeSheet(topSheet()); go(el.dataset.go); return; }
    const fn = ACTIONS[el.dataset.act];
    if (!fn) return;
    if (el.tagName === "A") e.preventDefault();
    try { const r = fn(el, e); if (r && r.catch) r.catch((err) => console.error(err)); } catch (err) { console.error(err); }
  });
  document.addEventListener("change", (e) => {
    const el = e.target.closest("[data-change]");
    if (el && CHANGES[el.dataset.change]) CHANGES[el.dataset.change](el, e);
  });
  document.addEventListener("input", (e) => {
    const el = e.target.closest("[data-input]");
    if (el && INPUTS[el.dataset.input]) INPUTS[el.dataset.input](el, e);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && topSheet()) { closeSheet(topSheet()); return; }
    if ((e.key === "Enter" || e.key === " ") && e.target.matches && e.target.matches('[role="button"][data-act]')) { e.preventDefault(); e.target.click(); }
  });
  matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
    for (const t of TABS) { const r = $(`scr-${t}`); if (r) r.innerHTML = ""; }
    render();
  });
  const bar = document.getElementById("appbar");
  window.addEventListener("scroll", () => {
    const sb = document.querySelector(".screen:not([hidden]) .subbar");
    if (sb) sb.classList.toggle("stuck", sb.getBoundingClientRect().top <= bar.getBoundingClientRect().bottom + 1);
  }, { passive: true });
}

ACTIONS["banner-resume"] = (el) => act("resume", {}, el);
ACTIONS["banner-stay"] = (el) => act("stay", {}, el);
const cap = (s) => { const x = String(s || ""); return x.charAt(0).toUpperCase() + x.slice(1); };

/* ---------- boot ---------- */
installImages();
installEvents();
const first = (location.hash || "").slice(1) || (Q.get("tab") || "") || store.get("tab", "now");
const tvFirst = first === "tv" || Q.get("tv") === "1";
go(TABS.includes(first) ? first : "now", { initial: true });
if (tvFirst) openTV({ full: false });   // browsers only allow full screen after a press, so F or the button does that
render();
startStream({ state: applyState, conn });
setTimeout(() => loadTeams().then(() => render()), 1500);
checkImport();
conn(MOCK ? "mock" : "wait");
setInterval(() => { tick(); renderTV(); }, 1000);
window.addEventListener("hashchange", () => { const t = location.hash.slice(1); if (TABS.includes(t) && t !== app.tab) go(t); });
