/* Pulse — YouTube TV channels: learn them all from the stick, what tonight's games need, grab every link at once from a computer,
   add a channel that isn't listed; and the phone remote (to pick the game inside Prime Video). */

import { app, ACTIONS, hooks, Q, attr, esc, arr, get, vibrate } from "./rz-core.js?v=56";
import { icon, sec } from "./rz-ui.js?v=56";
import { openSheet, sheetById, closeSheet, toast } from "./rz-sheet.js?v=56";
import { api } from "./rz-api.js?v=56";

const ui = app.ui;
const PRIME_KEYS = ["prime", "leaguepass", "monumental"];

export async function refreshChannels() {
  try { app.channels = await api("/api/channels"); } catch (e) { /* keep what we had */ }
  hooks.renderScreen("settings");
}

/* ------------------------------------------------------------------ the bookmarklet */
// Runs on tv.youtube.com (on a computer): collects every /watch/ link with the channel name near it,
// then opens Pulse with them. The guide's markup isn't documented, so it reads names loosely and Pulse
// matches them to channels (and shows you the matches before saving).
function grabberCode(origin) {
  const fn = `(()=>{const S=new Map();document.querySelectorAll('a[href*="/watch/"]').forEach(a=>{const m=(a.getAttribute('href')||'').match(/\\/watch\\/([A-Za-z0-9_-]{11})/);if(!m)return;const bits=[a.getAttribute('aria-label')||'',a.title||''];let e=a;for(let i=0;i<7&&e;i++){if(e.querySelectorAll){e.querySelectorAll('img[alt]').forEach(im=>bits.push(im.alt));}if(e!==a&&e.getAttribute&&e.getAttribute('aria-label'))bits.push(e.getAttribute('aria-label'));if(bits.join('').length>3&&i>1)break;e=e.parentElement}bits.push((a.innerText||'').slice(0,80));const t=bits.filter(Boolean).join(' · ').slice(0,280);if(!S.has(m[1]))S.set(m[1],t)});if(!S.size){alert('Pulse: no channel links here. Open tv.youtube.com, click LIVE, let the guide load, then click this again.');return}const d=[...S].map(([c,t])=>({c,t}));window.open('${origin}/?yttv='+encodeURIComponent(JSON.stringify(d))+'#settings','_blank')})()`;
  return "javascript:" + encodeURIComponent(fn).replace(/%3D/g, "=").replace(/%2C/g, ",").replace(/%3A/g, ":").replace(/%2F/g, "/");
}

/* ------------------------------------------------------------------ learn from the stick */
// One tap: Pulse walks YouTube TV's Live guide on the Fire TV stick and reads every channel's code itself.
// While it runs, the phone re-reads the progress every few seconds.
let learnTimer = null;
function pollLearn(running) {
  if (running && !learnTimer) learnTimer = setInterval(refreshChannels, 3000);
  if (!running && learnTimer) { clearInterval(learnTimer); learnTimer = null; }
}

function learnBlock(L) {
  pollLearn(!!L.running);
  if (!L.stick && !L.running) return "";
  const got = arr(L.learned);
  const last = L.last || {};
  if (L.running) {
    return `<div class="chan-learn" data-key="learn"><div class="chan-top"><span class="chan-ic on">${icon("wand")}</span>
      <span class="grow" style="min-width:0"><b style="display:block">Learning your channels on the TV…</b>
      <span class="chan-games">${esc(L.message || "")}${got.length ? ` · ${got.length} learned` : ""}</span></span>
      <button class="btn btn--sm btn--ghost" data-act="chan-learn-stop">Stop</button></div>
      <p class="chan-note">The TV flips through YouTube TV's channels for a few minutes. Auto waits until it's done.</p></div>`;
  }
  return `<div class="chan-learn" data-key="learn"><div class="chan-top"><span class="chan-ic">${icon("wand")}</span>
      <span class="grow" style="min-width:0"><b style="display:block">Learn my channels</b>
      <span class="chan-games">${last.at ? esc(last.message || "") : "Reads every channel from YouTube TV on your stick. No typing."}</span></span>
      <button class="btn btn--sm btn--primary" data-act="chan-learn">${last.at ? "Again" : "Start"}</button></div>
      <p class="chan-note">Takes a few minutes and the TV flips channels while it works, so start it when no one's watching.</p></div>`;
}

ACTIONS["chan-learn"] = async (el) => {
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/channels/learn", { body: {} });
    toast((r && r.message) || "Started", r && r.ok === false ? "warn" : "ok");
    await refreshChannels();
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};
ACTIONS["chan-learn-stop"] = async () => {
  try {
    const r = await api("/api/channels/learn", { body: { stop: true } });
    toast((r && r.message) || "Stopping", "ok");
    await refreshChannels();
  } catch (e) { toast(e.message, "error"); }
};

