"use strict";

const $ = (id) => document.getElementById(id);
const page = $("page"),
  sheet = $("sheet");
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const paths = {
  analysis: "M3 3v18h18M6 15l4-5 4 3 7-9",
  board: "M3 3h18v18H3zM3 9h18M3 15h18M9 3v18M15 3v18",
  games: "M5 4a2 2 0 0 1 2-2h12v20H7a2 2 0 0 1-2-2zM5 20a2 2 0 0 1 2-2h12M9 7h6M9 11h4",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
  sync: "M20 3v6h-6M4 21v-6h6M4 9a8.5 8.5 0 0 1 16-1M4 16a8.5 8.5 0 0 0 16-1",
  players:
    "M15 21v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2M12.5 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0M16 3.4a4 4 0 0 1 0 7.2M18 14.5a5 5 0 0 1 4 5V21",
  right: "m9 5 7 7-7 7",
  left: "m15 5-7 7 7 7",
  back: "M20 12H4m7-7-7 7 7 7",
  first: "M5 5v14M18 5l-8 7 8 7",
  last: "M19 5v14M6 5l8 7-8 7",
  flip: "M4 8h15l-5-5M20 16H5l5 5",
  play: "M7 4l13 8-13 8z",
  pause: "M8 5v14M16 5v14",
  plug: "M8 3v5m8-5v5M5 8h14v3a7 7 0 0 1-14 0zM12 18v4",
  close: "M5 5l14 14M19 5 5 19",
  download: "M12 3v12M6 9l6 6 6-6M3 15v5h18v-5",
  qr: "M3 3h6v6H3zM15 3h6v6h-6zM3 15h6v6H3zM14 14h3v3h4v4M21 13v1M14 18v3h2",
  usb: "M12 19V3m-2 2 2-2 2 2M12 17 6 12V9m6 4 6-5V6M10 20a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
  info: "M12 11v5m0-9v.1M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0",
  check: "m4 12 5 5L20 6",
};
const icon = (id, size = 21) =>
  id
    ? `<svg width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[id]}"/></svg>`
    : "";
const button = (act, title, img = "", type = "") =>
  `<button type="button" data-do="${act}" class="btn ${type}">${icon(img)}${esc(title)}</button>`;
const link = (act, title, img = "") =>
  `<button class="link" type="button" data-do="${act}">${icon(img, 18)}${esc(title)}</button>`;
const item = (act, title, desc, img, style = "") =>
  `<button class="item row ${style}" data-do="${act}"><span class="mark">${icon(img, 22)}</span><span class="copy"><strong>${esc(title)}</strong><small>${esc(desc)}</small></span><span class="arrow">${icon("right", 17)}</span></button>`;
const sample = () => item("example", "Try a replay", "See how a saved game plays back", "play", "sample");
const flash = (text) => {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(flash.timer);
  flash.timer = setTimeout(() => ($("toast").hidden = true), 3800);
};
let seq = 0,
  route = "board",
  state = {},
  lastRender = "",
  game,
  step = 0,
  flipped = false,
  liveFlip = false,
  playing,
  lastLibrary = -1,
  liveChanging = false;
let games = [],
  nextPage = false,
  reading = false,
  pausedForModal = false;
const waiting = new Map();
function call(op, data = {}) {
  return new Promise((resolve, reject) => {
    if (!window.Ledger) {
      reject(Error("Open this screen in PlyKeep."));
      return;
    }
    const id = ++seq;
    const timeout = setTimeout(
      () => {
        waiting.delete(id);
        reject(Error("The recorder is busy. Check its status."));
      },
      op === "state" ? 3000 : 12000,
    );
    waiting.set(id, (result) => {
      clearTimeout(timeout);
      if (result.error) reject(Error(result.error));
      else resolve(result.value);
    });
    Ledger.postMessage(JSON.stringify({ ...data, op, seq: id }));
  });
}
if (window.Ledger)
  Ledger.onmessage = ({ data }) => {
    const packet = JSON.parse(data);
    const receive = waiting.get(packet.seq);
    if (receive) {
      waiting.delete(packet.seq);
      receive(packet.result);
    }
  };

function art() {
  const squares = Array.from({ length: 64 }, (_, i) => {
    const r = Math.floor(i / 8),
      c = i % 8;
    return (r + c) % 2 === 0 ? "" : `<rect x="${c * 10}" y="${r * 10}" width="10.04" height="10.04"/>`;
  }).join("");
  const men = [
    [1.3, 1.3, "bK", 29],
    [3.5, 1.9, "bP", 22],
    [5.5, 2.1, "bN", 29],
    [6.5, 3.5, "wP", 24],
    [2.5, 5.5, "wQ", 30],
    [5.5, 6.5, "wK", 32],
  ]
    .map(([x, y, name, size]) => {
      const cx = 24 + x * 18 + y * 11,
        cy = 62 - x * 4.5 + y * 8.2;
      return `<ellipse cx="${cx + 1}" cy="${cy + 1}" rx="10" ry="3.8" opacity=".22"/><image x="${cx - size / 2}" y="${cy - size + 4}" width="${size}" height="${size}" href="pieces/${name}.svg"/>`;
    })
    .join("");
  return `<div class="art"><svg viewBox="0 0 360 166" aria-hidden="true">
 <ellipse fill="#456048" opacity=".12" cx="178" cy="109" rx="152" ry="31"/>
 <path d="M14 62v9l97 73V133M111 133v11l155-39V94" fill="#6e4228"/>
 <path d="M111 133v11l155-39V94" fill="#855035"/>
 <path d="M14 62l155-39 97 71-155 39z" fill="#af7546" stroke="#734426" stroke-width="1.3"/>
 <g transform="matrix(1.80,-.45,1.1,.82,24,62)"><rect width="80" height="80" fill="#f6dfb6"/><g fill="#9d6a41">${squares}</g><rect width="80" height="80" fill="none" stroke="#6e462f" stroke-width=".65"/></g>
 ${men}
 <path d="M219 112C242 130 242 151 282 150S343 132 328 110" fill="none" stroke="#203e34" stroke-width="4"/>
 <path d="M214 111l11 9" stroke="#183829" stroke-width="7.5" stroke-linecap="round"/>
 <g transform="matrix(.95,-.25,.47,.85,267,46)">
 <rect x="-1" y="4" width="50" height="92" rx="8" fill="#5b766d"/>
 <rect width="49" height="92" rx="8" fill="#14372f"/><rect x="3" y="3" width="43" height="86" rx="6" fill="#fffaf0"/>
 <path d="M19 7h11" stroke="#204539" stroke-width="2.4" stroke-linecap="round"/>
 <rect x="8" y="19" width="33" height="33" rx="4" fill="#275544"/>
 <path d="M18 28h3v4h2v-4h3v4h2v-4h3v7l-2 2 1 5H19l1-5-2-2ZM18 43h13v2H18Z" fill="#fff3d8"/>
 <path d="M11 61h27M13 67h23" stroke="#bfccbf" stroke-width="3" stroke-linecap="round"/>
 <rect x="11" y="76" width="27" height="6" rx="3" fill="#234f42"/></g></svg></div>`;
}

