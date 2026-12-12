/* Pulse — pop-in: a big play in another game while yours is in its finish, in a small player on the phone.
   The TV stays on your game. The clip plays here (muted until you tap it), on any tab.
   "Got it" = you saw it, so the TV won't replay it; "On TV" = replay it on the TV now; × = later. */

import { app, ACTIONS, attr, esc, arr, vibrate } from "./rz-core.js?v=56";
import { icon } from "./rz-ui.js?v=56";
import { act } from "./rz-api.js?v=56";

const seen = new Set();   // pop-ins already announced (buzz once)
let shown = null;         // id + video now in the box: the player isn't rebuilt while it plays

function box() {
  let el = document.getElementById("popin");
  if (!el) {
    el = document.createElement("aside");
    el.id = "popin";
    el.className = "popin";
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    document.body.appendChild(el);
  }
  return el;
}

const embed = (v) => `https://www.youtube-nocookie.com/embed/${encodeURIComponent(v)}?autoplay=1&mute=1&playsinline=1&rel=0&modestbranding=1`;

/** Called on every state update. */
export function updatePopin(S) {
  const list = arr(S && S.popins);
  const p = list[0];
  const el = box();
  if (!p) { el.classList.remove("on"); el.innerHTML = ""; shown = null; return; }
  const key = `${p.id}|${p.video || ""}`;
  if (!seen.has(p.id)) { seen.add(p.id); vibrate([30, 80, 30]); }
  if (shown === key && el.classList.contains("on")) {
    const more = el.querySelector(".popin-more");
    if (more) more.textContent = list.length > 1 ? `+${list.length - 1} more` : "";
    return;
  }
  shown = key;
  const media = p.video
    ? `<div class="popin-video"><iframe src="${attr(embed(p.video))}" title="${attr(p.title || p.label)}" allow="autoplay; encrypted-media; picture-in-picture" allowfullscreen></iframe></div>`
    : `<div class="popin-wait">${p.headshot ? `<img src="${attr(p.headshot)}" alt="">` : icon("replay")}<span>${p.state === "none" ? "No clip yet: it replays on the TV at the next break" : "Finding the clip…"}</span></div>`;
  el.innerHTML = `<div class="popin-head"><span class="popin-tag">${icon("zap", "ico--xs")}Big play · ${esc(p.matchup || "")}</span>
      <span class="popin-more">${list.length > 1 ? `+${list.length - 1} more` : ""}</span>
      <button class="popin-x" data-act="popin-close" data-id="${attr(p.id)}" aria-label="Close (it can still replay on the TV)">${icon("x")}</button></div>
    ${media}
    <div class="popin-text"><b>${esc(p.player || "")}${p.player ? " · " : ""}${esc(p.label)}</b>
      ${p.reason ? `<small class="q-why">${esc(p.reason)}</small>` : ""}
      ${p.why ? `<small>TV stays on your game: ${esc(p.why)}</small>` : ""}</div>
    <div class="popin-btns"><button class="btn btn--sm" data-act="popin-seen" data-id="${attr(p.id)}">${icon("check")}Got it</button>
      <button class="btn btn--sm" data-act="replay" data-gid="${attr(p.game_id)}" data-play="${attr(p.id)}">${icon("tv")}On TV</button></div>`;
  el.classList.add("on");
}

ACTIONS["popin-seen"] = (el) => { shown = null; act("popin_seen", { value: el.dataset.id }, el); };
ACTIONS["popin-close"] = (el) => { shown = null; act("popin_close", { value: el.dataset.id }, el); };
