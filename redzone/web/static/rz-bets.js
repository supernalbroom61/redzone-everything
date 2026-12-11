/* RedZone Everything — Bets: sweat meters, add-bet flow (sheet), delete with confirm. */

import { app, ACTIONS, INPUTS, CHANGES, hooks, attr, esc, num, get, arr, games, gameById, status, pairInks, fmtStart, vibrate } from "./rz-core.js?v=51";
import { patch } from "./rz-dom.js?v=51";
import { icon, logo, empty, sec, seg, screenHead, meter, odo } from "./rz-ui.js?v=51";
import { fantasyCard } from "./rz-cards.js?v=51";
import { openSheet, closeSheet, sheetById, confirmSheet, toast } from "./rz-sheet.js?v=51";
import { api } from "./rz-api.js?v=51";

const ui = app.ui;
ui.bet = ui.bet || { game: null, kind: "spread", team: null, line: "", side: "over", note: "" };

const sweatWord = (s, live) => (!live ? "Not live" : s >= 0.75 ? "On the edge" : s >= 0.5 ? "Sweating" : s >= 0.25 ? "Getting tense" : s > 0 ? "Calm" : "Decided");
export function describeBet(b) {
  if (b.kind === "spread") return `${b.team || "—"} ${num(b.line) > 0 ? "+" : ""}${b.line ?? "—"}`;
  if (b.kind === "moneyline") return `${b.team || "—"} ML`;
  if (b.kind === "total") return `${b.side === "under" ? "Under" : "Over"} ${b.line ?? "—"}`;
  return b.note || "Prop";
}

export function renderBets(root) {
  const S = app.S;
  const bets = arr(S && S.bets);
  const sweating = bets.filter((b) => num(b.sweat) >= 0.5).length;
  const live = bets.filter((b) => get(gameById(b.game_id), "phase") === "live").length;
  const tiles = `<div class="stat-tiles" data-key="tiles">
    <div class="stile"><b>${odo(bets.length)}</b><span>Active</span></div>
    <div class="stile ${live ? "stile--good" : ""}"><b>${odo(live)}</b><span>Live now</span></div>
    <div class="stile ${sweating ? "stile--hot" : ""}"><b>${odo(sweating)}</b><span>Sweating</span></div></div>`;
  const slips = arr(S && S.slips);
  const inSlip = new Set(slips.flatMap((x) => arr(x.legs).map(String)));
  const singles = bets.filter((b) => !inSlip.has(String(b.id)));
  const list = !S ? `<div class="skel skel--card"></div>`
    : bets.length ? `<div class="list" data-key="bets" data-flip>${slips.map((x) => slipCard(x, bets)).join("")}${singles.map(betCard).join("")}</div>`
      : `<div class="card" data-key="bets-empty">${empty("ticket", "No bets yet", "Add one and autopilot gives that game a big boost while it's close.", "", "", "bets")}</div>`;
  const fan = S && S.fantasy ? `${sec("Fantasy", { key: "sec-fan" })}${fantasyCard(S.fantasy)}` : "";
  const fol = (S && S.bet_follow) || "helps";
  const follow = `<div class="card set" data-key="bet-follow" style="margin-top:12px"><div class="set-r set-r--col"><div class="t1">In games you bet on, switch the TV for</div>
    ${seg([["helps", "Plays that help my bet"], ["big", "Every big play"], ["off", "Neither"]].map(([v, l]) => ({ v, html: esc(l) })), fol, { act: "bet-follow", label: "In games you bet on, switch the TV for" })}
    <div class="t2">${fol === "helps" ? "Your side scoring or taking the ball away, any score for an over, a stop for an under, your prop player's plays." : fol === "big" ? "Every score, turnover and big gain in those games, whichever way it goes." : "Bet games still rank higher, but Pulse won't jump to them for single plays."}</div></div></div>`;
  patch(root, `${screenHead("Bets", "Money on the line jumps the queue")}${tiles}${follow}${sec("Your bets", { n: bets.length || "", key: "sec-bets" })}${list}
    <div class="bet-add" data-key="add"><button class="btn btn--primary btn--lg" data-act="slip-open">${icon("camera")}Scan a bet slip</button>
    <button class="btn btn--lg" data-act="add-bet">${icon("plus")}Type it in</button></div>${fan}`);
}