const title = (heading, description = "") =>
  `<div class="stack tight headline"><h1>${esc(heading)}</h1>${description ? `<p class="sub">${esc(description)}</p>` : ""}</div>`;
const fmt = (n) => Intl.NumberFormat().format(n || 0);
const readAge = (s) =>
  s.dump_age == null ? "Waiting" : s.dump_age > 5 ? "Over 5 s ago" : s.dump_age + " s ago";
const setup = (s) => s.setup?.differences || [];
const trouble = (msg, style = "", extra = "") =>
  `<section class="notice ${style}">${esc(msg)}${extra}</section>`;
const flags = (g) => (g?.flags?.length ? trouble(g.flags.join(" · ")) : "");
const evidence = () =>
  `<dl><dt>Last full reading</dt><dd>${esc(readAge(state))}</dd><dt>Full readings</dt><dd>${fmt(state.confirmed)}</dd><dt>Firmware</dt><dd>${esc(state.firmware || "Unknown")}</dd><dt>Invalid frames</dt><dd>${fmt(state.bad_frames)}</dd><dt>Raw USB reads</dt><dd>${fmt(state.counts?.chunks)}</dd><dt>Journal events</dt><dd>${fmt(state.counts?.events)}</dd><dt>Space available</dt><dd>${fmt(state.availableMB)} MB</dd></dl>`;

function board(cells, reverse = false, last = "", focus = []) {
  if (!cells || !/^[.prnbqkPRNBQK]{64}$/.test(cells)) return "";
  const squares = [...cells]
    .map((_, i) => {
      const at = reverse ? 63 - i : i,
        p = cells[at],
        file = "abcdefgh"[at % 8],
        rank = 8 - Math.floor(at / 8);
      const name = file + rank,
        dark = (i + Math.floor(i / 8)) % 2,
        selected = last?.includes(name);
      const img =
        p === "."
          ? ""
          : `<img alt="" src="pieces/${p === p.toUpperCase() ? "w" : "b"}${p.toUpperCase()}.svg">`;
      return `<div class="sq${dark ? " dark" : ""}${selected ? " last" : ""}${focus.includes(name) ? " diff" : ""}">${img}${i % 8 === 0 ? `<i>${rank}</i>` : ""}${i >= 56 ? `<b>${file}</b>` : ""}</div>`;
    })
    .join("");
  return `<div class="board" role="img" aria-label="Chessboard, ${reverse ? "Black" : "White"} at the bottom${last ? ", last move " + esc(last) : ""}">${squares}</div>`;
}

function notices(s) {
  let a = [];
  if (s.notice) a.push(trouble(s.notice, "", link("clear", "Dismiss")));
  if (s.battery >= 0 && s.battery <= 20)
    a.push(
      trouble(
        `Battery at ${s.battery}%. The phone supplies power to the board. Save before power runs out.`,
        "error",
      ),
    );
  if (s.availableMB < 64)
    a.push(trouble("Storage is low. Free up space before starting another game.", "error"));
  if (s.usb && !s.alerts)
    a.push(
      trouble("Alerts are off. You could miss a USB interruption.", "", link("alerts", "Enable alerts")),
    );
  if (s.usb && s.lowStandby && !s.stay)
    a.push(trouble("Low Power Standby may pause USB while locked.", "", link("keep", "Keep screen on")));
  return a.join("");
}

