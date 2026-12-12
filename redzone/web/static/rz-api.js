/* RedZone Everything — server API + live stream (SSE with backoff). ?mock=1 swaps in rz-mock.js. */

import { MOCK, vibrate } from "./rz-core.js?v=55";
import { toast } from "./rz-sheet.js?v=55";

let mock = null;
async function mockApi() {
  if (!mock) mock = await import("./rz-mock.js?v=55");
  return mock;
}

export async function api(path, { method, body } = {}) {
  if (MOCK) return (await mockApi()).mockApi(path, { method, body });
  const init = { method: method || (body !== undefined ? "POST" : "GET"), headers: {} };
  if (body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
  const r = await fetch(path, init);
  if (r.status === 401 && location.pathname === "/") { location.href = "/login"; throw new Error("Please sign in"); }
  let data = null;
  try { data = await r.json(); } catch { data = null; }
  if (!r.ok) {
    const msg = (data && (data.message || data.detail)) || `Server said ${r.status}`;
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return data;
}

/* ---------- taps: instant on the phone, sent once, confirmed by the brain ----------
   Every tap gets an id. The phone shows the result at once (optimistic), the brain answers with its new state,
   and a resend after a Wi-Fi blip carries the same id, so it's never done twice. While a tap is on its way,
   older pushed states don't undo what you just saw happen. */
const OPTIMISTIC = {
  pause: (S) => { S.mode.paused = true; S.mode.backed_off = null; S.mode.pending_switch = null; if (S.next && S.next.headsup) S.next = null; },
  resume: (S) => { S.mode.paused = false; S.mode.backed_off = null; S.mode.safe = false; S.mode.frozen_until = null; },
  lock: (S, x) => { S.mode.locked_game = x.game_id || (S.now && S.now.game_id); },
  unlock: (S) => { S.mode.locked_game = null; if (S.mode.state === "locked") S.mode.state = "watching"; },
  stay: (S) => { S.mode.pending_switch = null; if (S.next && S.next.headsup) S.next = null; },
  autopilot: (S) => { S.mode.focus_mode = "autopilot"; S.mode.focus_game = null; },
  skip: (S) => { if (S.now) S.now.switching = true; },
  back: (S) => { if (S.now) S.now.switching = true; },
  replay: (S) => { if (S.now) S.now.switching = true; },
  watch: (S, x) => goTo(S, x.game_id),
  focus: (S, x) => { goTo(S, x.game_id); S.mode.focus_game = x.game_id; S.mode.focus_mode = x.value || "focus"; },
};
function goTo(S, gid) {
  if (!gid) return;
  S.mode.pending_switch = null;
  if (S.now && S.now.game_id === gid) return;
  const g = (S.games || []).find((x) => x.id === gid);
  if (!g) { if (S.now) S.now.switching = true; return; }
  S.now = { ...g, game_id: gid, switching: true, kind: "live", replay: null, since: Date.now() / 1000, picked_by: "phone",
    where: (g.where && g.where.label) || "", reason: "You picked this game" };
  if (S.next && S.next.headsup) S.next = null;
}

const inflight = new Map();   // id -> {action, extra, at}
let serverS = null;           // the brain's latest state, before taps on their way are laid over it
let seen = { boot: "", rev: -1 };
const newId = () => `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;

/** Lay the taps still on their way over a state from the brain. Only mode/now/next are touched, so a shallow copy will do. */
function overlay(s) {
  if (!inflight.size || !s) return s;
  const S = { ...s, mode: { ...(s.mode || {}) }, now: s.now ? { ...s.now } : null, next: s.next ? { ...s.next } : null };
  const now = Date.now();
  for (const [id, c] of inflight) {
    if (now - c.at > 8000) { inflight.delete(id); continue; }   // never stuck on a tap the brain never answered
    const f = OPTIMISTIC[c.action];
    if (f) try { f(S, c.extra || {}); } catch { /* a patch never breaks the screen */ }
  }
  return S;
}

/** A state from the brain (stream, /api/state or a tap's answer). Older ones than what we have are dropped. */
function deliver(s, from = "") {
  if (!s || typeof s !== "object" || !handlers) return;
  const rev = Number(s.rev);
  if (s.boot && s.boot === seen.boot && Number.isFinite(rev) && rev < seen.rev) return;   // came in late: we're past it
  if (s.boot) seen = { boot: s.boot, rev: Number.isFinite(rev) ? rev : seen.rev };
  serverS = s;
  lastMsg = Date.now();
  handlers.state(overlay(s), from);
}
function redraw() { if (serverS && handlers) handlers.state(overlay(serverS), "local"); }

/** POST /api/action: shows the result at once, then the brain's answer; toast + haptic; marks the button busy. */
export async function act(action, extra = {}, btn = null, { quiet = false } = {}) {
  if (btn) btn.setAttribute("aria-busy", "true");
  const id = newId();
  if (OPTIMISTIC[action] && !MOCK) { inflight.set(id, { action, extra, at: Date.now() }); redraw(); }
  vibrate(12);
  try {
    let res = null;
    for (let tries = 0; ; tries++) {
      try { res = await api("/api/action", { body: { action, ...extra, id } }); break; }
      catch (e) {   // lost on the way (Wi-Fi blip, phone waking up): the same id again is safe
        if (tries >= 2 || !/fetch|network|load failed/i.test(String(e.message))) throw e;
        await new Promise((r) => setTimeout(r, 400 * (tries + 1)));
      }
    }
    inflight.delete(id);
    if (res && res.state) deliver(res.state, "tap"); else redraw();
    if (res && res.message && !quiet) toast(res.message, res.ok === false ? "warn" : "ok");
    return res;
  } catch (e) {
    inflight.delete(id);
    redraw();   // put back what the TV really shows
    toast(e.message || "That didn't work", "error");
    return null;
  } finally {
    if (btn) btn.removeAttribute("aria-busy");
  }
}

/* ---------- live stream ----------
   SSE with backoff. iPhone Safari can keep a stream "open" after the phone sleeps without delivering anything,
   so: the brain pings every 10 s, a stream quiet for 25 s is reopened, and coming back to the page always
   reopens it and fetches the state at once. */
let es = null, backoff = 1000, timer = null, handlers = null, lastMsg = 0;
const QUIET_MS = 25000;

export function startStream(h) {
  handlers = h;
  if (MOCK) { mockApi().then((m) => m.startMock({ ...h, state: (s) => h.state(s, "stream") })); return; }
  loadOnce();
  open();
  const wake = () => { if (document.hidden) return; handlers.conn("wait"); backoff = 1000; loadOnce(); open(); };
  document.addEventListener("visibilitychange", wake);
  window.addEventListener("pageshow", (e) => { if (e.persisted) wake(); });
  window.addEventListener("online", wake);
  setInterval(() => {
    if (document.hidden || !es) return;
    if (es.readyState === 1 && Date.now() - lastMsg > QUIET_MS) { handlers.conn("wait"); loadOnce(); open(); }
  }, 5000);
}

export async function loadOnce() {
  if (MOCK) return;
  try { const s = await api("/api/state"); deliver(s, "load"); } catch { /* stream will retry */ }
}

function open() {
  clearTimeout(timer);
  try { es && es.close(); } catch { /* closed */ }
  lastMsg = Date.now();
  es = new EventSource("/api/stream");
  es.addEventListener("open", () => { backoff = 1000; });
  es.addEventListener("state", (ev) => {
    try { deliver(JSON.parse(ev.data), "stream"); handlers.conn("live"); } catch (e) { console.warn("bad state", e); }
  });
  es.addEventListener("ping", (ev) => {
    lastMsg = Date.now();
    handlers.conn("live");
    try { const p = JSON.parse(ev.data); if (p.boot !== seen.boot || Number(p.rev) > seen.rev) loadOnce(); } catch { /* ignore */ }
  });
  es.addEventListener("toast", (ev) => {
    lastMsg = Date.now();
    try { const t = JSON.parse(ev.data); toast(t.text, t.level === "error" ? "error" : t.level === "warn" ? "warn" : "info"); } catch { /* ignore */ }
  });
  es.onerror = () => {
    handlers.conn("wait");
    try { es.close(); } catch { /* closed */ }
    timer = setTimeout(() => { loadOnce(); open(); }, backoff);
    backoff = Math.min(20000, Math.round(backoff * 1.8));
  };
}