function betCard(b) {
  const g = gameById(b.game_id);
  const label = String(b.label || "").replace(/^your bet:\s*/i, "");
  const [line, ...rest] = label.split(/\s+·\s+/);
  const t = g && b.team ? (get(g, "home.abbr") === b.team ? g.home : get(g, "away.abbr") === b.team ? g.away : null) : null;
  const [ai, hi] = g ? pairInks(g.away, g.home) : ["var(--bet)", "var(--bet)"];
  const tink = t ? (t === g.home ? hi : ai) : "var(--bet)";
  const sw = Math.max(0, Math.min(1, num(b.sweat)));
  const isLive = get(g, "phase") === "live";
  const word = sweatWord(sw, isLive || sw > 0);
  return `<div class="card bet" data-key="b:${attr(b.id)}" style="--tc-ink:${tink}" ${g ? `data-act="open-game" data-gid="${attr(g.id)}" role="button"` : ""}>
    <div class="bet-top">
      ${g ? `<span class="logo-pair">${logo(g.away, { size: 34 })}${logo(g.home, { size: 34 })}</span>` : `<span class="pick-ic">${icon("ticket")}</span>`}
      <div class="grow"><div class="bet-line">${esc(line || describeBet(b))}</div>
        <div class="bet-sub ell">${esc(b.matchup || (g && g.matchup))}${g ? ` · ${esc(g.phase === "pre" ? fmtStart(g.start_time) : status(g).text)}` : ""}</div></div>
      <button class="del-btn" data-act="del-bet" data-id="${attr(b.id)}" aria-label="Delete bet">${icon("trash")}</button>
    </div>
    ${rest.length ? `<div class="bet-status">${esc(rest.join(" · "))}</div>` : ""}
    ${chanceRow(b)}
    <div class="sweat"><div class="sweat-head"><span>Sweat</span><b class="${sw >= 0.66 ? "hot" : ""}">${esc(word)}</b></div>${meter(sw * 100, { cls: "meter--sweat meter--lg", label: "Sweat" })}</div>
  </div>`;
}

/* ---------- where a bet stands: status, chance to cash, parlays ---------- */
const ST = { won: ["Hit", "good"], lost: ["Missed", "bad"], push: ["Push", ""], winning: ["Covering", "good"], losing: ["Behind", "bad"],
  even: ["Even", ""], pending: ["Not started", ""], final: ["Final: did it hit?", ""], "last leg": ["Last leg", "hot"], live: ["Live", "good"] };