function statusText(s) {
  if (s.error) return ["Recording stopped", s.error];
  if (!s.usb) return ["Board disconnected", "Unlock and reconnect to continue."];
  if (s.link === "connected" && s.dump_age > 5)
    return ["Checking connection", "Wait for a fresh reading before playing."];
  if (s.draft)
    return ["Check the score", "Some moves are uncertain. Compare the board with the players’ score."];
  if (s.resetting && s.phase === "recording" && !s.issue && !s.flags?.length)
    return ["Checking reset", "Returning the pieces? Set up all 32 and wait for Ready to play."];
  if (s.phase === "attention" && s.issue?.kind === "takeback")
    return ["Check the board", "For a takeback, tap Correct the score. To reset, return all pieces to the start."];
  return (
    {
      ready: [
        "Ready to play",
        s.last_reset && s.last_game_id
          ? `Board reset. Game #${s.last_game_id} is in Games. Move a piece to start the next game.`
          : "Move a piece to begin recording.",
      ],
      saved: [
        "Game saved",
        `Game #${s.last_game_id}${s.saved_result === "*" ? "" : " · " + s.saved_result}. Disconnect to analyse, or reset the pieces for another game.`,
      ],
      setup: ["Check the position", "Arrange all 32 pieces in the starting position."],
      recording: ["Recording", `${s.plies} half-move${s.plies === 1 ? "" : "s"} saved on this phone`],
      checking: ["Checking position", "Wait for a complete reading before starting."],
      attention: ["Check the board", "The pieces don’t match the saved score."],
      result: ["Checking result", "Hold the kings in place to confirm."],
    }[s.phase] || ["Connecting", "Waiting for the first full board reading."]
  );
}
function player(name, black = false) {
  return `<div class="player ${black ? "dark" : ""}"><span class="dot"></span><strong>${esc(name)}</strong></div>`;
}
function compactLine(s) {
  const first = s.plies - s.line.length;
  return s.line
    .map(
      (move, i) =>
        `${(first + i) % 2 === 0 ? Math.floor((first + i) / 2) + 1 + ". " : i === 0 ? Math.floor(first / 2) + 1 + "… " : ""}${esc(move)}`,
    )
    .join(" ");
}
function savedTitle(s) {
  return s.game_id ? `Game #${s.game_id}` : "Unconfirmed moves";
}
function finishButton(s) {
  return s.game_id || s.draft ? button("finish", "Finish game", "check") : "";
}
function liveSharing(s) {
  if (typeof s?.liveEnabled !== "boolean") return null;
  const key = !s.liveEnabled ? "off" : s.liveState;
  const [name, detail] = {
    idle: ["Live board ready", "The PC will follow the last confirmed position while you record."],
    connecting: ["Connecting to PC", "Waiting for the PC to confirm the latest board position."],
    live: ["Live on PC", "The PC has received the last confirmed board position."],
    offline: [
      "Waiting for PC",
      "Use the same Wi-Fi and keep the PC receiver open. Live updates retry automatically.",
    ],
    busy: ["PC busy", "Live updates retry when the PC is ready. Recording continues on this phone."],
    upgrade: [
      "Update PC receiver",
      "Install a PC version that supports live boards, then reopen its receiver.",
    ],
    pair: ["Pair your PC", "Scan the PC’s pairing code in Sync to share the board live."],
    permission: ["Allow local access", "Allow local network access in Sync to reach your PC over Wi-Fi."],
    off: ["Live sharing paused", "Turn on live sharing to let the PC follow your board."],
  }[key] || ["Connecting to PC", "Waiting for live board status from the recorder."];
  return { name, detail, active: key === "live" };
}
function liveSummary(s) {
  const sharing = liveSharing(s.sync);
  if (!sharing) return "";
  return `<div class="live-sharing between"><span class="caption">Live board · <strong>${esc(sharing.name)}</strong></span>${link("syncTab", "Sync", "sync")}</div>`;
}
function live(s) {
  const [name, desc] = statusText(s);
  const confident = ["Ready to play", "Recording", "Game saved"].includes(name);
  const tone = confident ? "" : name === "Checking reset" ? "idle" : "wait";
  const flip = liveFlip,
    cells = s.setup?.cells || s.cells;
  const diffs = setup(s)
    .map((d) => d.square)
    .concat(s.issue?.squares || []);
  const active = !!(s.game_id || s.draft);
  return `<div class="stack gap"><div class="between">
   <span class="pill ${tone}">${name}</span>
   <button class="link" type="button" data-do="diagnostics" aria-label="Last full reading and recorder details">${icon("info", 18)}<span id="readAge"></span></button>
   </div><p class="sub">${esc(desc)}</p>
   ${notices(s)}${flags(s)}${liveSummary(s)}
   <div class="twos"><div class="stack tight">
    ${
      cells
        ? `<div class="between">${player(flip ? s.players.white : s.players.black, !flip)}${link("flip", "Flip", "flip")}</div>
      ${board(cells, flip, s.last_move, diffs)}
      <div class="between">${player(flip ? s.players.black : s.players.white, flip)}<span class="caption">${s.rotated ? "Reversed board" : "White orientation"}</span></div>`
        : `<div class="card stack tight"><h2>Waiting for USB</h2><p class="sub">Keep the board connected while the phone checks all 64 squares.</p></div>`
    }
   </div><div class="stack gap">
   ${s.line.length ? `<div class="card stack tight"><div class="between"><span class="kicker">${savedTitle(s)}</span><span class="caption">${s.plies % 2 ? "Black" : "White"} to move</span></div><strong class="lastLine">${compactLine(s)}</strong></div>` : ""}
   ${
     setup(s).length
       ? trouble(
           setup(s)
             .map((d) => `${d.square} needs ${d.expected.toLowerCase()}`)
             .join(" · "),
         )
       : ""
   }
   ${s.issue?.squares?.length ? trouble("Check " + s.issue.squares.join(", ")) : ""}
   ${(s.issue || s.draft) && s.cells ? button("repair", "Correct the score", "", "secondary") : ""}
   ${s.phase === "setup" ? link("resume", "Already playing? Enter moves") : ""}
   ${!active && s.last_game_id ? item("game-" + s.last_game_id, "Replay last game", "View the saved score", "games") : ""}
   ${finishButton(s)}
   ${!active && !s.pending ? item("players", "Players", s.players.white + "  ·  " + s.players.black, "players") : ""}
   <div class="between">${link("keep", s.stay ? "Let screen sleep" : "Keep screen on")}${link("stop", "Disconnect", "plug")}</div>
  </div></div></div>`;
}

