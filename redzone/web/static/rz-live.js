/* Pulse — Scores, top to bottom: the main players in the game on TV, your fantasy team, big plays, live games,
   Fantasy Premier League and your sports. Bets live on their own tab. The full Games screen opens from here. */

import { app, attr, esc, num, get, arr, games, status, fmtStart } from "./rz-core.js?v=56";
import { patch } from "./rz-dom.js?v=56";
import { sec, screenHead, skel, logo, icon, avatar } from "./rz-ui.js?v=56";
import { fantasyCard, fplCard } from "./rz-cards.js?v=56";
import { homeSports, fantasyBoard, bigPlays } from "./rz-home.js?v=56";

export function renderLive(root) {
  const S = app.S;
  if (!S) { patch(root, `${screenHead("Scores", "")}${skel("card", 3)}`); return; }
  const liveN = games().filter((g) => g.phase === "live").length;
  const html = [
    screenHead("Scores", liveN ? `<span style="color:var(--live-ink)">${liveN} live</span> · players, fantasy and big plays` : "Players, fantasy and big plays"),
    onTvPlayers(S),
    !S.fantasy || S.fantasy.error ? `<button class="w-follow" data-act="open-fantasy" data-key="sc-fan">${icon("users")}<span class="grow"><small>Fantasy</small><b>Connect your fantasy team</b><small>${esc(S.fantasy && S.fantasy.error ? S.fantasy.error : "Sleeper or ESPN: see your points here and their plays on the TV")}</small></span><span class="w-follow-c">Connect</span></button>` : "",
    S.fantasy && !S.fantasy.error ? `<div data-key="fantasy">${sec("Your fantasy team", { key: "sec-fantasy", live: !!(S.fantasy.has_matchup !== false && S.fantasy.me) })}${fantasyCard(S.fantasy)}</div>` : "",
    fantasyBoard(S),
    S.fpl && (arr(S.fpl.players).some((x) => x.playing) || S.fpl.error) ? `<div data-key="fpl-wrap">${sec("Fantasy Premier League", { key: "sec-fpl", live: true })}${fplCard(S.fpl)}</div>` : "",
    bigPlays(S, 4),
    liveGames(),
    homeSports(S),
    `<div style="height:16px"></div>`,
  ].join("");
  patch(root, html);
}

/* the best few live games (yours first), then later today; the full list is on the Games screen */
function liveGames() {
  const all = games();
  const live = all.filter((g) => g.phase === "live").sort((a, b) => (b.on_now - a.on_now) || (b.mine - a.mine) || num(b.score) - num(a.score));
  const later = all.filter((g) => g.phase === "pre").sort((a, b) => num(a.start_time, 9e12) - num(b.start_time, 9e12));
  if (!live.length && !later.length) return "";
  const shown = live.length ? live.slice(0, 6) : later.slice(0, 4);
  const row = (g) => `<div class="r r--tap" data-key="sg:${attr(g.id)}" data-act="open-game" data-gid="${attr(g.id)}" role="button">
      <span class="logo-pair">${logo(g.away, { size: 30 })}${logo(g.home, { size: 30 })}</span>
      <div class="grow"><div class="t1">${esc(g.matchup)}${g.mine ? ` ${icon("star", "ico--fill ico--xs")}` : ""}${g.on_now ? ` <span class="on-tag">On TV</span>` : ""}</div>
        <div class="t2 ell">${esc(g.phase === "live" ? `${num(get(g, "away.score"), 0)}–${num(get(g, "home.score"), 0)} · ${status(g).text}` : fmtStart(g.start_time))}</div></div>
      ${icon("chevron-right")}</div>`;
  const more = all.length > shown.length ? `<button class="hs-link" data-go="games">All games</button>` : "";
  return `${sec(live.length ? "Live games" : "Later today", { n: live.length || later.length, key: "sec-sg", live: !!live.length, aside: more })}
    <div class="card rows" data-key="sg" data-flip>${shown.map(row).join("")}</div>`;
}

/* The main players in the game on TV: its stat leaders, then your own players in it (fantasy starters you
   have, players you follow) that aren't leaders already. One tidy list, yours marked in gold. */
const lc = (x) => String(x || "").toLowerCase();
function onTvPlayers(S) {
  const g = S.now && S.now.id ? S.now : null;      // the game on the TV right now
  if (!g || g.phase !== "live") return "";
  const ab = (t) => lc(t && typeof t === "object" ? t.abbr : t);
  const teams = new Set([ab(g.away), ab(g.home)]);
  const starters = arr(get(S, "fantasy.starters")).filter((p) => teams.has(lc(p.team)));
  const followed = new Set(arr(app.follow).filter((x) => x.kind === "player").map((x) => lc(x.name)));
  const mineFan = new Map(starters.filter((p) => p.mine).map((p) => [lc(p.name), p]));
  const isMine = (n) => mineFan.has(lc(n)) || followed.has(lc(n));
  const leaders = arr(g.leaders).slice(0, 6);
  const shown = new Set(leaders.map((l) => lc(l.name)));
  const pts = (p) => (p && Number.isFinite(num(p.points, NaN)) ? `${num(p.points).toFixed(1)} pts` : "");
  const rows = leaders.map((l) => {
    const fan = mineFan.get(lc(l.name));
    return row({ name: l.name, headshot: l.headshot, sub: `${l.team} · ${l.label}`, stat: l.stat, right: pts(fan), mine: isMine(l.name) });
  });
  for (const p of starters) {
    if (!p.mine || shown.has(lc(p.name))) continue;
    rows.push(row({ name: p.name, sub: `${p.team} · ${p.pos || ""} · fantasy`,
      stat: p.proj != null ? `proj ${num(p.proj).toFixed(1)}` : "", right: pts(p), mine: true }));
  }
  if (!rows.length) return "";
  return `${sec(`On TV · ${g.matchup}`, { key: "sec-ontv", live: true })}<div class="card fl-list bp" data-key="ontv">${rows.join("")}</div>`;
  function row(r) {
    return `<button class="bp-row ${r.mine ? "mine" : ""}" data-act="open-game" data-gid="${attr(g.id)}">${avatar({ name: r.name, headshot: r.headshot }, { size: 40 })}
      <div class="grow"><div class="bp-top"><b class="t1 ell">${esc(r.name)}</b>${r.mine ? `<span class="bp-tag k-mine">Yours</span>` : ""}</div>
        <div class="t2 muted ell">${esc(r.sub)}</div>${r.stat ? `<div class="bp-txt">${esc(r.stat)}</div>` : ""}</div>
      ${r.right ? `<b class="ontv-pts">${esc(r.right)}</b>` : ""}</button>`;
  }
}