/* ------------------------------------------------------------------ settings card */
// A channel is linked by you (you pasted its link), or automatically: from the shared table other Pulse
// installs built, Pulse's built-in table, or a code Pulse saw working. Automatic ones can be wrong for your
// account, so they offer "Wrong channel? Fix", which is the same paste as linking by hand.
function row(c, opts = {}) {
  const open = ui.chanOpen === c.key;
  const games = arr(c.tonight);
  const auto = !!(c.code && c.auto);
  const status = !c.code ? "Needs link" : auto ? "Linked automatically" : "Linked";
  const btn = open ? "Cancel" : !c.code ? "Add link" : auto ? "Wrong channel? Fix" : "Change";
  return `<div class="chan" data-key="ch:${attr(c.key)}"><div class="chan-top"><span class="chan-ic ${c.code ? "on" : ""}">${icon("tv")}</span>
      <span class="grow" style="min-width:0"><b style="display:block">${esc(c.label || c.key)}</b>${games.length && opts.games ? `<span class="chan-games">${esc(games.join(" · "))}</span>` : ""}</span>
      <span class="chan-st ${c.code ? "chan-st--ok" : "chan-st--no"}">${c.code ? icon("check", "ico--xs") : ""}${status}</span>
      <button class="btn btn--sm ${c.code ? "btn--ghost" : "btn--primary"}" data-act="chan-open" data-key="${attr(c.key)}" aria-expanded="${open}">${btn}</button></div>
    ${open ? `${auto ? `<p class="chan-note">If the TV shows the wrong channel, paste the right link: yours always wins.</p>` : ""}<div class="chan-paste"><input class="input" data-chan="${attr(c.key)}" placeholder="Paste tv.youtube.com/watch/… link" autocomplete="off" autocapitalize="off" spellcheck="false" inputmode="url">
      <button class="btn btn--sm btn--primary" data-act="chan-save" data-key="${attr(c.key)}">Save</button></div>
      ${c.code && !auto ? `<button class="btn btn--sm btn--ghost" style="margin-top:8px" data-act="chan-remove" data-key="${attr(c.key)}">${icon("trash")}Remove ${c.custom ? "channel" : "link"}</button>` : ""}` : ""}</div>`;
}

export function channelsCard() {
  const C = app.channels || {};
  const chs = arr(C.channels);
  const linked = chs.filter((c) => c.code).length;
  const tonight = chs.filter((c) => arr(c.tonight).length).sort((a, b) => (a.code ? 1 : 0) - (b.code ? 1 : 0));
  const prime = C.prime || {};
  const other = Object.entries(C.other_tonight || {});
  const origin = location.origin;
  const showAll = !!ui.chanAll;

  const need = tonight.length || arr(prime.tonight).length || other.length ? `<div class="chan-group"><div class="overline">On today</div>
      <div class="chan-list">${tonight.map((c) => row(c, { games: true })).join("")}
      ${arr(prime.tonight).length ? `<div class="chan"><div class="chan-top"><span class="chan-ic on">${icon("play")}</span>
        <span class="grow" style="min-width:0"><b style="display:block">Prime Video</b><span class="chan-games">${esc(arr(prime.tonight).join(" · "))}</span></span>
        <button class="btn btn--sm btn--ghost" data-act="remote-open">${icon("grid")}Remote</button></div>
        <p class="chan-note">No link needed: Auto opens Prime, then pick the game once with the phone remote.</p></div>` : ""}
      ${other.map(([k, g]) => `<div class="chan"><div class="chan-top"><span class="chan-ic">${icon("tv")}</span><span class="grow" style="min-width:0"><b style="display:block">${esc(k.toUpperCase())}</b><span class="chan-games">${esc(arr(g).join(" · "))}</span></span>
        <button class="btn btn--sm" data-act="chan-add-named" data-name="${attr(k.toUpperCase())}">Add</button></div></div>`).join("")}</div></div>` : "";

  const grab = `<details class="chan-grab" ${ui.grabOpen ? "open" : ""} data-key="grab"><summary data-act="grab-toggle">${icon("wand")}<b>Get all your channels at once</b><span class="dim">on a computer</span></summary>
      <ol class="grab-steps">
        <li>On the <b>PC</b>, open this page (${esc(origin)}) and drag this button to the bookmarks bar:<br>
          <a class="btn btn--sm btn--primary grab-btn" href="${attr(grabberCode(origin))}" onclick="event.preventDefault();alert('Drag this button to your bookmarks bar, then click it on tv.youtube.com.')">${icon("link")}Pulse: grab channels</a></li>
        <li>Open <b>tv.youtube.com</b>, click <b>LIVE</b>, and scroll the guide to the bottom once.</li>
        <li>Click <b>Pulse: grab channels</b> in the bookmarks bar. Pulse opens with every channel it found. Check them and save.</li>
      </ol></details>`;

  const add = `<div class="chan-add" data-key="chan-add"><div class="overline">Add a channel that isn't listed</div>
      <div class="chan-add-in"><input id="chan-new-name" class="input" placeholder="Name, as the TV guide writes it (e.g. FanDuel SN SE)" value="${attr(ui.chanNewName || "")}" autocomplete="off" data-keep>
      <input id="chan-new-link" class="input" placeholder="Its tv.youtube.com/watch/… link" autocomplete="off" autocapitalize="off" spellcheck="false" inputmode="url" data-keep>
      <button class="btn btn--primary" data-act="chan-add">${icon("plus")}Add channel</button></div></div>`;

  const list = chs.filter((c) => !arr(c.tonight).length);
  const all = `<button class="btn btn--ghost btn--block" style="margin-top:10px" data-act="chan-all" aria-expanded="${showAll}">${icon(showAll ? "chevron-down" : "chevron-right")}${showAll ? "Hide" : "Show"} all channels (${linked} of ${chs.length} linked)</button>
      ${showAll ? `<div class="chan-list">${list.map((c) => row(c)).join("")}</div>` : ""}`;

  return `${sec("Channels", { key: "s-ch", aside: chs.length ? `${linked} linked` : "" })}<div class="card card-pad" data-key="channels">
    ${learnBlock(C.learn || {})}${need}
    <p class="chan-note" style="margin-top:12px">Most channels link themselves. Only add a link if one says <b>Needs link</b> or shows the wrong channel.</p>
    <div class="howto" style="margin-top:12px"><b>${icon("info", "ico--sm")}One channel by hand</b><ol><li>On the PC, open tv.youtube.com → Live.</li><li>Right-click the channel → Copy link.</li><li>Tap <b>Add link</b> next to it here and paste.</li></ol></div>
    ${all}${add}</div>`;
}