function home(s) {
  if (s.error) return `<div class="stack">${title("Recording stopped")}${trouble(s.error, "error")}</div>`;
  if (s.stalled)
    return `<div class="stack">${title("Pause play")}${trouble("The recorder isn’t responding. Keep the pieces in place. Check the last saved move when it recovers.", "error")}
      ${s.line?.length ? `<div class="card stack"><h2>Last saved moves</h2><strong>${compactLine(s)}</strong></div>` : ""}
      ${link("diagnostics", "Recorder information", "info")}${link("stop", "Disconnect", "plug")}</div>`;
  if (!s.phase) return `<p class="loading">Opening your ledger…</p>`;
  if (s.usb) return live(s);
  const available = s.devices.length > 0;
  const active = s.game_id || s.draft;
  return `<div class="stack">
  ${notices(s)}
  ${
    active
      ? `<div class="card stack gap"><div class="between"><h2>${savedTitle(s)}</h2><span class="pill wait">Paused</span></div>
      <p class="sub">${s.plies} half-moves saved. Reconnect with the pieces in place to continue.</p>
      ${s.line.length ? `<strong>${compactLine(s)}</strong>` : ""}${flags(s)}${finishButton(s)}</div>`
      : ""
  }
  <div class="hero card">
  ${!active ? art() : ""}
  <div class="heroCopy stack">
   <div class="stack tight"><h1>${available ? "Choose your board" : active ? "Reconnect the board" : "Connect your board"}</h1>
   <p class="sub">${available ? "Select the USB device that appeared when you plugged in your DGT." : "Plug your DGT into this unlocked phone with a USB data cable. Games are saved here, even offline."}</p></div>
   ${available ? s.devices.map((d, i) => button("connect-" + i, d.name, "usb")).join("") : button("refresh", "Check USB connection", "plug")}
   ${!s.hostCapable ? trouble("Android does not report USB host support on this device. You can still try a replay.") : ""}
  </div></div>
  <div class="stack gap">
   ${!active && !s.pending ? item("players", "Players", s.players.white + "  ·  " + s.players.black, "players") : ""}
   ${s.counts.games > 0 ? item("games", "Saved games", fmt(s.counts.games) + " on this phone", "games") : sample()}
  </div>
  <div class="${s.session ? "between" : "caption-line"}">${link("help", "Connection help", "info")}${s.session ? link("diagnostics", "Last USB session") : ""}</div>
 </div>`;
}

const boardReset = (g) => !g.live && g.termination === "pieces reset";
function gameLabel(g) {
  const notes = [];
  if (g.flags.length || g.draft) notes.push("Check score");
  else if (g.analysed) notes.push("Analysis saved");
  const style = notes.length ? "meta" : "kicker";
  if (boardReset(g)) notes.push("Board reset");
  return notes.length ? `<span class="${style}">${notes.join(" · ")}</span>` : "";
}
function gameResult(g, detail = false) {
  if (g.live) return "Open";
  if (g.result === "*") return boardReset(g) ? "No result" : detail ? "Open result" : "—";
  return !detail && g.result === "1/2-1/2" ? "½–½" : esc(g.result);
}

function library() {
  let content = games
    .map(
      (g) => `<button class="item stack tight" data-do="${g.live ? "board" : "game-" + g.id}">
  <span class="kicker">#${g.id} · ${esc(g.date)} · ${g.plies} half-move${g.plies === 1 ? "" : "s"}</span>
  <div class="row">
    <div class="copy stack tight">${player(g.white)}${player(g.black, true)}</div>
    <span class="result">${gameResult(g)}</span>${icon("right", 17)}
  </div>
  ${gameLabel(g)}
 </button>`,
    )
    .join("");
  return `<div class="stack">${title("Games", "Revisit the scores saved on this phone.")}
 ${content || `<div class="card stack tight"><h2>No recorded games yet</h2><p class="sub">Set up the pieces and wait for the board to say Ready to play. Recording begins with your first move.</p>${button("board", "Go to board", "board", "secondary")}</div>`}
 ${nextPage ? button("more", "Show older games", "", "secondary") : ""}
 ${sample()}${button("export-0", "Export full archive", "download", "secondary")}
 </div>`;
}