function stChip(st) {
  const [t, c] = ST[st] || [st, ""];
  return `<span class="bst bst--${c || "n"}">${esc(t)}</span>`;
}
const pct = (p) => `${Math.round(num(p) * 100)}%`;
function chanceRow(b) {
  const decided = ["won", "lost", "push"].includes(b.status);
  const odds = b.odds != null && b.odds !== "" ? `${num(b.odds) > 0 ? "+" : ""}${esc(b.odds)}` : "";
  if (b.status === "final") return `<div class="bchance">${stChip("final")}<span class="grow"></span>
      <button class="chip chip--btn" data-act="bet-result" data-id="${attr(b.id)}" data-r="won">${icon("check")}Hit</button>
      <button class="chip chip--btn" data-act="bet-result" data-id="${attr(b.id)}" data-r="lost">${icon("x")}Miss</button></div>`;
  if (b.chance == null && !decided) return odds ? `<div class="bchance">${stChip(b.status)}<span class="dim">${odds}</span></div>` : `<div class="bchance">${stChip(b.status)}</div>`;
  return `<div class="bchance">${stChip(b.status)}${decided ? "" : `<span class="bpct"><b>${pct(b.chance)}</b> to cash</span>
    <span class="bbar"><i style="width:${pct(b.chance)}"></i></span>`}${odds ? `<span class="dim" title="Price you took">${odds}</span>` : ""}</div>`;
}
function legRow(b) {
  const g = gameById(b.game_id);
  const st = b.status;
  return `<div class="pleg pleg--${attr(["won", "lost", "push"].includes(st) ? st : b.live ? "live" : "pending")}">
    <span class="pdot" aria-hidden="true">${st === "won" ? icon("check") : st === "lost" ? icon("x") : ""}</span>
    <span class="grow"><span class="t1 ell" style="display:block">${esc(describeBet(b))}</span>
      <span class="t2 ell" style="display:block">${esc(b.matchup || (g && g.matchup) || "")}${g && g.phase === "live" ? ` · ${esc(status(g).text)}` : ""}</span></span>
    ${st === "final" ? `<button class="chip chip--btn" data-act="bet-result" data-id="${attr(b.id)}" data-r="won">Hit</button><button class="chip chip--btn" data-act="bet-result" data-id="${attr(b.id)}" data-r="lost">Miss</button>`
      : ["won", "lost", "push"].includes(st) ? stChip(st) : b.chance != null ? `<b class="ppct">${pct(b.chance)}</b>` : stChip(st)}
  </div>`;
}
function slipCard(x, bets) {
  const legs = arr(x.legs).map((id) => bets.find((b) => String(b.id) === String(id))).filter(Boolean);
  const money = x.stake ? `$${esc(x.stake)}${x.to_win ? ` to win $${esc(x.to_win)}` : ""}` : "";
  const head = x.state === "lost" ? "Parlay lost" : x.state === "won" ? "Parlay hit!" : x.state === "last leg" ? "One leg to go" : `${x.hit} of ${x.n} hit`;
  return `<div class="card bet parlay parlay--${attr(String(x.state).replace(" ", "-"))}" data-key="slip:${attr(x.slip)}">
    <div class="bet-top"><span class="pick-ic">${icon("ticket")}</span>
      <div class="grow"><div class="bet-line">${x.n}-leg parlay${x.odds ? ` <span class="dim">${num(x.odds) > 0 ? "+" : ""}${esc(x.odds)}</span>` : ""}</div>
        <div class="bet-sub ell">${esc(head)}${money ? ` · ${money}` : ""}</div></div>
      <button class="del-btn" data-act="del-slip" data-slip="${attr(x.slip)}" aria-label="Delete parlay">${icon("trash")}</button></div>
    <div class="pdots" aria-label="${attr(head)}">${legs.map((b) => `<i class="pd pd--${attr(["won", "lost", "push"].includes(b.status) ? b.status : b.live ? "live" : "pending")}"></i>`).join("")}</div>
    ${x.state !== "lost" && x.state !== "won" && x.chance != null ? `<div class="bchance"><span class="bpct"><b>${pct(x.chance)}</b> it all cashes</span><span class="bbar"><i style="width:${pct(x.chance)}"></i></span>${x.fair ? `<span class="dim" title="Fair price right now">now ${esc(x.fair)}</span>` : ""}</div>` : ""}
    <div class="plegs">${legs.map(legRow).join("")}</div>
  </div>`;
}
ACTIONS["bet-result"] = async (el, e) => {
  e && e.stopPropagation();
  try {
    const r = await api(`/api/bets/${encodeURIComponent(el.dataset.id)}/result`, { body: { result: el.dataset.r } });
    toast((r && r.message) || "Saved", "ok");
  } catch (err) { toast(err.message, "error"); }
};
ACTIONS["del-slip"] = async (el, e) => {
  e && e.stopPropagation();
  const ok = await confirmSheet({ title: "Delete this parlay?", body: "All its legs stop boosting their games.", ok: "Delete", danger: true, ic: "trash" });
  if (!ok) return;
  try {
    await api(`/api/slips/${encodeURIComponent(el.dataset.slip)}`, { method: "DELETE" });
    if (app.S) { const ids = new Set(arr((arr(app.S.slips).find((x) => x.slip === el.dataset.slip) || {}).legs).map(String));
      app.S.bets = arr(app.S.bets).filter((b) => !ids.has(String(b.id))); app.S.slips = arr(app.S.slips).filter((x) => x.slip !== el.dataset.slip); }
    toast("Parlay deleted", "ok");
    hooks.render();
  } catch (err) { toast(err.message, "error"); }
};

