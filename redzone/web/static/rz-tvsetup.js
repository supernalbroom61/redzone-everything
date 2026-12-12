/* Pulse — set up the TV from the phone: pick the kind of TV, pair it, test switching, turn control on.
   Two routes: a Fire TV / Google TV stick with the Pulse app (type the code the TV shows), or a Samsung
   with no stick (find it on the Wi-Fi, Allow on the TV). Replaces the console tests for the usual case. */

import { app, ACTIONS, INPUTS, hooks, attr, esc, arr, get, vibrate } from "./rz-core.js?v=54";
import { icon } from "./rz-ui.js?v=54";
import { openSheet, sheetById, closeSheet, toast } from "./rz-sheet.js?v=54";
import { api, act } from "./rz-api.js?v=54";

const st = { step: "start", found: null, busy: "", msg: "", results: [], plan: [], i: 0, asked: false, fast: false,
  kind: "", stick: null, why: "", info: null, showGet: false, code: "" };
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

/** The stick's test: three channel changes, the way Auto does them (no Prime: a stick needs the game's link). */
function stickPlan() {
  const chs = arr(get(app.channels, "channels")).filter((c) => c.code);
  if (chs.length < 2) return [];
  return [{ target: `youtubetv:${chs[0].key}`, label: `YouTube TV on ${chs[0].label}` },
    { target: `youtubetv:${chs[1].key}`, label: `${chs[1].label} (changing while it's open)` },
    { target: `youtubetv:${chs[0].key}`, label: `Back to ${chs[0].label}` }];
}

const PERM_WORDS = { overlay: "Show over other apps (for highlights and to change channels)",
  accessibility: "Press buttons in the streaming apps", notifications: "See what's playing (and rewind replays to the exact second)" };
const stickTv = (S) => tvsOf(S).find((t) => t.kind === "agent" || t.kind === "relay");
const fmtCode = (v) => { const c = String(v || "").toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 8); return c.length > 4 ? `${c.slice(0, 4)}-${c.slice(4)}` : c; };

function pickBody() {
  return `<h3>Pick your TV</h3><p class="lead">What will Pulse change the channel on?</p>
    <div class="pick-list" style="margin-top:14px">
      <button class="pick" data-act="tvs-kind" data-k="stick"><span class="pick-ic">${icon("cast")}</span>
        <span class="grow"><span class="t1" style="display:block">Fire TV or Google TV stick <span class="tvs-best">Best</span></span>
        <span class="t2" style="display:block">Shows highlights over the game, like RedZone. Any TV with HDMI.</span></span>${icon("chevron-right")}</button>
      <button class="pick" data-act="tvs-kind" data-k="samsung"><span class="pick-ic">${icon("tv")}</span>
        <span class="grow"><span class="t1" style="display:block">Samsung smart TV, no stick</span>
        <span class="t2" style="display:block">Pulse changes the channel on the TV itself.</span></span>${icon("chevron-right")}</button>
    </div>`;
}

function getAppSteps() {
  const i = st.info || {};
  const where = i.pc ? `${i.pc}:${i.port || 8777}/tv` : `${location.host}/tv`;
  return `<ol class="slip-how" style="margin-top:10px">
      <li>On the stick, search for <b>Downloader</b> and install it (it's free).</li>
      <li>Open Downloader, type <b class="tvs-url">${esc(where)}</b> and press <b>Go</b>.${i.tv_app === false ? `<br><small class="muted">This computer doesn't have the TV app yet. Ask whoever sent you Pulse for the link and type that instead.</small>` : ""}</li>
      <li>If it asks, let Downloader install apps. Then press <b>Install</b>, then <b>Open</b>.</li>
    </ol>
    <p class="tvs-msg"><b>Fire TV won't let Downloader install?</b> Settings → My Fire TV → Developer options → Install unknown apps → Downloader → On.
      No Developer options? Settings → My Fire TV → About, then press the stick's name 7 times.</p>`;
}

