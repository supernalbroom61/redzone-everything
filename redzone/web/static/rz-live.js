/* Pulse — Live: what's happening besides the game on your TV. Fantasy points, your bets, big plays,
   top players, Fantasy Premier League, and your sports (what you follow). Kept off the home screen,
   which is only for running the TV. */

import { app, get, arr } from "./rz-core.js?v=41";
import { patch } from "./rz-dom.js?v=41";
import { sec, screenHead, skel } from "./rz-ui.js?v=41";
import { fantasyCard, fplCard } from "./rz-cards.js?v=41";
import { homeSports, fantasyBoard, betsBlock, bigPlays, topPlayers } from "./rz-home.js?v=41";

export function renderLive(root) {
  const S = app.S;
  if (!S) { patch(root, `${screenHead("Live", "")}${skel("card", 3)}`); return; }
  const html = [
    screenHead("Live", "Fantasy, bets, big plays and players"),
    fantasyBoard(S),
    S.fantasy ? `<div data-key="fantasy">${sec(arr(get(S, "fantasy.boards")).length > 1 ? "Teams you follow" : "Fantasy points", { key: "sec-fantasy", live: !!(S.fantasy.has_matchup !== false && S.fantasy.me) })}${fantasyCard(S.fantasy)}</div>` : "",
    betsBlock(S),
    bigPlays(S),
    topPlayers(S),
    S.fpl && (arr(S.fpl.players).some((x) => x.playing) || S.fpl.error) ? `<div data-key="fpl-wrap">${sec("Fantasy Premier League", { key: "sec-fpl", live: true })}${fplCard(S.fpl)}</div>` : "",
    homeSports(S),
    `<div style="height:16px"></div>`,
  ].join("");
  patch(root, html);
}