/* ---------- add-bet flow ---------- */
function oddsFor(g) {
  const s = String((g && g.odds) || "");
  const fav = s.match(/^([A-Z]{2,4})\s+([+-]?\d+(?:\.\d+)?)/);
  const ou = s.match(/O\/U\s+(\d+(?:\.\d+)?)/i);
  const spread = fav && Math.abs(parseFloat(fav[2])) < 40 ? { team: fav[1], line: parseFloat(fav[2]) } : null;
  return { spread, total: ou ? parseFloat(ou[1]) : null };
}
function defaultLine(b) {
  const g = gameById(b.game);
  const o = oddsFor(g);
  if (b.kind === "total" && o.total) return String(o.total);
  if (b.kind === "spread" && o.spread && b.team) return String(b.team === o.spread.team ? o.spread.line : -o.spread.line).replace(/^(\d)/, "+$1");
  return b.line;
}
function betSheet() {
  const b = ui.bet;
  const gs = games().filter((g) => g.phase === "live" || g.phase === "pre")
    .sort((a, c) => (a.phase === c.phase ? num(a.start_time) - num(c.start_time) : a.phase === "live" ? -1 : 1));
  const g = gameById(b.game);
  const needsTeam = b.kind === "spread" || b.kind === "moneyline";
  const needsLine = b.kind === "spread" || b.kind === "total";
  const n = (i) => `<i>${i}</i>`;
  const picks = gs.length ? gs.slice(0, 30).map((x) => `<button class="pick" data-act="bet-game" data-gid="${attr(x.id)}" aria-pressed="${b.game === x.id}">
      <span class="logo-pair">${logo(x.away, { size: 28 })}${logo(x.home, { size: 28 })}</span>
      <span class="grow"><span class="t1" style="display:block">${esc(x.matchup)}</span><span class="t2" style="display:block">${esc(x.phase === "live" ? status(x).text : fmtStart(x.start_time))}${x.odds ? ` · ${esc(x.odds)}` : ""}</span></span>
      <span class="tick">${icon("check")}</span></button>`).join("")
    : `<div class="dim" style="font-size:13px">No live or upcoming games right now.</div>`;
  let step = 2;
  const body = `<h3>Add a bet</h3><p class="lead">Takes 20 seconds. Close games you have money on get a big boost.</p>
    <div class="step"><div class="step-lbl">${n(1)}Game</div><div class="pick-list no-drag" style="max-height:${g ? "150px" : "300px"};overflow:auto">${picks}</div></div>
    <div class="step"><div class="step-lbl">${n(step++)}Bet type</div>
      ${seg([{ v: "spread", label: "Spread" }, { v: "moneyline", label: "Moneyline" }, { v: "total", label: "Total" }, { v: "prop", label: "Prop" }], b.kind, { act: "bet-kind", label: "Bet type" })}</div>
    ${needsTeam ? `<div class="step"><div class="step-lbl">${n(step++)}Team</div><div class="team-toggle">${g ? [g.away, g.home].map((t, i) => {
      const [ai, hi] = pairInks(g.away, g.home);
      return `<button class="tt" data-act="bet-team" data-v="${attr(t && t.abbr)}" aria-pressed="${b.team === (t && t.abbr)}" style="--tc-ink:${i ? hi : ai}">${logo(t, { size: 40 })}<span><b>${esc(t && t.abbr)}</b><small>${esc(t && t.name, "")}</small></span></button>`;
    }).join("") : `<div class="dim" style="font-size:13px;grid-column:1/-1">Pick a game first.</div>`}</div></div>` : ""}
    ${b.kind === "total" ? `<div class="step"><div class="step-lbl">${n(step++)}Side</div>${seg([{ v: "over", label: "Over" }, { v: "under", label: "Under" }], b.side, { act: "bet-side", label: "Over or under" })}</div>` : ""}
    ${needsLine ? `<div class="step"><div class="step-lbl">${n(step++)}${b.kind === "total" ? "Total" : "Line"}</div>
      <div class="stepper"><button class="btn btn--icon" data-act="bet-step" data-d="-0.5" aria-label="Minus half a point">${icon("minus")}</button>
      <div class="val"><input id="bet-line" inputmode="decimal" autocomplete="off" value="${attr(b.line)}" placeholder="${b.kind === "total" ? "47.5" : "+3.5"}" data-sync data-input="bet-line" aria-label="Line"><small>${b.kind === "total" ? "points" : "points · + for underdog"}</small></div>
      <button class="btn btn--icon" data-act="bet-step" data-d="0.5" aria-label="Plus half a point">${icon("plus")}</button></div></div>` : ""}
    ${b.kind === "prop" ? `<div class="step"><div class="step-lbl">${n(step++)}What's the prop?</div><input id="bet-note" class="input" placeholder="e.g. McLaurin 70+ receiving yards" value="${attr(b.note)}" data-input="bet-note" autocomplete="off"></div>` : ""}`;
  const missing = !g ? "Pick a game" : needsTeam && !b.team ? "Pick a team" : needsLine && !String(b.line || "").trim() ? "Set the line" : b.kind === "prop" && !String(b.note || "").trim() ? "Describe the prop" : "";
  const summary = g ? `${esc(g.matchup)} · ${missing ? `<span style="color:var(--text-3)">${missing}</span>` : esc(describeBet(b))}` : "Pick a game";
  const foot = `<div class="row" style="gap:12px"><div class="grow"><div class="overline" style="margin-bottom:4px">Your bet</div><div class="ell" style="font:800 18px/1.1 var(--font-display);letter-spacing:.04em">${summary}</div></div>
    <button class="btn btn--primary btn--lg" data-act="bet-save">${icon("check")}Add bet</button></div>`;
  return { body, foot };
}
const refresh = () => { const s = sheetById("bet"); if (s) s.update(); };
ACTIONS["add-bet"] = (el) => {
  if (el && el.dataset.gid) { ui.bet.game = el.dataset.gid; ui.bet.team = null; }
  openSheet({ id: "bet", full: true, label: "Add a bet", render: betSheet });
};
ACTIONS["bet-game"] = (el) => { ui.bet.game = el.dataset.gid; ui.bet.team = null; ui.bet.line = defaultLine(ui.bet) || ""; refresh(); };
ACTIONS["bet-kind"] = (el) => { ui.bet.kind = el.dataset.v; ui.bet.line = defaultLine({ ...ui.bet, line: "" }) || ""; refresh(); };
ACTIONS["bet-team"] = (el) => { ui.bet.team = el.dataset.v; const d = defaultLine(ui.bet); if (d) ui.bet.line = d; refresh(); };
ACTIONS["bet-side"] = (el) => { ui.bet.side = el.dataset.v; refresh(); };
ACTIONS["bet-step"] = (el) => {
  const cur = parseFloat(ui.bet.line);
  const base = Number.isFinite(cur) ? cur : ui.bet.kind === "total" ? 44.5 : 0;
  const v = Math.round((base + parseFloat(el.dataset.d)) * 2) / 2;
  ui.bet.line = ui.bet.kind === "spread" && v > 0 ? `+${v}` : String(v);
  vibrate(6);
  refresh();
};
ACTIONS["bet-save"] = async (el) => {
  const b = ui.bet;
  if (!b.game) return toast("Pick a game first", "warn");
  if ((b.kind === "spread" || b.kind === "moneyline") && !b.team) return toast("Pick a team", "warn");
  const line = parseFloat(b.line);
  if ((b.kind === "spread" || b.kind === "total") && !Number.isFinite(line)) return toast("Enter the line, like +3.5", "warn");
  if (b.kind === "prop" && !String(b.note || "").trim()) return toast("Describe the prop", "warn");
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/bets", { body: { game_id: b.game, kind: b.kind, team: b.team || null, line: Number.isFinite(line) ? line : null, side: b.kind === "total" ? b.side : "", note: b.note || "" } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    toast((r && r.message) || "Bet added", "ok");
    vibrate(20);
    ui.bet = { game: null, kind: b.kind, team: null, line: "", side: "over", note: "" };
    closeSheet(sheetById("bet"));
    if (app.S) { try { const list = await api("/api/bets"); if (Array.isArray(list)) app.S.bets = list; } catch { /* next snapshot */ } }
    hooks.render();
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};
ACTIONS["del-bet"] = async (el, e) => {
  e && e.stopPropagation();
  const id = el.dataset.id;
  const b = arr(get(app.S, "bets")).find((x) => String(x.id) === id);
  const ok = await confirmSheet({ title: "Delete this bet?", body: `${esc(b ? String(b.label || describeBet(b)).replace(/^your bet:\s*/i, "") : "This bet")} stops boosting its game.`, ok: "Delete", danger: true, ic: "trash" });
  if (!ok) return;
  try {
    await api(`/api/bets/${encodeURIComponent(id)}`, { method: "DELETE" });
    if (app.S) app.S.bets = arr(app.S.bets).filter((x) => String(x.id) !== id);
    toast("Bet deleted", "ok");
    hooks.render();
  } catch (err) { toast(err.message, "error"); }
};
INPUTS["bet-line"] = (el) => { ui.bet.line = el.value.trim(); };
INPUTS["bet-note"] = (el) => { ui.bet.note = el.value; };


