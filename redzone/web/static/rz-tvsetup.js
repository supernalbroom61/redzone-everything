/* Pulse — set up the TV from the phone: find it, pair it, test switching, turn control on.
   Replaces the samsung-*.bat console tests for the usual case. */

import { app, ACTIONS, hooks, attr, esc, arr, get, vibrate } from "./rz-core.js?v=46";
import { icon } from "./rz-ui.js?v=46";
import { openSheet, sheetById, closeSheet, toast } from "./rz-sheet.js?v=46";
import { api, act } from "./rz-api.js?v=46";

const st = { step: "start", found: null, busy: "", msg: "", results: [], plan: [], i: 0, asked: false, fast: false };
const upd = () => { const s = sheetById("tvsetup"); if (s) s.update(); };

export function tvsOf(S) { return arr(get(S, "health.sticks")); }
export function tvLine(S) {
  const tvs = tvsOf(S);
  if (!tvs.length) return { ok: false, text: "No TV set up yet" };
  const t = tvs[0];
  return { ok: t.state === "connected", text: `${t.name}${t.state === "connected" ? " · connected" : t.state === "unauthorized" ? " · needs Allow on the TV" : " · not answering"}` };
}

function plan() {
  const chs = arr(get(app.channels, "channels")).filter((c) => c.code);
  const steps = [];
  if (chs[0]) steps.push({ target: `youtubetv:${chs[0].key}`, label: `YouTube TV on ${chs[0].label}` });
  if (chs[1]) steps.push({ target: `youtubetv:${chs[1].key}`, label: `YouTube TV on ${chs[1].label} (switching while it's open)` });
  steps.push({ target: "prime:prime", label: "Prime Video" });
  if (chs[0]) steps.push({ target: `youtubetv:${chs[0].key}`, label: `Back to YouTube TV on ${chs[0].label}` });
  return steps;
}

function fastPlan() {
  const chs = arr(get(app.channels, "channels")).filter((c) => c.code);
  if (!chs[0]) return [];
  const ch = chs[0];
  return [{ target: `youtubetv:${ch.key}`, label: `YouTube TV on ${ch.label}`, resume: true },
    { target: "prime:prime", label: "Prime Video (YouTube TV stays open behind it)", resume: true },
    { target: `youtubetv:${ch.key}`, label: `Back to YouTube TV on ${ch.label}`, resume: true, fast: true,
      ask: `Is the TV back on ${ch.label}, playing live (not paused, not behind)?` }];
}