ACTIONS["chan-open"] = (el) => {
  ui.chanOpen = ui.chanOpen === el.dataset.key ? null : el.dataset.key;
  hooks.renderScreen("settings");
  if (ui.chanOpen) setTimeout(() => { const i = document.querySelector(`[data-chan="${CSS.escape(ui.chanOpen)}"]`); if (i) i.focus(); }, 30);
};
ACTIONS["chan-all"] = () => { ui.chanAll = !ui.chanAll; hooks.renderScreen("settings"); };
ACTIONS["grab-toggle"] = (el, e) => { e && e.preventDefault(); ui.grabOpen = !ui.grabOpen; hooks.renderScreen("settings"); };
ACTIONS["chan-save"] = async (el) => {
  const key = el.dataset.key;
  const inp = document.querySelector(`[data-chan="${CSS.escape(key)}"]`);
  const link = inp ? inp.value.trim() : "";
  if (!link) { toast("Paste the channel link first", "warn"); return; }
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/channels", { body: { channel: key, link } });
    toast((r && r.message) || "Saved", r && r.ok === false ? "warn" : "ok");
    if (!r || r.ok !== false) { ui.chanOpen = null; await refreshChannels(); hooks.render(); }
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};
ACTIONS["chan-remove"] = async (el) => {
  try {
    const r = await api("/api/channels/remove", { body: { channel: el.dataset.key } });
    toast((r && r.message) || "Removed", "ok");
    ui.chanOpen = null; await refreshChannels();
  } catch (e) { toast(e.message, "error"); }
};
ACTIONS["chan-add-named"] = (el) => {
  ui.chanNewName = el.dataset.name || "";
  hooks.renderScreen("settings");
  setTimeout(() => { const i = document.getElementById("chan-new-link"); if (i) { i.scrollIntoView({ block: "center" }); i.focus(); } }, 40);
};
ACTIONS["chan-add"] = async (el) => {
  const name = (document.getElementById("chan-new-name") || {}).value || "";
  const link = (document.getElementById("chan-new-link") || {}).value || "";
  if (!name.trim() || !link.trim()) { toast("Type the name and paste the link", "warn"); return; }
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/channels/custom", { body: { name, link } });
    toast((r && r.message) || "Saved", r && r.ok === false ? "warn" : "ok");
    if (r && r.ok !== false) { ui.chanNewName = ""; ["chan-new-name", "chan-new-link"].forEach((id) => { const i = document.getElementById(id); if (i) i.value = ""; }); await refreshChannels(); }
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};