function review() {
  const pos = game.positions[step],
    final = step === game.positions.length - 1;
  const ctrl = (act, img, name, disabled = false, extra = "") =>
    `<button class="ctrl ${extra}" data-do="${act}" aria-label="${name}" ${disabled ? "disabled" : ""}>${icon(img)}</button>`;
  return `<div class="stack gap"><div class="between">
 ${link("games", "Games", "back")}<span class="kicker">${game.id ? "Game #" + game.id : "Example"}</span>${link("flip", "Flip", "flip")}
 </div>
 <div class="twos"><div class="stack tight">
 <div class="between">${player(flipped ? game.white : game.black, !flipped)}<span class="result">${gameResult(game, true)}</span></div>
 ${board(pos.cells, flipped, pos.uci)}
 <div class="between">${player(flipped ? game.black : game.white, flipped)}<span class="caption">${step ? `${Math.ceil(step / 2)}${step % 2 ? "." : "…"} ${esc(pos.san)}` : "Initial position"}</span></div>
 </div><div class="stack gap"><input type="range" id="trail" min="0" max="${game.positions.length - 1}" value="${step}" aria-label="Move in game">
 <div class="controls">${ctrl("first", "first", "Beginning", !step)}${ctrl("prev", "left", "Previous move", !step)}${ctrl("play", playing ? "pause" : "play", playing ? "Pause" : "Play", game.positions.length <= 1, "major")}${ctrl("next", "right", "Next move", final)}${ctrl("last", "last", "End", final)}</div>
 ${flags(game)}
 ${boardReset(game) ? `<p class="sub">Board reset. ${game.flags.length || game.draft ? "The original readings are in the archive." : "You can replay and analyse the saved moves."}</p>` : ""}
 <div id="quickReview">${postGame.content()}</div>
 <div class="card stack tight">
 <div class="between"><h3>${esc(game.event)}</h3><span class="caption">${game.id ? esc(game.date) : "Example"}</span></div>
 <div class="score">${game.positions
   .slice(1)
   .map(
     (p, i) =>
       `${i % 2 ? "" : `<span class="num">${1 + i / 2}.</span>`}<button data-do="go-${i + 1}" class="${i + 1 === step ? "selected" : ""}">${esc(p.san)}</button>`,
   )
   .join("")}</div>
 </div>
 ${game.draft ? trouble("Review the uncertain moves on the PC before exporting PGN.") : game.id ? button("export-" + game.id, "Save PGN", "download") : '<p class="caption">This example stays out of your library and backups.</p>'}
 </div></div></div>`;
}
function elapsedLabel(ms) {
  const seconds = Math.floor(ms / 1000);
  if (seconds < 1) return "<1 s";
  if (seconds < 60) return `${seconds} s`;
  return `${Math.floor(seconds / 60)} min` + (seconds % 60 ? ` ${seconds % 60} s` : "");
}
function archiveCheck(r) {
  if (!r.queued) return "";
  if (r.confirmedIn >= 0)
    return `The PC confirmed the last queued game in ${elapsedLabel(r.confirmedIn)} while the screen was off.`;
  if (r.caughtUpAfter >= 0) {
    const end = r.stopped ? "recording stopped" : "the screen came on";
    return `The PC confirmed the last queued game ${elapsedLabel(r.caughtUpAfter)} after ${end}.`;
  }
  return "No matching receipt yet for the last game queued in this period. Check Games on the PC.";
}
function screenCheck(s) {
  const r = s.screenCheck;
  if (!r) return "";
  return `<section class="powerReading stack tight">
   <div class="between"><h3>Last screen-off period</h3><strong>${esc(elapsedLabel(r.duration))}</strong></div>
   <div class="between"><span>USB reads</span><strong>${r.reads} · ${esc(elapsedLabel(r.usbGap))} max gap</strong></div>
   <div class="between"><span>Live PC replies</span><strong>${r.sharing ? `${r.replies} · ${esc(elapsedLabel(r.liveGap))} max gap` : "Sharing off"}</strong></div>
   ${r.queued || r.receipts ? `<div class="between"><span>Games queued</span><strong>${r.queued}</strong></div>
   <div class="between"><span>Archive receipts</span><strong>${r.receipts}</strong></div>` : ""}
   ${r.queued ? `<p class="sub">${esc(archiveCheck(r))}</p>` : ""}
   ${r.stopped ? '<p class="caption">Recording stopped before the screen came on.</p>' : ""}
   ${r.batterySaver ? '<p class="caption">Battery Saver was on during this period.</p>' : ""}
   ${r.meteredSaver ? '<p class="caption">Data Saver was on and Android marked the active Wi-Fi network as metered.</p>' : ""}
   ${r.blocked ? trouble("Android reported a Wi-Fi restriction during this period.") : ""}
   ${r.usbGap >= 10000 ? trouble("USB readings paused. Check the saved moves.") : ""}
   ${r.sharing && r.liveGap >= 15000 ? trouble("The live board fell behind. Check the archive receipt separately.") : ""}
   ${link("copyCheck", "Copy test summary")}
   <p class="caption">Copies counts, elapsed times and power settings. No moves, player names or network addresses.</p>
  </section>`;
}
function lockedPlay(s) {
  if (typeof s.unrestricted !== "boolean") return "";
  return `<section class="card stack gap">
   <h2>Play with the screen off</h2>
   ${screenCheck(s)}
   ${s.lowStandby ? trouble("Low Power Standby can pause USB and Wi-Fi even with background use allowed. Keep the screen on for this game.", "", link("keep", s.stay ? "Let screen sleep" : "Keep screen on")) : ""}
   ${s.restricted ? trouble("Android is restricting background use. Turn on Allow background usage for PlyKeep.") : ""}
   ${s.unrestricted && !s.restricted
     ? `<p class="sub">Battery use is unrestricted for PlyKeep. This can use more battery.</p>`
     : `<p class="sub">Try the current settings first. If updates pause on a Pixel, open <b>App battery usage</b>, tap the <b>Allow background usage</b> row and choose <b>Unrestricted</b>. This can use more battery.</p>`}
   ${link("batterySettings", "Open app info", "info")}
  </section>`;
}
function syncPage() {
  const s = state.sync;
  if (!s) return "";
  const sharing = liveSharing(s);
  return `<div class="stack">
 ${title("Sync with Windows", "Your phone keeps the original, including the raw board readings.")}
 <section class="card stack">
  ${
    s.host
      ? `<div class="between"><span class="pill">Paired</span><strong>${esc(s.host)}</strong></div>
  <div class="between">${link("pair", "Pair again", "qr")}${link("forget", "Forget PC")}</div>`
      : `<h2>Pair your PC</h2>
  <ol class="step-list">
  <li><span>Join the same home Wi-Fi as your Windows PC.</span></li>
  <li><span>Open PlyKeep on the PC and select <b>Sync an Android phone</b>.</span></li>
  <li><span>Enable the receiver, show the pairing code and scan it here.</span></li>
  </ol>${button("pair", s.busy ? "Pairing…" : "Scan pairing code", "qr")}`
  }
 </section>
 ${
   s.host && sharing
     ? `<section class="card stack gap">
  <h2>Live board</h2>
  <button class="live-toggle between" type="button" role="switch" aria-checked="${s.liveEnabled}" aria-label="Share live board" data-do="${s.liveEnabled ? "liveOff" : "liveOn"}" ${liveChanging ? "disabled" : ""}>
   <span>Share live board</span><span class="toggle-value">${s.liveEnabled ? "On" : "Off"}</span>
  </button>
  <span class="pill ${sharing.active ? "" : "idle"}">${esc(sharing.name)}</span>
  <p class="sub">${esc(sharing.detail)}</p>
  ${state.liveAge >= 0 ? '<p class="caption" id="pcReply"></p>' : ""}
  <p class="caption">Shares the last confirmed position and moves while recording. The full saved game archive transfers separately.</p>
  ${s.liveEnabled && !s.permission ? button("liveOn", "Allow live board access", "sync", "secondary") : ""}
 </section>`
     : ""
 }
 ${
   s.host
     ? `<section class="card stack gap"><h2>Saved game archive</h2>
  <span class="pill ${s.pending || s.busy ? "wait" : "idle"}">${s.busy ? "Transferring…" : s.pending ? "Queued" : "Archive transfer"}</span>
  <p class="sub">${esc(s.message)}</p>
  ${s.last ? `<p class="caption">Last archive receipt · ${esc(new Date(s.last).toLocaleString())}</p>` : ""}
  ${!s.permission && !sharing ? trouble("Allow local network access to transfer on Wi-Fi.") : ""}
  ${button("sync", s.permission ? "Sync archive now" : "Allow local access", "sync")}
  <p class="caption">Keep PlyKeep open on your PC. The first transfer sends your history. Android then queues new games and raw readings. Transfers are encrypted over Wi-Fi.</p>
 </section>`
     : ""
 }
 ${lockedPlay(state)}
 <section class="card stack gap"><h2>Transfer by file</h2>
 <p class="sub">Save a copy to your phone. Move it to the PC, close PlyKeep and run <b>Import Phone Games.cmd</b>.</p>
 ${button("export-0", "Export full archive", "download", "secondary")}</section>
 ${link("diagnostics", "Recorder information", "info")}
 </div>`;
}
function modal(name, body, submit = "", action = null) {
  pausedForModal = true;
  sheet.innerHTML = `<form id="form" class="stack"><div class="between"><h2>${esc(name)}</h2><button class="close" type="button" aria-label="Close" data-do="close">${icon("close")}</button></div>
 ${body}<p id="problem" class="notice error" hidden role="alert"></p>
 ${submit ? `<button type="submit" class="btn">${esc(submit)}</button>` : ""}</form>`;
  $("form").onsubmit = async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = Object.fromEntries(new FormData(form));
    const save = form.querySelector("button[type=submit]");
    if (save?.disabled) return;
    if (save) save.disabled = true;
    try {
      if (action) await action(data);
      // A delayed save must not dismiss a different sheet opened in the meantime.
      if (!form.isConnected || !sheet.open) return;
      sheet.close();
      await poll();
    } catch (error) {
      if (form.isConnected && sheet.open && $("problem")) {
        $("problem").hidden = false;
        $("problem").textContent = error.message;
      }
    } finally {
      if (save) save.disabled = false;
    }
  };
  if (!sheet.open) sheet.showModal();
}
sheet.addEventListener("close", () => {
  pausedForModal = false;
  sheet.replaceChildren();
});
const input = (name, label, value, max = 255) =>
  `<label class="field">${esc(label)}<input autocomplete="off" type="text" name="${name}" value="${esc(value)}" maxlength="${max}" required></label>`;