function stickBody() {
  const S = app.S || {};
  const tv = stickTv(S);
  const rep = st.stick;
  const busy = st.busy ? `<div class="tvs-busy"><span class="wait-ring"></span><span>${esc(st.busy)}</span></div>` : "";
  const msg = st.msg ? `<p class="tvs-msg ${st.why ? "tvs-msg--warn" : ""}">${esc(st.msg)}</p>` : "";
  const chs = arr(get(app.channels, "channels")).filter((c) => c.code).length;
  const missing = rep ? arr(rep.missing_perms) : Object.keys(PERM_WORDS).filter((k) => tv && tv.perms && !tv.perms[k]).map((k) => ({ key: k, label: PERM_WORDS[k] }));
  const needApps = rep ? arr(rep.missing_apps) : [];
  const paired = !!tv;
  const ready = paired && (rep ? !missing.length && !needApps.length : !missing.length);
  const head = `<h3>Fire TV or Google TV stick</h3>
    ${paired ? `<div class="tvs-now ${tv.state === "connected" ? "ok" : ""}">${icon("cast")}<span class="grow"><b>${esc(tv.name || "Your stick")}${tv.state === "connected" ? " · connected" : " · not answering"}</b><small>${tv.state === "connected" ? "Pulse can change its channel" : "Is the TV on? Open the Pulse app on it once."}</small></span></div>` : ""}
    <div class="tvs-steps">
      <div class="tvs-step ${paired ? "done" : ""}"><i>1</i><div class="grow"><b>Put Pulse on the stick</b><small>${paired ? "Done." : `Already there? Go to step 2. <a href="#" data-act="tvs-get">${st.showGet ? "Hide how" : "Show me how"}</a>`}</small></div></div>
      <div class="tvs-step ${paired ? "done" : ""}"><i>2</i><div class="grow"><b>Type the code from the TV</b><small>${paired ? "Done." : "Open Pulse on the TV. It shows a big code."}</small></div></div>
      <div class="tvs-step ${ready ? "done" : ""}"><i>3</i><div class="grow"><b>Let Pulse work on the TV</b><small>${ready ? "Done." : "A few switches on the TV. We'll show you."}</small></div></div>
      <div class="tvs-step ${chs >= 2 ? "done" : ""}"><i>4</i><div class="grow"><b>Link YouTube TV channels</b><small>${chs ? `${chs} linked.` : "None yet."} Setup → Channels.</small></div></div>
      <div class="tvs-step"><i>5</i><div class="grow"><b>Test: 3 switches</b><small>About a minute. You answer yes or no.</small></div></div>
    </div>`;
  const back = `<button class="btn btn--ghost btn--block" style="margin-top:10px" data-act="tvs-kind" data-k="">Pick a different TV</button>`;

  if (st.info && st.info.home === false && !paired) {
    return `${head}<p class="tvs-msg">Open Pulse on the TV and choose <b>Sign in</b>. Then type the code it shows here:</p>
      <a class="btn btn--primary btn--block" href="/link">${icon("link")}Link your TV</a>${back}`;
  }
  if (!paired) {
    return `${head}${st.showGet ? getAppSteps() : ""}
      <label class="overline" for="tvs-code" style="display:block;margin:16px 0 6px">Code on the TV</label>
      <div class="tvs-manual"><input id="tvs-code" class="input tvs-code" data-input="tvs-code" placeholder="ABCD-EFGH" maxlength="9" autocomplete="off" autocapitalize="characters" spellcheck="false" value="${attr(st.code)}" data-keep>
        <button class="btn btn--primary" data-act="tvs-stick-pair" ${st.busy ? "disabled" : ""}>Connect</button></div>
      ${busy}${msg}
      ${st.why === "none" ? `<p class="tvs-msg">Just installed it? Give it 10 seconds, then press Connect again.</p>` : ""}
      ${back}`;
  }
  if (!ready) {
    const fire = rep ? rep.fire_tv : /fire/i.test((tv && tv.os) || "");
    return `${head}${busy}${msg}
      ${needApps.length ? `<div class="tvs-done tvs-done--warn"><b>Install ${esc(needApps.join(" and "))} on the stick</b><span>From the stick's app store. Then press Check again.</span></div>` : ""}
      ${missing.length ? `<div class="tvs-done tvs-done--warn"><b>Turn these on</b><span>${missing.map((m) => esc(m.label)).join("<br>")}</span>
        <span>On the TV, open Pulse and press the button for each one, then come back here.</span></div>` : ""}
      ${missing.length && fire ? `<button class="btn btn--block" data-act="tvs-grant" ${st.busy ? "disabled" : ""}>${icon("wand")}Let this computer turn them on</button>
        <p class="tvs-msg">Fire TV has no screen for some of them. For this button, first turn on <b>ADB debugging</b>: Settings → My Fire TV → Developer options. The TV then asks once: choose <b>Allow</b>.</p>` : ""}
      <button class="btn btn--primary btn--block" style="margin-top:10px" data-act="tvs-check" ${st.busy ? "disabled" : ""}>${icon("replay")}Check again</button>${back}`;
  }
  const plan3 = stickPlan();
  return `${head}${busy}${msg}
    ${plan3.length ? `<button class="btn btn--primary btn--block" style="margin-top:12px" data-act="tvs-test">${icon("play")}Test: 3 switches</button>`
      : `<div class="tvs-done tvs-done--warn"><b>Link two YouTube TV channels first</b><span>Close this, open Setup → Channels, and link two channels that are on today. Then come back for the test.</span></div>`}
    <button class="btn btn--ghost btn--block" style="margin-top:10px" data-act="tvs-check">Check the stick again</button>${back}`;
}

function body() {
  if (st.step === "pick") return pickBody();
  if (st.step === "stick") return stickBody();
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
          ${st.kind !== "stick" && fastPlan().length ? `<button class="btn btn--block" style="margin-top:8px" data-act="tvs-fast">${icon("zap")}Try faster switching (1 min)</button>` : ""}`
        : `<div class="tvs-done tvs-done--warn"><b>Some switches didn't land.</b><span>Check that channel's link in Setup → Channels and try again. Still stuck? Take a photo of this and send it to whoever sent you Pulse.</span></div>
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
      <button class="btn btn--sm" data-act="tvs-pair-ip">Pair</button></div>
    <button class="btn btn--ghost btn--block" style="margin-top:12px" data-act="tvs-kind" data-k="">Pick a different TV</button>`;
}

const home = () => (st.kind === "stick" ? "stick" : st.kind === "samsung" ? "start" : "pick");

export async function openTvSetup(kind) {
  const tvs = tvsOf(app.S || {});
  const main = tvs.find((t) => t.in_use) || tvs[0];
  st.kind = kind === "pick" ? "" : kind || (main ? (main.kind === "samsung" ? "samsung" : main.kind === "agent" || main.kind === "relay" ? "stick" : "") : "");
  st.step = home(); st.msg = ""; st.busy = ""; st.why = ""; st.stick = null;
  openSheet({ id: "tvsetup", label: "Your TV", render: body });
  const jobs = [api("/api/tv").then((r) => { st.info = r; }).catch(() => {})];
  if (!app.channels) jobs.push(api("/api/channels").then((r) => { app.channels = r; }).catch(() => { /* steps just show none */ }));
  await Promise.all(jobs);
  upd();
}
ACTIONS["tvs-open"] = (el, e) => { e && e.stopPropagation(); openTvSetup(el && el.dataset && el.dataset.k); };
ACTIONS["tvs-back"] = () => { st.step = home(); st.msg = ""; st.fast = false; upd(); };
ACTIONS["tvs-kind"] = (el, e) => {
  e && e.preventDefault();
  st.kind = el.dataset.k || ""; st.step = home(); st.msg = ""; st.why = ""; st.busy = "";
  if (st.kind === "stick" && !stickTv(app.S || {})) st.showGet = true;
  upd();
};
ACTIONS["tvs-get"] = (el, e) => { e && e.preventDefault(); st.showGet = !st.showGet; upd(); };
INPUTS["tvs-code"] = (el) => {
  const v = fmtCode(el.value);
  if (v !== el.value) el.value = v;
  st.code = v;
};
ACTIONS["tvs-stick-pair"] = async () => {
  const code = fmtCode(((document.getElementById("tvs-code") || {}).value || st.code));
  st.code = code;
  if (code.replace("-", "").length !== 8) { st.why = "code"; st.msg = "The code on the TV has 8 letters and numbers. Type all of them."; upd(); return; }
  st.busy = "Looking for the stick on your Wi-Fi (about 10 seconds)…"; st.msg = ""; st.why = ""; upd();
  try {
    const r = await api("/api/tv/stick/pair", { body: { code, ip: st.at || undefined } });
    if (r && r.ok) {
      vibrate(20); toast(r.message || "Connected", "ok");
      st.stick = r; st.code = ""; st.showGet = false; st.at = "";
      st.msg = arr(r.missing_perms).length || arr(r.missing_apps).length ? "Connected. A couple of things to turn on, then you're set." : "Connected. Look at the TV: it says Pulse is connected.";
      try { const t = await api("/api/tv"); st.info = t; if (app.S && app.S.health && Array.isArray(t.tvs)) app.S.health.sticks = t.tvs; } catch (e) { /* the live update brings it */ }
    } else { st.why = (r && r.why) || "none"; st.msg = (r && r.message) || "That didn't work. Try again."; }
  } catch (e) { st.why = "none"; st.msg = e.message; }
  st.busy = ""; upd(); hooks.render();
};
async function stickCall(path, busy) {
  st.busy = busy; st.msg = ""; st.why = ""; upd();
  try {
    const r = await api(path, { body: {} });
    if (r && "missing_perms" in r) st.stick = r;
    st.msg = (r && r.message) || (r && r.ok && !arr(r.missing_perms).length && !arr(r.missing_apps).length ? "All set on the stick." : "");
    if (r && r.ok === false) st.why = "warn";
  } catch (e) { st.msg = e.message; st.why = "warn"; }
  st.busy = ""; upd(); hooks.render();
}
ACTIONS["tvs-check"] = () => stickCall("/api/tv/stick/check", "Asking the stick…");
ACTIONS["tvs-grant"] = () => stickCall("/api/tv/stick/grant", "Turning them on from this computer. If the TV asks, choose Allow…");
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
  const stick = st.kind === "stick";
  st.plan = stick ? stickPlan() : plan(); st.i = 0; st.results = []; st.asked = false; st.msg = ""; st.why = ""; st.step = "test";
  if (stick && !st.plan.length) { st.step = "stick"; st.msg = "Link two YouTube TV channels first (Setup → Channels)."; st.why = "warn"; }
  else if (st.plan.length < 2) st.msg = "Link at least one YouTube TV channel first (Setup → Channels) to test channel changes.";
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
    <button class="btn ${tvs.length ? "" : "btn--primary"} btn--block" style="margin-top:14px" data-act="tvs-open" data-k="pick">${icon("plus")}${tvs.length ? "Add another TV" : "Connect a TV"}</button>`;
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

/* The QR code on the TV opens  http://<computer>:8777/?stick=<code> : straight to the stick setup, code filled in. */
{
  const q = new URLSearchParams(location.search);
  const code = fmtCode(q.get("stick") || "");
  if (code.replace("-", "").length === 8) {
    const at = q.get("at") || "";
    st.at = /^\d{1,3}(\.\d{1,3}){3}$/.test(at) ? at : "";
    q.delete("stick"); q.delete("at");
    history.replaceState(null, "", `${location.pathname}${q.toString() ? `?${q}` : ""}#settings`);
    setTimeout(async () => {
      await openTvSetup("stick");
      st.code = code; st.showGet = false; upd();
      ACTIONS["tvs-stick-pair"]();
    }, 400);
  }
}
