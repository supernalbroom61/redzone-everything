/* RedZone Everything — "KC @ DAL just started. Add to Auto?"
   The brain lists games that just went live, that you'd likely want (your teams, fantasy players, bets),
   but that Auto won't switch to (S.suggest). Each shows as a card on Now with Add / Not now, and, if you
   allowed it, as a phone notification. Notifications only work while the page is open in the background
   (no push server), so the card is always there too. */

import { app, ACTIONS, hooks, attr, esc, arr, store, vibrate, MOCK } from "./rz-core.js?v=43";
import { icon, logo } from "./rz-ui.js?v=43";
import { toast } from "./rz-sheet.js?v=43";
import { api } from "./rz-api.js?v=43";

const told = new Set(store.get("rz-told", []) || []);
let reg = null;

export const alertsSupported = () => "Notification" in window && "serviceWorker" in navigator && window.isSecureContext;
export const alertsOn = () => alertsSupported() && Notification.permission === "granted" && store.get("rz-alerts", true) !== false;

async function worker() {
  if (reg || !alertsSupported()) return reg;
  try { reg = await navigator.serviceWorker.register(MOCK ? "./rz-sw.js" : "/static/rz-sw.js", { scope: MOCK ? "./" : "/static/" }); }
  catch (e) { reg = null; }
  return reg;
}

export async function enableAlerts() {
  if (!alertsSupported()) { toast("This browser can't show alerts. Add the page to your home screen, or open it in Chrome or Safari over https.", "warn"); return false; }
  const p = await Notification.requestPermission();
  if (p !== "granted") { toast("Alerts are blocked for this page in your browser settings", "warn"); return false; }
  store.set("rz-alerts", true);
  await worker();
  toast("Alerts on: you'll get one when a game you care about starts", "ok");
  hooks.renderScreen(app.tab);
  return true;
}
export function disableAlerts() { store.set("rz-alerts", false); toast("Alerts off", "ok"); hooks.renderScreen(app.tab); }
ACTIONS["alerts-on"] = () => enableAlerts();
ACTIONS["alerts-off"] = () => disableAlerts();

/** Called on every state update: alert once per suggested game. */
export async function notifyNew(S) {
  const list = arr(S && S.suggest).filter((x) => !told.has(x.game_id));
  if (!list.length) return;
  for (const x of list) told.add(x.game_id);
  store.set("rz-told", [...told].slice(-60));
  if (!alertsOn() || document.visibilityState === "visible") { vibrate([20, 60, 20]); return; }
  const r = await worker();
  for (const x of list) {
    const title = `${x.matchup} just started`, body = `${cap(x.why)}. Tap to add it to Auto.`;
    try {
      if (r) await r.showNotification(title, { body, tag: `rz-sg-${x.game_id}`, data: { url: "/#now" } });
      else new Notification(title, { body, tag: `rz-sg-${x.game_id}` });
    } catch (e) { /* the card on Now is still there */ }
  }
}
const cap = (s) => { const t = String(s || ""); return t.charAt(0).toUpperCase() + t.slice(1); };

/** The cards on Now. */
export function suggestCards(S) {
  const list = arr(S && S.suggest).filter((x) => !(app.ui.sgHidden || []).includes(x.game_id));
  if (!list.length) return "";
  const ask = alertsSupported() && Notification.permission === "default" && store.get("rz-alerts", true) !== false;
  return `<div class="sg-wrap" data-key="sg">${list.map((x) => `<div class="sg" data-key="sg:${attr(x.game_id)}">
      <span class="logo-pair">${logo(x.away, { size: 30 })}${logo(x.home, { size: 30 })}</span>
      <div class="grow"><div class="t1"><b>${esc(x.matchup)}</b> just started</div><div class="t2 muted">${esc(cap(x.why))}. Auto isn't switching to it.</div></div>
      <div class="sg-btns"><button class="btn btn--sm btn--primary" data-act="sg-add" data-gid="${attr(x.game_id)}">${icon("plus")}Add to Auto</button>
        <button class="btn btn--sm btn--ghost" data-act="sg-no" data-gid="${attr(x.game_id)}">Not now</button></div></div>`).join("")}
    ${ask ? `<button class="sg-alerts" data-act="alerts-on">${icon("bell")}Get these as phone alerts</button>` : ""}</div>`;
}
function hide(gid) { app.ui.sgHidden = [...(app.ui.sgHidden || []), gid]; hooks.renderScreen(app.tab); }
ACTIONS["sg-add"] = async (el) => {
  const gid = el.dataset.gid;
  hide(gid); vibrate(12);
  try { const r = await api("/api/action", { body: { action: "auto", game_id: gid, value: true } }); toast(r.message, "ok"); }
  catch (e) { toast(e.message, "error"); }
};
ACTIONS["sg-no"] = async (el) => {
  const gid = el.dataset.gid;
  hide(gid);
  try { await api("/api/action", { body: { action: "suggest_dismiss", game_id: gid } }); } catch (e) { /* hidden anyway */ }
};

if (alertsOn()) worker();