/* ---------- scan a bet slip (screenshot or casino ticket) ---------- */
ui.slip = ui.slip || { text: "", busy: false, slip: null, pick: [], msg: "" };
const KIND_LBL = { spread: "Spread", moneyline: "Moneyline", total: "Total", prop: "Prop" };
function legLine(l) {
  if (l.kind === "spread") return `${l.team} ${num(l.line) > 0 ? "+" : ""}${l.line}`;
  if (l.kind === "moneyline") return `${l.team} to win`;
  if (l.kind === "total") return `${l.side === "under" ? "Under" : "Over"} ${l.line}`;
  return l.note || l.text || "Prop";
}
function slipSheet() {
  const u = ui.slip;
  const sl = u.slip;
  const how = `<ol class="slip-how">
      <li>Open the bet's screenshot in <b>Photos</b> (or point the <b>Camera</b> at a paper ticket).</li>
      <li>Tap the <b>Live Text</b> button <span class="lt-ic" aria-hidden="true">${icon("livetext", "ico--xs")}</span> in the corner, then <b>Select All</b> → <b>Copy</b>.</li>
      <li>Come back, tap the box below, and <b>Paste</b>.</li></ol>`;
  const legs = sl ? arr(sl.legs) : [];
  const list = legs.map((l, i) => {
    const g = l.game_id ? gameById(l.game_id) : null;
    const on = u.pick.includes(i);
    const gs = games().filter((x) => x.phase !== "post");
    const choose = !l.game_id ? `<select class="input slip-game" data-change="slip-game" data-i="${i}" aria-label="Which game?">
        <option value="">Which game?</option>${gs.slice(0, 40).map((x) => `<option value="${attr(x.id)}">${esc(x.matchup)}</option>`).join("")}</select>` : "";
    return `<div class="slip-leg ${on ? "on" : ""}">
      <button class="slip-tick" data-act="slip-pick" data-i="${i}" aria-pressed="${on}" aria-label="Add this bet">${icon("check")}</button>
      ${g ? `<span class="logo-pair">${logo(g.away, { size: 26 })}${logo(g.home, { size: 26 })}</span>` : `<span class="pick-ic">${icon("ticket")}</span>`}
      <div class="grow"><div class="t1">${esc(legLine(l))}${l.odds != null ? ` <span class="dim">${l.odds > 0 ? "+" : ""}${esc(l.odds)}</span>` : ""}</div>
        <div class="t2 ell">${esc(KIND_LBL[l.kind] || l.kind)} · ${esc(g ? g.matchup : l.matchup || "game not found")}</div>${choose}</div>
    </div>`;
  }).join("");
  const money = sl && sl.stake ? `<div class="slip-money">${sl.parlay && legs.length > 1 ? `${legs.length}-leg parlay · ` : ""}$${esc(sl.stake)}${sl.to_win ? ` to win <b>$${esc(sl.to_win)}</b>` : ""}</div>` : "";
  const body = `<h3>Scan a bet slip</h3><p class="lead">Works with any sportsbook app or a casino ticket. Close games on your slip get a big boost.</p>
    ${sl ? "" : how}
    <div class="step"><textarea id="slip-text" class="input slip-text" rows="${sl ? 3 : 6}" placeholder="Paste the slip here…&#10;e.g. Philadelphia Eagles -3.5 -110&#10;Wager $10.00 To Win $9.09" data-input="slip-text" autocapitalize="off" spellcheck="false">${esc(u.text)}</textarea>
      <div class="row" style="gap:8px;margin-top:8px">
        <button class="btn grow" data-act="slip-read" ${u.busy ? 'aria-busy="true"' : ""}>${icon("search")}Read it</button>
        <label class="btn grow slip-file">${icon("camera")}Use the picture<input type="file" accept="image/*" data-change="slip-file" hidden></label></div>
      ${u.msg ? `<div class="slip-msg">${esc(u.msg)}</div>` : ""}</div>
    ${legs.length ? `<div class="step"><div class="step-lbl">Found on the slip</div>${money}<div class="slip-legs">${list}</div></div>` : ""}`;
  const n = u.pick.filter((i) => legs[i] && (legs[i].game_id)).length;
  const foot = legs.length ? `<button class="btn btn--primary btn--lg btn--block" data-act="slip-add" ${n ? "" : "disabled"}>${icon("check")}Add ${n || ""} bet${n === 1 ? "" : "s"}</button>` : "";
  return { body, foot };
}
const slipRefresh = () => { const s = sheetById("slip"); if (s) s.update(); };
ACTIONS["slip-open"] = () => {
  ui.slip = { text: "", busy: false, slip: null, pick: [], msg: "" };
  openSheet({ id: "slip", full: true, label: "Scan a bet slip", render: slipSheet });
};
INPUTS["slip-text"] = (el) => { ui.slip.text = el.value; };
async function slipRead(body) {
  const u = ui.slip;
  u.busy = true; u.msg = ""; slipRefresh();
  try {
    const r = await api("/api/bets/scan", { body });
    if (r && r.text && !u.text) u.text = r.text;
    if (!r || r.ok === false) { u.slip = null; u.msg = (r && r.message) || "Couldn't read that"; return; }
    u.slip = r.slip;
    u.pick = arr(r.slip.legs).map((l, i) => i);
    u.msg = r.message || "";
    vibrate(12);
  } catch (e) { u.msg = e.message; }
  finally { u.busy = false; slipRefresh(); }
}
ACTIONS["slip-read"] = () => {
  const t = (document.getElementById("slip-text") || {}).value || ui.slip.text;
  ui.slip.text = t;
  if (!String(t).trim()) { ui.slip.msg = "Paste the slip's text first"; slipRefresh(); return; }
  slipRead({ text: t });
};
CHANGES["slip-file"] = async (el) => {
  const f = el.files && el.files[0];
  if (!f) return;
  try {
    const img = await createImageBitmap(f);
    const k = Math.min(1, 1600 / Math.max(img.width, img.height));
    const c = document.createElement("canvas");
    c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    ui.slip.text = "";
    await slipRead({ image: c.toDataURL("image/jpeg", 0.85) });
  } catch (e) { ui.slip.msg = "Couldn't open that picture"; slipRefresh(); }
  el.value = "";
};
ACTIONS["slip-pick"] = (el) => {
  const i = Number(el.dataset.i);
  const p = ui.slip.pick;
  ui.slip.pick = p.includes(i) ? p.filter((x) => x !== i) : [...p, i];
  slipRefresh();
};
CHANGES["slip-game"] = (el) => {
  const l = arr(get(ui.slip, "slip.legs"))[Number(el.dataset.i)];
  if (!l) return;
  l.game_id = el.value || null;
  const g = gameById(l.game_id);
  if (g && (l.kind === "spread" || l.kind === "moneyline") && ![get(g, "home.abbr"), get(g, "away.abbr")].includes(l.team)) l.team = get(g, "home.abbr");
  slipRefresh();
};
ACTIONS["slip-add"] = async (el) => {
  const u = ui.slip;
  el.setAttribute("aria-busy", "true");
  try {
    const r = await api("/api/bets/slip", { body: { slip: u.slip, pick: u.pick } });
    if (!r || r.ok === false) { toast((r && r.message) || "Not added", "warn"); return; }
    toast(r.message || "Added", "ok");
    vibrate(20);
    closeSheet(sheetById("slip"));
    if (app.S) { try { const list = await api("/api/bets"); if (Array.isArray(list)) app.S.bets = list; } catch { /* next snapshot */ } }
    hooks.render();
  } catch (e) { toast(e.message, "error"); }
  finally { el.removeAttribute("aria-busy"); }
};

ACTIONS["bet-follow"] = async (el) => {
  const v = el.dataset.v;
  if (app.S) app.S.bet_follow = v;
  hooks.renderScreen("bets");
  try {
    const r = await api("/api/settings", { body: { changes: { bets: { follow: v } } } });
    if (r && r.ok === false) { toast(r.message || "Not saved", "warn"); return; }
    vibrate(12);
    toast(v === "helps" ? "Pulse jumps to plays that help your bet" : v === "big" ? "Pulse jumps to every big play in games you bet on" : "No jumping for single plays in bet games", "ok");
  } catch (e) { toast(e.message || "Not saved", "warn"); }
};