/* ------------------------------------------------------------------ import (from the bookmarklet) */
let imported = null;
function importSheet() {
  if (!imported) return `<h3>Channels found</h3><p class="lead">Matching…</p>`;
  const f = arr(imported.found);
  const picked = imported.picked;
  return `<h3>${f.length ? `Found ${f.length} channel${f.length === 1 ? "" : "s"}` : "No channels matched"}</h3>
    <p class="lead">${f.length ? "Untick any that look wrong, then save." : "Pulse couldn't match the links to channel names. Add them one by one instead."}</p>
    <div class="pick-list" style="margin-top:14px">${f.map((c) => `<button class="pick pick--compact" data-act="imp-toggle" data-key="${attr(c.key)}" aria-pressed="${picked.has(c.key)}">
      <span class="pick-ic">${icon("tv")}</span><span class="grow"><span class="t1" style="display:block">${esc(c.label)}</span>
      <span class="t2" style="display:block">${c.had ? (c.had === c.code ? "Same as saved" : "Replaces the saved link") : "New"}</span></span><span class="tick">${icon("check")}</span></button>`).join("")}</div>
    ${arr(imported.missed).length ? `<p class="dim" style="font-size:12.5px;margin-top:12px">Not matched: ${esc(arr(imported.missed).slice(0, 12).join(" · "))}</p>` : ""}
    ${f.length ? `<button class="btn btn--primary btn--block" style="margin-top:16px" data-act="imp-save">${icon("check")}Save ${picked.size} channel${picked.size === 1 ? "" : "s"}</button>` : ""}`;
}
ACTIONS["imp-toggle"] = (el) => {
  const k = el.dataset.key;
  if (imported.picked.has(k)) imported.picked.delete(k); else imported.picked.add(k);
  const s = sheetById("import"); if (s) s.update();
};
ACTIONS["imp-save"] = async (el) => {
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/channels/import", { body: { items: imported.items, save: true, keys: [...imported.picked] } });
    toast((r && r.message) || "Saved", r && r.ok === false ? "warn" : "ok");
    closeSheet(sheetById("import"));
    await refreshChannels();
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};

export async function checkImport() {
  const raw = Q.get("yttv");
  if (!raw) return;
  const rest = new URLSearchParams(location.search); rest.delete("yttv");
  history.replaceState(null, "", `${location.pathname}${rest.toString() ? "?" + rest : ""}#settings`);
  let items = [];
  try { items = JSON.parse(raw).map((x) => ({ code: x.c, text: x.t })); } catch (e) { toast("Those links didn't come through. Try the bookmark again.", "warn"); return; }
  imported = null;
  openSheet({ id: "import", label: "Channels found", render: importSheet });
  try {
    const r = await api("/api/channels/import", { body: { items, save: false } });
    imported = { items, found: arr(r && r.found), missed: arr(r && r.missed), picked: new Set(arr(r && r.found).map((c) => c.key)) };
  } catch (e) { imported = { items, found: [], missed: [], picked: new Set() }; toast(e.message, "error"); }
  const s = sheetById("import"); if (s) s.update();
}

/* ------------------------------------------------------------------ remote */
function remoteSheet() {
  const b = (k, label, cls = "") => `<button class="rk ${cls}" data-act="remote-key" data-k="${k}" aria-label="${attr(label)}">${label}</button>`;
  return `<h3>Remote</h3><p class="lead">Use it to pick the game inside Prime Video, or get past a "Who's watching?" page.</p>
    <div class="rpad">
      ${b("up", icon("chevron-down"), "rk-up")}
      ${b("left", icon("chevron-right"), "rk-left")}${b("ok", "OK", "rk-ok")}${b("right", icon("chevron-right"), "rk-right")}
      ${b("down", icon("chevron-down"), "rk-down")}
    </div>
    <div class="rrow">${b("back", `${icon("back")}Back`)}${b("home", "Home")}${b("play", `${icon("play")}${icon("pause")}`)}</div>
    <div class="rrow">${b("voldown", `${icon("minus")}Vol`)}${b("mute", icon("mute"))}${b("volup", `${icon("plus")}Vol`)}</div>`;
}
export function openRemote() { openSheet({ id: "remote", label: "Remote", render: remoteSheet }); }
ACTIONS["remote-open"] = (el, e) => { e && e.stopPropagation(); openRemote(); };
ACTIONS["remote-key"] = async (el) => {
  vibrate(8);
  el.classList.add("rk--hit"); setTimeout(() => el.classList.remove("rk--hit"), 160);
  try {
    const r = await api("/api/remote", { body: { key: el.dataset.k } });
    if (r && r.ok === false) toast(r.message || "The TV didn't answer", "warn");
  } catch (e) { toast(e.message, "error"); }
};
