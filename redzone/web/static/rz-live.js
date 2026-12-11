/* Pulse — Scores: everything besides running the TV, on one page. Fantasy, a short list of your bets (the Bets tab has the rest),
   big plays, live games, top players, Fantasy Premier League and your sports. The full Bets and Games
   screens open from here (with a Back button). */

import { app, attr, esc, num, get, arr, games, status, fmtStart } from "./rz-core.js?v=45";
import { patch } from "./rz-dom.js?v=45";
import { sec, screenHead, skel, logo, icon } from "./rz-ui.js?v=45";
import { fantasyCard, fplCard } from "./rz-cards.js?v=45";
import { homeSports, fantasyBoard, betsBlock, bigPlays, topPlayers } from "./rz-home.js?v=45";

export function renderLive(root) {
  const S = app.S;
  if (!S) { patch(root, `${screenHead("Scores", "")}${skel("card", 3)}`); return; }
  const liveN = games().filter((g) => g.phase === "live").length;
  const html = [
    screenHead("Scores", liveN ? `<span style="color:var(--live-ink)">${liveN} live</span> · fantasy, bets and big plays` : "Fantasy, bets and big plays"),
    !S.fantasy || S.fantasy.error ? `<button class="w-follow" data-act="open-fantasy" data-key="sc-fan">${icon("users")}<span class="grow"><small>Fantasy</small><b>Connect your fantasy team</b><small>${esc(S.fantasy && S.fantasy.error ? S.fantasy.error : "Sleeper or ESPN: see your points here and their plays on the TV")}</small></span><span class="w-follow-c">Connect</span></button>` : "",
    fantasyBoard(S),
    S.fantasy ? `<div data-key="fantasy">${sec(arr(get(S, "fantasy.boards")).length > 1 ? "Teams you follow" : "Fantasy points", { key: "sec-fantasy", live: !!(S.fantasy.has_matchup !== false && S.fantasy.me) })}${fantasyCard(S.fantasy)}</div>` : "",
    betsBlock(S),
    bigPlays(S),
    liveGames(),
    topPlayers(S),
    S.fpl && (arr(S.fpl.players).some((x) => x.playing) || S.fpl.error) ? `<div data-key="fpl-wrap">${sec("Fantasy Premier League", { key: "sec-fpl", live: true })}${fplCard(S.fpl)}</div>` : "",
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