function players() {
  const p = state.players;
  modal(
    "Players",
    input("white", "White", p.white) +
      input("black", "Black", p.black) +
      input("event", "Event", p.event) +
      `<div class="formGrid">${input("site", "Location", p.site)}${input("round", "Round", p.round)}</div><p class="caption">Used for new games on this phone. Saved scores stay unchanged.</p>`,
    "Save players",
    (d) => call("players", d),
  );
}
function finish() {
  const s = state;
  modal(
    "Finish this game?",
    `<p class="sub">${esc(s.players.white)} · ${esc(s.players.black)}</p>
 ${s.line?.length ? `<strong>${compactLine(s)}</strong>` : ""}
 ${s.draft || s.issue ? trouble("Some readings are uncertain. Check the saved score on the PC.") : ""}
 <label class="field">Result<select name="result" required>
 <option value="" disabled selected>Choose a result</option>
 <option value="1-0">White wins</option><option value="0-1">Black wins</option>
 <option value="1/2-1/2">Draw</option><option value="*">No result</option></select></label>
 <p class="sub">This closes the score. To start another game, reset the pieces and wait for a fresh reading.</p>`,
    "Save game",
    async ({ result }) => {
      const id = await call("finish", {
        game_id: s.game_id,
        revision: s.revision,
        draft_key: s.draft_key,
        result,
      });
      flash("Game #" + id + " saved.");
      // Finish is below the board. Bring the result and next steps into view.
      if (route === "board") window.scrollTo(0, 0);
    },
  );
}
function correct(mode) {
  const s = state,
    fix = mode === "repair";
  modal(
    fix ? "Correct the score" : "Resume a game",
    `<p class="sub">${fix ? "Keep the moves up to the last correct position." : "Enter the moves from the start."} The final position must match every square.</p>
 ${fix ? `<div class="caption">${compactLine(s)}</div><label class="field">Half-moves to take back<input name="rollback" type="number" required min="0" max="${s.plies}" value="${s.issue?.plies || 0}"></label>` : ""}
 <label class="field">${fix ? "Replacement moves, if needed" : "Moves played"}<textarea name="moves" autocapitalize="off" autocomplete="off" spellcheck="false" rows="3" maxlength="3000" placeholder="e4 e5 Nf3" ${fix ? "" : "required"}></textarea></label>
 <p class="caption">Space-separated SAN or UCI, without move numbers. The journal keeps the previous moves.</p>`,
    fix ? "Check and apply" : "Check and resume",
    ({ moves, rollback }) =>
      call(mode, {
        cells: s.cells,
        game_id: s.game_id,
        revision: s.revision,
        draft_key: s.draft_key,
        moves,
        rollback: Number(rollback || 0),
      }),
  );
}