function body() {
  const S = app.S || {};
  const tvs = tvsOf(S);
  const line = tvLine(S);
  const busy = st.busy ? `<div class="tvs-busy"><span class="wait-ring"></span><span>${esc(st.busy)}</span></div>` : "";
  const msg = st.msg ? `<p class="tvs-msg">${esc(st.msg)}</p>` : "";

  if (st.step === "test") {
    const cur = st.plan[st.i];
    const done = st.results.map((r) => `<div class="tvs-res">${r.ok ? "✅" : "❌"} <span class="grow">${esc(r.label)}</span><small>${r.took}s</small></div>`).join("");
    const finished = st.i >= st.plan.length;
    const allOk = finished && st.results.every((r) => r.ok);
    if (st.fast && finished) {
      const last = st.results[st.results.length - 1] || {};
      const good = allOk && last.resumed;
      return `<h3>Faster switching</h3><div class="tvs-results">${done}</div>${msg}
        ${good ? `<div class="tvs-done">${icon("zap")}<b>Quick switching is on.</b><span>Going back to a game that's still open now takes about ${esc(last.took)} seconds instead of 15–20. Highlights come back to the game the same way.</span></div>`
          : `<div class="tvs-done tvs-done--warn"><b>Quick switching stays off.</b><span>${last.ok && !last.resumed ? "The TV had closed YouTube TV behind Prime, so it started fresh." : "Every switch will start the app fresh, as before."}</span></div>`}
        <button class="btn btn--block" data-act="tvs-back">Done</button>`;
    }
    return `<h3>${st.fast ? "Faster switching" : "Test switching"}</h3><p class="lead">${st.fast ? "Keeps YouTube TV open behind Prime, then brings it straight back. If your TV allows it, going back takes seconds." : "Pulse changes the TV the way Auto does. Watch the TV and answer each one. A YouTube TV change takes about 15 seconds."}</p>
      <div class="tvs-results">${done}</div>${busy}${msg}
      ${!finished && !st.busy && st.asked ? `<div class="tvs-ask"><b>${cur.ask ? esc(cur.ask) : `Is the TV showing ${esc(cur.label.replace(/ \(.*\)$/, "").replace(/^Back to /, ""))}?`}</b>
        <div class="tvs-yn"><button class="btn btn--good" data-act="tvs-answer" data-v="1">${icon("check")}Yes</button><button class="btn" data-act="tvs-answer" data-v="0">${icon("x")}No</button></div></div>` : ""}
      ${!finished && !st.busy && !st.asked ? `<button class="btn btn--primary btn--block" data-act="tvs-next">${icon("play")}${st.i ? "Next" : "Start"}: ${esc(cur.label)}</button>` : ""}
      ${finished ? (allOk ? `<div class="tvs-done">${icon("check")}<b>Everything switched.</b><span>Turn on TV control and Auto takes it from here.</span></div>
          <button class="btn btn--primary btn--block" data-act="tvs-live">${icon("power")}Turn on TV control</button>
          ${fastPlan().length ? `<button class="btn btn--block" style="margin-top:8px" data-act="tvs-fast">${icon("zap")}Try faster switching (1 min)</button>` : ""}`
        : `<div class="tvs-done tvs-done--warn"><b>Some switches didn't land.</b><span>Check that channel's link in Settings → Channels and try again, or send Claude the results.</span></div>
          <button class="btn btn--block" data-act="tvs-test">${icon("replay")}Test again</button>`) : ""}
      <button class="btn btn--ghost btn--block" style="margin-top:10px" data-act="tvs-back">Back</button>`;
  }

  const found = st.found === null ? "" : st.found.length ? `<div class="pick-list" style="margin-top:12px">${st.found.map((t) => `<div class="tvs-tv"><span class="pick-ic">${icon("tv")}</span>
      <span class="grow"><b>${esc(t.name)}</b><small>${esc(t.model)} · ${esc(t.ip)}${t.power && t.power !== "on" ? " · " + esc(t.power) : ""}</small></span>
      <button class="btn btn--sm ${t.paired ? "btn--ghost" : "btn--primary"}" data-act="tvs-pair" data-ip="${attr(t.ip)}">${t.paired ? "Pair again" : "Pair"}</button></div>`).join("")}</div>`
    : `<p class="tvs-msg">No Samsung TV answered. Turn the TV on (not standby), check it's on the same Wi-Fi as the PC, and search again.</p>`;
  const chs = arr(get(app.channels, "channels")).filter((c) => c.code).length;
  return `<h3>Your TV</h3>
    <div class="tvs-now ${line.ok ? "ok" : ""}">${icon("tv")}<span class="grow"><b>${esc(line.text)}</b>${tvs.length ? `<small>${esc(tvs[0].host)}</small>` : ""}</span></div>
    <div class="tvs-steps">
      <div class="tvs-step ${tvs.length ? "done" : ""}"><i>1</i><div class="grow"><b>Find and pair the TV</b><small>Turn the TV on first. When it asks, choose <b>Allow</b> on the TV.</small></div></div>
      <div class="tvs-step ${chs >= 1 ? "done" : ""}"><i>2</i><div class="grow"><b>Link YouTube TV channels</b><small>${chs ? `${chs} linked.` : "None yet."} Settings → Channels.</small></div></div>
      <div class="tvs-step"><i>3</i><div class="grow"><b>Test switching</b><small>About 2 minutes. You answer yes or no.</small></div></div>
    </div>
    ${busy}${msg}
    <div class="tvs-btns">
      <button class="btn ${tvs.length ? "" : "btn--primary"}" data-act="tvs-find" ${st.busy ? "disabled" : ""}>${icon("search")}Find my TV</button>
      <button class="btn ${tvs.length ? "btn--primary" : ""}" data-act="tvs-test" ${!tvs.length || st.busy ? "disabled" : ""}>${icon("play")}Test switching</button>
    </div>${found}
    <div class="tvs-manual"><input id="tvs-ip" class="input" placeholder="Or type the TV's IP address (e.g. 192.168.1.50)" inputmode="decimal" autocomplete="off" data-keep>
      <button class="btn btn--sm" data-act="tvs-pair-ip">Pair</button></div>`;
}

export async function openTvSetup() {
  st.step = "start"; st.msg = ""; st.busy = "";
  openSheet({ id: "tvsetup", label: "Your TV", render: body });
  if (!app.channels) { try { app.channels = await api("/api/channels"); } catch (e) { /* step 2 just shows none */ } upd(); }
}
ACTIONS["tvs-open"] = (el, e) => { e && e.stopPropagation(); openTvSetup(); };
ACTIONS["tvs-back"] = () => { st.step = "start"; st.msg = ""; st.fast = false; upd(); };
ACTIONS["tvs-find"] = async () => {
  st.busy = "Looking for the TV on your Wi-Fi (about 15 seconds)…"; st.msg = ""; st.found = null; upd();
  try {
    const r = await api("/api/tv/find", { body: {} });
    st.found = arr(r && r.found);
    if (st.found.length === 1 && !st.found[0].paired) { st.busy = ""; return ACTIONS["tvs-pair"]({ dataset: { ip: st.found[0].ip } }); }
  } catch (e) { st.msg = e.message; }
  st.busy = ""; upd();
};
async function pair(ip) {
  st.busy = "Look at the TV and choose Allow (waiting up to 45 seconds)…"; st.msg = ""; upd();
  try {
    const r = await api("/api/tv/pair", { body: { ip } });
    st.msg = (r && r.message) || "";
    if (r && r.ok) { vibrate(20); toast(r.message, "ok"); st.found = null; }
  } catch (e) { st.msg = e.message; }
  st.busy = ""; upd(); hooks.render();
}
ACTIONS["tvs-pair"] = (el) => pair(el.dataset.ip);
ACTIONS["tvs-pair-ip"] = () => {
  const ip = ((document.getElementById("tvs-ip") || {}).value || "").trim();
  if (!/^\d{1,3}(\.\d{1,3}){3}$/.test(ip)) { toast("Type the TV's IP address, like 192.168.1.50", "warn"); return; }
  pair(ip);
};
ACTIONS["tvs-fast"] = () => {
  st.plan = fastPlan(); st.i = 0; st.results = []; st.asked = false; st.msg = ""; st.step = "test"; st.fast = true;
  upd();
};
ACTIONS["tvs-test"] = () => {
  st.fast = false;
  st.plan = plan(); st.i = 0; st.results = []; st.asked = false; st.msg = ""; st.step = "test";
  if (st.plan.length < 2) st.msg = "Link at least one YouTube TV channel first (Settings → Channels) to test channel changes.";
  upd();
};
ACTIONS["tvs-next"] = async () => {
  const cur = st.plan[st.i];
  st.busy = `Switching to ${cur.label}…`; st.msg = ""; upd();
  try {
    const r = await api("/api/tv/test", { body: { target: cur.target, resume: !!cur.resume } });
    cur.took = r && r.took || 0;
    cur.resumed = !!(r && r.resumed);
    if (r && r.ok === false) { st.results.push({ label: cur.label, ok: false, took: cur.took }); st.i++; st.msg = r.message || ""; }
    else st.asked = true;
  } catch (e) { st.msg = e.message; }
  st.busy = ""; upd();
};
ACTIONS["tvs-answer"] = (el) => {
  const cur = st.plan[st.i];
  st.results.push({ label: cur.label, ok: el.dataset.v === "1", took: cur.took || 0, resumed: cur.resumed });
  st.i++; st.asked = false; vibrate(10);
  if (st.fast && st.i >= st.plan.length) {
    const last = st.results[st.results.length - 1];
    const on = st.results.every((r) => r.ok) && !!last.resumed;
    api("/api/tv/resume", { body: { on } }).catch(() => {});
  }
  upd();
};
ACTIONS["tvs-live"] = async (el) => {
  await act("dry_run", { value: false }, el);
  toast("TV control is on. Auto will change channels by itself.", "ok");
  const s = sheetById("tvsetup"); if (s) s.close();
};

/* ---------- cast button: which TV Pulse drives (like YouTube TV's cast list) ---------- */
function castSheet() {
  const S = app.S || {};
  const tvs = tvsOf(S);
  const word = (t) => t.state === "connected" ? "Connected" : t.state === "unauthorized" ? "Press Allow on the TV" : "Not answering: is it on?";
  const rows = tvs.map((t) => `<button class="pick" data-act="cast-use" data-host="${attr(t.host)}" aria-pressed="${!!t.in_use}">
      <span class="pick-ic">${icon("tv")}</span>
      <span class="grow"><span class="t1" style="display:block">${esc(t.name || t.host)}</span>
        <span class="t2" style="display:block"><i class="hdot ${t.state === "connected" ? "hdot--g" : t.state === "unauthorized" ? "hdot--y" : "hdot--r"}"></i> ${esc(t.in_use ? `In use · ${word(t)}` : word(t))}</span></span>
      <span class="tick">${icon("check")}</span></button>`).join("");
  return `<h3>Which TV?</h3>
    <p class="lead">${tvs.length ? "Pulse changes the channel on the TV you pick here." : "Pulse finds the TVs on your Wi-Fi. It takes about 3 minutes the first time."}</p>
    ${tvs.length ? `<div class="pick-list" style="margin-top:14px">${rows}</div>` : ""}
    <button class="btn ${tvs.length ? "" : "btn--primary"} btn--block" style="margin-top:14px" data-act="tvs-open">${icon("plus")}${tvs.length ? "Add another TV" : "Connect a TV"}</button>`;
}
ACTIONS["open-cast"] = () => openSheet({ id: "cast", live: true, label: "Which TV", render: castSheet });
ACTIONS["cast-use"] = async (el) => {
  if (el.getAttribute("aria-pressed") === "true") return;
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/tv/use", { body: { host: el.dataset.host } });
    vibrate(15);
    toast((r && r.message) || "Done", r && r.ok !== false ? "ok" : "warn");
    if (r && r.ok !== false && app.S && app.S.health && Array.isArray(r.tvs)) app.S.health.sticks = r.tvs;
    if (r && r.ok !== false) { hooks.render(); const s = sheetById("cast"); if (s) closeSheet(s); }
  } catch (e) { toast(e.message || "That didn't work", "warn"); }
  finally { el.removeAttribute("aria-busy"); }
};