function help() {
  const found = state.unsupported || [];
  modal(
    "Connect by USB",
    `${
      found.length
        ? trouble(
            "Android sees an unsupported USB device. Compare these codes before and after plugging in the board. No data was sent to it.",
          ) + found.map((value) => `<code>${esc(value)}</code>`).join("<br>")
        : !state.devices.length && state.hostCapable
          ? trouble("Android sees no USB device. Check the data cable and adapter first.")
          : ""
    }
 <ol class="step-list">
 <li><span>Unlock the phone. Plug in a USB-C data cable. If the board stays off, try a USB-C OTG adapter with DGT’s original data cable.</span></li>
 <li><span>Close other board apps. Choose the USB device that appeared, then allow access and alerts.</span></li>
 <li><span>Set up all 32 pieces. Wait for <b>Ready to play</b> before moving. Start with the phone 1 m from the board.</span></li>
 <li><span>To save a result, tap <b>Finish game</b> before resetting. Checkmate can end the game automatically.</span></li>
 <li><span>For an unfinished game, return all pieces to the start and wait for <b>Ready to play</b>. The phone saves the moves without a result.</span></li>
 </ol>
 ${trouble("First use? Play a short game with the screen locked and compare the saved moves with a written score.")}
 ${button("retry", "Check USB connection", "plug")}`,
  );
}
function powerReading(s) {
  const p = s.session;
  if (!p) return "";
  const sec = Math.max(0, p.seconds || 0),
    min = Math.floor(sec / 60);
  const duration =
    min >= 60 ? `${Math.floor(min / 60)} h ${min % 60} min` : min ? `${min} min ${sec % 60} s` : `${sec} s`;
  const battery = (level) => (Number.isInteger(level) ? `${level}%` : "Unknown");
  const label = p.state === "active" ? "USB session" : "Last USB session";
  const detail =
    p.state === "interrupted"
      ? "Recording was interrupted. These are the last saved readings."
      : p.external
        ? "External power was connected during this session."
        : "The change includes the screen and other phone activity.";
  return `<section class="powerReading stack tight">
    <div class="between"><h3>${label}</h3><strong>${esc(duration)}</strong></div>
    <div class="between"><span>Phone battery</span><strong>${esc(battery(p.start))} → ${esc(battery(p.last))}</strong></div>
    <p class="caption">${esc(detail)}</p></section>`;
}
function recorderInfo(s) {
  return `<span class="pill ${s.stalled ? "wait" : s.usb ? "" : "idle"}">${s.stalled ? "Recorder not responding" : s.usb ? "USB connected" : "USB disconnected"}</span>${powerReading(s)}${evidence()}
 <p class="caption">Battery · ${s.battery < 0 ? "Unavailable" : s.battery + "%"} · ${s.alerts ? "Alerts on" : "Alerts off"}</p>`;
}
function showLicences() {
  const files = [
    ["PlyKeep", "plykeep"],
    ["GNU GPL version 3", "license"],
    ["Stockfish.js and network", "stockfish"],
    ["python-chess", "python-chess"],
    ["Android libraries", "android"],
  ];
  modal(
    "Open-source licences",
    '<p class="caption">These notices are stored on this phone. PlyKeep is distributed under GPLv3, without warranty.</p>' +
      files.map(([name, file]) =>
        '<details class="licence"><summary>' + name + '</summary><pre tabindex="0" aria-label="' +
        name + ' licence">Loading…</pre></details>'
      ).join(""),
  );
  sheet.scrollTop = 0;
  sheet.querySelectorAll(".licence").forEach((item, index) => {
    item.addEventListener("toggle", async () => {
      if (!item.open || item.dataset.loaded) return;
      item.dataset.loaded = "1";
      const text = item.querySelector("pre");
      try {
        const result = await fetch("notices/" + files[index][1] + ".txt");
        if (!result.ok) throw new Error();
        text.textContent = await result.text();
      } catch {
        text.textContent = "Unable to load this notice. See the assets/notices folder in the APK.";
        delete item.dataset.loaded;
      }
    });
  });
}
function diagnostics() {
  modal(
    "Recorder",
    `<div class="stack" id="recorderInfo">${recorderInfo(state)}</div>
 ${button("alerts", "Notification settings", "", "secondary")}${button("keep", state.stay ? "Let screen sleep" : "Keep screen on", "", "secondary")}
 <p class="caption">PlyKeep ${esc(state.version)} · Local recording<br>Uses python-chess and Colin M. L. Burnett’s pieces, Chaquopy, usb-serial-for-android and ZXing. Local analysis by Stockfish.js 19 Lite (GPLv3).</p>
 ${link("licences", "Open-source licences", "info")}`,
  );
}
function stopPlaying() {
  clearInterval(playing);
  playing = 0;
}
function jump(n) {
  step = Math.max(0, Math.min(n, game.positions.length - 1));
  if (step === game.positions.length - 1) stopPlaying();
  draw(true);
}
function renderTabs() {
  $("tabs").innerHTML = [
    ["board", "Board"],
    ["games", "Games"],
    ["clock", "Clock"],
    ["syncTab", "Sync"],
  ]
    .map(([id, name]) => {
      const selected = (route === "review" ? "games" : route) === id;
      return `<button class="tab${selected ? " selected" : ""}" data-do="${id}" ${selected ? 'aria-current="page"' : ""}><span>${icon(id === "syncTab" ? "sync" : id, 23)}</span>${name}</button>`;
    })
    .join("");
}
function draw(force = false) {
  const s = state;
  $("battery").classList.toggle("low", s.battery >= 0 && s.battery <= 20);
  if ($("battery").dataset.level !== String(s.battery)) {
    $("battery").dataset.level = String(s.battery);
    $("battery").innerHTML =
      s.battery >= 0
        ? `${s.battery}% <svg width="24" height="15" viewBox="0 0 25 15" aria-hidden="true"><rect x="1" y="2" width="20" height="11" rx="3" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M23 5v5" stroke="currentColor" stroke-width="2"/><rect x="3" y="4" width="${(16 * s.battery) / 100}" height="7" rx="1.5" fill="currentColor"/></svg>`
        : icon("info");
  }
  if (sheet.open && $("recorderInfo")) $("recorderInfo").innerHTML = recorderInfo(s);
  if (pausedForModal && !force) return;
  if (!force && (route === "review" || route === "games")) return;
  let html =
    route === "review"
      ? review()
      : route === "games"
        ? library()
        : route === "syncTab"
          ? syncPage()
          : home(s);
  if (html !== lastRender || force) {
    lastRender = html;
    page.innerHTML = html;
    if (route === "review") {
      $("trail").onchange = (e) => {
        stopPlaying();
        jump(Number(e.target.value));
      };
    }
  }
  // A changing age must not interrupt a press or discard the chessboard.
  const reply = $("pcReply");
  if (reply && s.liveAge >= 0) {
    const text = `Last live reply · ${elapsedLabel(s.liveAge)} ago`;
    if (reply.textContent !== text) reply.textContent = text;
  }
  const age = $("readAge");
  if (age) {
    const text = s.dump_age == null ? "Board info" : readAge(s);
    if (age.textContent !== text) age.textContent = text;
  }
}
async function navigate(next, id = 0) {
  stopPlaying();
  postGame.stop();
  if (next === "review") {
    game = await call("game", { id });
    step = 0;
    flipped = false;
  }
  if (next === "games") {
    games = await call("games");
    lastLibrary = state.library;
    nextPage = games.length === 40;
  }
  route = next;
  renderTabs();
  draw(true);
  window.scrollTo(0, 0);
}
async function poll() {
  if (reading || document.hidden) return;
  reading = true;
  try {
    const s = await call("state");
    const previous = state;
    state = s;
    postGame.observe(true, previous);
    if (route === "games" && lastLibrary !== s.library && !pausedForModal) {
      const update = await call("games");
      if (route === "games") {
        games = update;
        lastLibrary = s.library;
        nextPage = games.length === 40;
        draw(true);
      }
    } else draw();
  } catch (error) {
    postGame.observe(false, state);
    if (route === "board") {
      // A timed-out bridge call must never leave the last "Recording" badge on screen.
      lastRender = "";
      page.innerHTML = trouble(
        state.usb
          ? "Pause play. Waiting for the recorder to respond. Check the last move before continuing."
          : error.message,
        "error",
      );
    }
  } finally {
    reading = false;
  }
}
async function act(what) {
  const [task, arg] = what.split("-");
  switch (task) {
    case "analyse":
      return postGame.start();
    case "reviewPGN":
      return call("export", { id: game.id, analysed: true });
    case "stopReview":
    case "hideReview":
      postGame.stop();
      return postGame.paint();
    case "moment":
      stopPlaying();
      jump(Number(arg));
      document.querySelector(".board")?.scrollIntoView({ block: "start", behavior: "smooth" });
      return;
    case "board":
    case "games":
    case "syncTab":
      return navigate(task);
    case "game":
      return navigate("review", Number(arg));
    case "example":
      return navigate("review", 0);
    case "more": {
      const part = await call("games", { before: games.at(-1).id });
      games.push(...part);
      nextPage = part.length === 40;
      draw(true);
      return;
    }
    case "close":
      sheet.close();
      return;
    case "players":
      return players();
    case "help":
      return help();
    case "licences":
      return showLicences();
    case "diagnostics":
      return diagnostics();
    case "finish":
      return finish();
    case "repair":
    case "resume":
      return correct(task);
    case "connect":
      await call("connect", { key: state.devices[Number(arg)].key });
      break;
    case "retry":
      sheet.close(); // falls through
    case "refresh":
      await call("refresh");
      await poll();
      if (!state.devices.length && !sheet.open) help();
      return;
    case "stop":
      return modal(
        "Disconnect USB?",
        `<p>Board readings will stop. An unfinished game stays open with a gap until you reconnect or finish it.</p>`,
        "Disconnect",
        () => call("disconnect"),
      );
    case "forget":
      return modal(
        "Forget this PC?",
        `<p>Automatic transfers will stop. Games already saved on either device will stay there.</p>`,
        "Forget PC",
        () => call("forget"),
      );
    case "export":
      if (arg === "0")
        return modal(
          "Export the full archive?",
          `<p>Includes player names, games, unfinished scores and raw USB history. Choose a private location for the file.</p>`,
          "Choose location",
          () => call("export", { id: 0 }),
        );
      await call("export", { id: Number(arg) });
      return;
    case "play":
      if (playing) {
        stopPlaying();
        draw(true);
        return;
      }
      if (step === game.positions.length - 1) step = 0;
      playing = setInterval(() => jump(step + 1), 1000);
      draw(true);
      return;
    case "flip":
      if (route === "review") flipped = !flipped;
      else liveFlip = !liveFlip;
      draw(true);
      return;
    case "next":
    case "prev":
    case "first":
    case "last":
    case "go":
      stopPlaying();
      jump(
        { next: step + 1, prev: step - 1, first: 0, last: game.positions.length - 1, go: Number(arg) }[task],
      );
      return;
    case "liveOn":
    case "liveOff":
      if (liveChanging) return;
      liveChanging = true;
      draw(true);
      try {
        await call(task);
      } finally {
        liveChanging = false;
        draw(true);
      }
      await poll();
      return;
    case "keep":
    case "batterySettings":
    case "alerts":
      if (sheet.open) sheet.close(); // falls through
    case "clear":
    case "copyCheck":
    case "clock":
    case "pair":
    case "sync":
      await call(task);
      break;
  }
  await poll();
}
document.addEventListener("change", (e) => {
  if (route === "review" && e.target.id === "plotStep") {
    stopPlaying();
    jump(Number(e.target.value));
  }
});
document.addEventListener("click", (e) => {
  const target = e.target.closest("button[data-do]");
  if (!target || target.disabled) return;
  act(target.dataset.do).catch((error) => flash(error.message));
});
window.ledgerBack = () => {
  if (sheet.open) {
    sheet.close();
    return true;
  }
  if (route === "board") return false;
  navigate(route === "review" ? "games" : "board").catch((e) => flash(e.message));
  return true;
};
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    postGame.suspend();
    if (playing) {
      stopPlaying();
      draw(true);
    }
  } else {
    poll().then(() => postGame.paint());
  }
});
renderTabs();
poll();
setInterval(poll, 720);
