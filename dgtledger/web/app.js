"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch],
  );
const START = "rnbqkbnrpppppppp................................PPPPPPPPRNBQKBNR";
const names = { p: "pawn", n: "knight", b: "bishop", r: "rook", k: "king", q: "queen" };
const sources = {
  board: "USB",
  sample: "Example",
  import: "Imported",
  correction: "Corrected",
  bridge: "Recorder",
};
const paths = {
  plug: "M8 3v5m8-5v5M5 8h14v3a7 7 0 0 1-14 0zM12 18v3",
  flip: "M3 7h16m-5-4 5 4-5 4M21 17H5m5-4-5 4 5 4",
  enlarge: "M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6",
  first: "M5 5v14m13-14-8 7 8 7",
  prev: "m15 5-7 7 7 7",
  next: "m9 5 7 7-7 7",
  last: "M19 5v14M6 5l8 7-8 7",
  close: "m6 6 12 12M18 6 6 18",
  plus: "M5 12h14M12 5v14",
  download: "M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4",
  upload: "M12 16V3m-5 5 5-5 5 5M4 16v4h16v-4",
  play: "M7 4v16l13-8z",
  stop: "M5 5h14v14H5z",
  edit: "m15 5 4 4M4 20l5-1 12-12-4-4L5 15z",
  wifi: "M3 9a14 14 0 0 1 18 0M6 13a9 9 0 0 1 12 0m-9 4a5 5 0 0 1 6 0m-3 3h.01",
  phone: "M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2M10 5h4M11 19h2",
  refresh: "M20 8a9 9 0 1 0 0 8M20 3v6h-6",
  chart: "M3 4v16h18M6 15l5-6 4 3 5-7",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  back: "M20 12H4m6 6-6-6 6-6",
  lock: "M5 10h14v11H5zm3 0V7a4 4 0 0 1 8 0v3m-4 4v3",
  bookmark: "M6 3h12v18l-6-4-6 4z",
  check: "m4 12 5 5L20 6",
  stack: "m12 3 10 5-10 5L2 8zm-10 9 10 5 10-5M2 16l10 5 10-5",
};
const icon = (name, big = false) =>
  `<svg aria-hidden="true" class="icon ${big ? "big" : ""}" viewBox="0 0 24 24"><path d="${paths[name]}"/></svg>`;
const btn = (action, label, graphic = "", extra = "", props = "") =>
  `<button type="button" data-action="${action}" class="btn ${extra}" ${props}>${graphic ? icon(graphic) : ""}${esc(label)}</button>`;
const link = (act, label, graphic = "") =>
  `<button class="link" type="button" data-action="${act}">${graphic ? icon(graphic) : ""}${esc(label)}</button>`;
const task = (act, label, caption, graphic, href = "") =>
  `<${href ? "a" : "button"} class="task" ${href ? 'href="' + href + '" target="_blank" rel="noopener"' : 'type="button" data-action="' + act + '"'}>${icon(graphic)}<span><strong>${esc(label)}</strong><small>${esc(caption)}</small></span>${icon("next")}</${href ? "a" : "button"}>`;
const tag = (text, style = "") => `<span class="tag ${style}">${esc(text)}</span>`;
const result = (r) => ({ "*": "Open result", "1/2-1/2": "½–½", "1-0": "1–0", "0-1": "0–1" })[r] || r;
const wasReset = (g) => !g.live && g.termination === "pieces reset";
const gameResult = (g) => (wasReset(g) && g.result === "*" ? "No result" : result(g.result));
const halfMoves = (n) => n + (n === 1 ? " half-move" : " half-moves");
const positionName = (p) => (p === 0 ? "Start" : `Ply ${p}`);
const main = $("main"),
  modal = $("modal");
let state = null,
  route = "",
  game = null,
  ply = 0,
  flip = false,
  tab = "moves",
  games = [],
  usb = [],
  seen = 0,
  noticeTimer,
  loading = 0;
let overlayData = {},
  busy = false,
  filter = "",
  by = "",
  lastPhase = "",
  showArrow = false;
let opener = null,
  activeButton = null,
  branch = null,
  queryVersion = 0,
  searchDelay,
  hasMore = false;
let includeRoutine = false,
  activityRows = [],
  earlier = false;
let evaluationRequest = null;
// Unsaved text belongs to this tab only. A new editor gets its own draft object
// so a delayed save cannot clear a newer edit to the same position.
const pausedNotes = new Set();
let sensorKeys = null,
  readingReturn = null,
  squareCheck = null;
function stopEvaluation() {
  evaluationRequest?.abort();
  evaluationRequest = null;
}
function rememberFocus() {
  const el = activeButton || document.activeElement;
  if (!el || el === document.body || el.closest("dialog")) return null;
  const key = el.dataset.action;
  const area = (e) =>
    e.closest("#moves,.saved,.turns,.notice,.controls,header,.game-card,.notes,.branch-head,main")?.className;
  const region = area(el),
    inScore = el.closest("#moves") && key === "jump";
  const plyRef = el.dataset.ply,
    index = el.dataset.index;
  return () => {
    if (modal.open) return;
    let target = el.isConnected && !el.disabled ? el : null;
    if (!target && el.matches(".game-card"))
      target = [...main.querySelectorAll(".game-card")].find((x) => x.dataset.id === el.dataset.id);
    if (!target && inScore) target = main.querySelector('#moves button[tabindex="0"]');
    if (!target && key)
      target = [...document.querySelectorAll('[data-action="' + key + '"]')].find(
        (x) =>
          x.dataset.ply === plyRef &&
          x.dataset.index === index &&
          area(x) === region &&
          !x.closest("dialog") &&
          !x.disabled,
      );
    if (!target && el.id) target = $(el.id);
    const opposite = {
      prev: "next",
      next: "prev",
      first: "next",
      last: "prev",
      "branch-next": "branch-prev",
      "branch-prev": "branch-next",
      line: "branch-next",
      "exit-line": "line",
      quick: "cancel",
      deep: "cancel",
      cancel: "analysis",
      jump: "moves",
      "note-line": "note",
      "resume-note": "note",
      "phone-start": "phone-invite",
      "phone-cancel": "phone-invite",
    };
    if (!target && opposite[key]) target = main.querySelector('[data-action="' + opposite[key] + '"]');
    if (target && !target.disabled) {
      target.focus({ preventScroll: true });
      const rect = target.getBoundingClientRect();
      if (inScore || target.closest(".saved") || rect.top < 0 || rect.bottom > innerHeight)
        target.scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  };
}
function scrollRegions() {
  for (const region of main.querySelectorAll(".notes,#moves:not(:has(button)),#phone-live-moves")) {
    if (region.scrollHeight > region.clientHeight) {
      region.tabIndex = 0;
      region.setAttribute("role", "region");
      region.setAttribute("aria-label", region.id.endsWith("moves") ? "Recorded moves" : "Notes and score");
    } else {
      for (const attr of ["tabindex", "role", "aria-label"]) region.removeAttribute(attr);
    }
  }
}
window.addEventListener("resize", scrollRegions);
function note(text, keepOnNavigation = false) {
  $("toast").dataset.keep = String(keepOnNavigation);
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => ($("toast").hidden = true), 4800);
}
function fail(err) {
  if (modal.open && $("form-error")) {
    $("form-error").hidden = false;
    $("form-error").textContent = err.message;
  } else note(err.message);
}
function actionHeaders() {
  // Bind mutations to the page or form that produced them, even after a fresh poll.
  const session = modal.open ? modal.dataset.session : main.dataset.session;
  return { "X-Ledger": "1", "X-DGT-Session": session || "" };
}
async function api(path, data, signal) {
  const config = { headers: { "X-Ledger": "1" } };
  if (path !== "state" && state) config.headers["X-DGT-Session"] = state.session;
  if (data === undefined) config.signal = AbortSignal.timeout(20000);
  if (path === "state") config.signal = AbortSignal.timeout(2600);
  if (path.endsWith("/readings")) config.signal = AbortSignal.timeout(90000);
  if (path.includes("/line/") || path.endsWith("/try")) config.signal = AbortSignal.timeout(3500);
  if (signal) config.signal = AbortSignal.any([signal, config.signal ?? AbortSignal.timeout(16000)]);
  if (data !== undefined) {
    config.method = "POST";
    config.headers = actionHeaders();
    config.headers["Content-Type"] =
      typeof data === "string" ? "text/plain;charset=UTF-8" : "application/json";
    config.body = typeof data === "string" ? data : JSON.stringify(data);
  }
  let res;
  try {
    res = await fetch("/api/" + path, config);
  } catch {
    throw Error("Recorder unavailable. Check the app or SSH tunnel.");
  }
  if (!res.ok) {
    let error = await res.json().catch(() => ({}));
    let msg = error.detail;
    if (Array.isArray(msg)) msg = msg.map((t) => t.loc.at(-1) + " — " + t.msg).join(". ");
    throw Error(msg || `Request failed (${res.status}). Check the recorder.`);
  }
  return res.json();
}
function go(hash) {
  if (location.hash === "#" + hash) navigate().catch(fail);
  else location.hash = hash;
}
const player = (name, white, side = "") =>
  `<div class="player"><span class="pip ${white ? "white" : ""}" aria-hidden="true"></span><span class="name" title="${esc(name)}">${esc(name)}</span><small>${esc(side)}</small></div>`;
const square = (i) => "abcdefgh"[i % 8] + (8 - Math.floor(i / 8));
const idx = (s) => (8 - Number(s[1])) * 8 + s.charCodeAt(0) - 97;
function arrow(uci, rotated) {
  if (!uci) return "";
  const point = (s) => {
    let i = idx(s);
    if (rotated) i = 63 - i;
    return [(i % 8) * 100 + 50, Math.floor(i / 8) * 100 + 50];
  };
  const [x, y] = point(uci.slice(0, 2)),
    [tx, ty] = point(uci.slice(2, 4));
  const d = Math.hypot(tx - x, ty - y);
  return `<svg class="arrows" viewBox="0 0 800 800" aria-hidden="true"><g opacity=".82" fill="#116c55" transform="translate(${x} ${y}) rotate(${(Math.atan2(ty - y, tx - x) * 180) / Math.PI})"><path d="M0 -9H${d - 40}V-26L${d - 6} 0 ${d - 40} 26V9H0Z" stroke="#e9fff7" stroke-width="2"/></g></svg>`;
}
function board(cells, rotated = false, last = "", changes = [], suggestion = "", mini = false, trial = null) {
  const squares = [];
  for (let v = 0; v < 64; v++) {
    const i = rotated ? 63 - v : v,
      s = square(i),
      symbol = cells[i],
      dark = (v + Math.floor(v / 8)) % 2;
    const white = symbol === symbol.toUpperCase();
    const label =
      s +
      (symbol === "." ? " empty" : (white ? " white " : " black ") + names[symbol.toLowerCase()]) +
      (changes.includes(s) ? ", check square" : "");
    const isLast = last && (last.substring(0, 2) === s || last.substring(2, 4) === s);
    const piece =
      symbol === "."
        ? ""
        : `<img draggable="false" src="/piece/${white ? "w" : "b"}${symbol.toUpperCase()}.svg" alt="">`;
    const target = trial?.selected && trial.legal.some((m) => m.startsWith(trial.selected + s));
    const classes =
      "sq" +
      (dark ? " dark" : "") +
      (isLast ? " last" : "") +
      (changes.includes(s) ? " changed" : "") +
      (target ? (piece ? " capture" : " target") : "");
    const title = label + (target ? ", legal destination" : "");
    const content =
      piece +
      (!mini && v % 8 === 0 ? "<b>" + s[1] + "</b>" : "") +
      (!mini && v >= 56 ? "<i>" + s[0] + "</i>" : "");
    if (trial) {
      squares.push(
        `<button type="button" data-action="square" data-index="${s}" aria-label="${title}" aria-pressed="${s === trial.selected}" class="${classes}" title="${title}" tabindex="${s === trial.cursor ? 0 : -1}">${content}</button>`,
      );
    } else {
      squares.push(
        `<span class="${classes}" ${mini ? "" : 'role="img" aria-label="' + title + '" title="' + title + '"'}>${content}</span>`,
      );
    }
  }
  return `<div class="board" ${mini ? 'aria-hidden="true"' : 'role="group" aria-label="Chessboard, ' + (rotated ? "Black" : "White") + ' at bottom"'}>${squares.join("")}${arrow(suggestion, rotated)}</div>`;
}
function controls(g) {
  const n = g.moves.length;
  const step = (act, label, disabled) =>
    `<button type="button" data-action="${act}" aria-label="${label}" title="${label}" ${disabled ? "disabled" : ""}>${icon(act)}</button>`;
  return `<div class="controls">${step("first", "Start position", !ply)}${step("prev", "Previous move", !ply)}<output>${ply} / ${n}</output>${step("next", "Next move", ply === n)}${step("last", "Final position", ply === n)}${step("flip", "Flip board", false)}</div>`;
}
function stage(g, live) {
  const exploring = !live && branch && !state.blocked;
  const trial = exploring && branch.manual ? branch : null;
  const players = g || state.players,
    p = exploring ? branch.positions[branch.step] : g?.positions[live ? g.moves.length : ply];
  const cells = live ? state.setup?.cells || state.cells || p?.cells || START : p.cells;
  const t = live ? (state.cells ? "Sensor position" : g ? "Last saved position" : "Setup preview") : "";
  const mark = live ? state.issue?.squares || state.setup?.differences.map((d) => d.square) || [] : [];
  const ended =
    !live &&
    !exploring &&
    ply === g.moves.length &&
    (g.result !== "*" ||
      wasReset(g) ||
      p.san.endsWith("#") ||
      (g.analysis?.positions[ply]?.result && g.analysis.positions[ply].result !== "*"));
  const who = live || ended || trial?.termination || p?.san?.endsWith("#") ? "" : p.fen.split(" ")[1];
  const engine = trial
    ? trial.selected
      ? ""
      : trial.evaluation?.position?.best
    : exploring
      ? branch.positions[branch.step + 1]?.uci
      : !live && tab === "analysis" && showArrow && !state.blocked
        ? g.analysis?.positions[ply]?.best
        : "";
  return `<section class="stage ${live ? "" : "review-stage"}" aria-label="Position">
    ${exploring ? `<div class="line branch-head">${tag(trial?.practice ? "Practice" : trial ? "Try moves" : "Suggested line", "good")}${link("exit-line", "Return to game", "back")}</div>` : ""}
    ${player(flip ? players.white : players.black, flip, t || (who === (flip ? "w" : "b") ? "To move" : ""))}
    ${board(cells, flip, p?.uci, mark, engine, false, trial?.practice && trial.step ? null : trial)}
    <div class="line">${player(flip ? players.black : players.white, !flip, who === (flip ? "b" : "w") ? "To move" : "")}
    ${live || trial?.practice ? '<button type="button" class="flat" data-action="flip" title="Flip board" aria-label="Flip board">' + icon("flip") + "</button>" : ""}</div>
    ${live || trial?.practice ? "" : exploring ? branchControls() : controls(g)}
  </section>`;
}
function branchControls() {
  const last = branch.manual ? branch.history.length : branch.positions.length - 1;
  return `<div class="controls">
    <button data-action="branch-prev" aria-label="Previous variation move" ${branch.step === 0 ? "disabled" : ""}>${icon("prev")}</button>
    <output>${branch.step} / ${last}</output>
    <button data-action="branch-next" aria-label="Next variation move" ${branch.step === last ? "disabled" : ""}>${icon("next")}</button>
    <button data-action="flip" aria-label="Flip board">${icon("flip")}</button>
  </div>`;
}
function moveText(g, p) {
  if (!p) return "Starting position";
  const info = g.positions[p - 1].fen.split(" ");
  return info[5] + (info[1] === "b" ? "... " : ". ") + g.positions[p].san;
}
function scoreList(g, live = false) {
  if (!g) return "";
  const rows = [];
  for (let i = 1; i <= g.moves.length; i++) {
    const fields = g.positions[i - 1].fen.split(" "),
      w = fields[1] === "w",
      num = fields[5];
    if (w || !rows.length) rows.push({ num, w: "<span></span>", b: "<span></span>" });
    const label = esc(g.positions[i].san),
      isCurrent = i === (live ? g.moves.length : ply);
    const annotation = g.annotations?.[i];
    const hint = annotation
      ? `<span class="swing" aria-label="${annotation.starred ? "Bookmarked" : "Has note"}">${annotation.starred ? "★" : "✎"}</span>`
      : !state.blocked && g.analysis?.positions[i]?.swing >= 10
        ? '<span class="swing" aria-label="Score drop">●</span>'
        : "";
    rows.at(-1)[w ? "w" : "b"] = live
      ? `<strong>${label}</strong>`
      : `<button data-action="jump" data-ply="${i}" tabindex="${i === (ply || 1) ? 0 : -1}" class="${isCurrent ? "on" : ""}" aria-current="${isCurrent ? "step" : "false"}" aria-label="${esc(moveText(g, i))}${annotation?.starred ? ", bookmarked" : annotation ? ", note" : ""}">${label}${hint}</button>`;
  }
  return `<div class="moves" id="moves">${rows.map((r) => `<div class="move-row"><span>${r.num}.</span>${r.w}${r.b}</div>`).join("")}</div>`;
}
const titleRow = (title, kicker, actions = "") =>
  `<div class="line hero"><div>${kicker ? '<div class="eyebrow">' + esc(kicker) + "</div>" : ""}<h1>${esc(title)}</h1></div><div class="row wrapline">${actions}</div></div>`;
function flagBox(g) {
  if (!g) return "";
  const flags = g.flags || [];
  if (flags.length || g.draft) {
    const check = wasReset(g) ? "Board reset · Check this score" : "Check this score";
    const hint =
      wasReset(g) && !g.draft && g.has_readings
        ? "<p>Compare the last moves with the board readings before analysis.</p>"
        : "";
    return `<div class="notice"><strong>${check}</strong><br>${flags.map(esc).join(" · ")}${hint}</div>`;
  }
  if (!wasReset(g)) return "";
  return `<p class="small muted"><strong>Board reset.</strong> The confirmed moves are saved for replay and analysis.${g.result === "*" ? " If you know the result, add it in Game details." : ""}</p>`;
}
function portControls(inDialog = false) {
  const id = inDialog ? "dialog-port" : "port";
  const choices = usb.filter((p) => p.hint || p.vid != null || /usb|ftdi/i.test(p.description + p.device));
  return `<div class="line"><label for="${id}">USB port</label>${link("refresh", "Refresh", "refresh")}</div>
    <select id="${id}" data-port ${choices.length ? "" : "disabled"}><option value="">${choices.length ? "Choose the DGT board…" : "No USB board detected"}</option>${choices.map((p) => `<option value="${esc(p.device)}" data-selection="${esc(p.selection)}">${esc(p.device)} · ${esc(p.description)}${p.hint ? " (possible DGT)" : ""}</option>`).join("")}</select>
    <p class="small muted">${choices.length ? "Select only the port that appeared when you plugged in your DGT." : "Connect the data cable, close other board software and refresh the list."}</p>
    ${btn("connect", "Connect board", "plug", "wide", "disabled")}`;
}
function restorePort(select, selection) {
  const match = selection && select && [...select.options].find((o) => o.dataset.selection === selection);
  if (!match) return;
  match.selected = true;
  select.dispatchEvent(new Event("change", { bubbles: true }));
}
const guides = () =>
  task("", "Wireless build guide", "Battery, wiring diagram and runtime calculator", "wifi", "/guide");
const benchGuide = () =>
  task("", "Test your board", "Check piece detection, moves and recovery.", "check", "/bench");
const tableCard = () =>
  task("", "Table card", "King signals, status light and safe shutdown.", "bookmark", "/table-card");
const squareGuide = () =>
  `<a class="task" href="#squares">${icon("check")}<span><strong>Check all 64 squares</strong><small>Optional test with one white pawn before setup.</small></span>${icon("next")}</a>`;
const phoneGuide = () =>
  state.fixed
    ? ""
    : `<a class="task" href="#phone">${icon("phone")}<span><strong>Sync an Android phone</strong><small>Receive games and board readings over home Wi-Fi.</small></span>${icon("next")}</a>`;
const extras = () =>
  `<div>${state.phone_receiving ? "" : phoneGuide()}${task("example", "Explore an example", "Replay a queen sacrifice and try Stockfish.", "play")}${task("import", "Import a PGN", "Add saved games from LiveChess or another app.", "upload")}${guides()}</div>`;
// A local USB session always owns Board. Phone snapshots never become desktop games.
function phoneLive(r = state) {
  return r && !r.device && !r.game_id && !r.draft && !r.error ? r.phone_live : null;
}
function phoneLiveTitle(live) {
  if (live.stale) return "Phone link paused";
  return {
    setup: "Set up phone board",
    checking: "Checking phone board",
    syncing: "Reading phone board",
    ready: "Ready on phone",
    recording: "Recording on phone",
    attention: "Check phone board",
    result: "Result on phone",
    saved: "Game saved on phone",
  }[live.phase] || "Waiting for phone";
}
function phoneLiveLink() {
  const live = phoneLive();
  return live
    ? `<a id="phone-live-link" class="task" href="#board">${icon("phone")}<span><strong>${esc(phoneLiveTitle(live))}</strong><small>Open the automatic board display on this PC.</small></span>${icon("next")}</a>`
    : "";
}
function phoneLiveScore(live) {
  const moves = live.moves || [],
    rows = [];
  for (let i = 0; i < moves.length; i += 2) {
    const cell = (index) => index < moves.length
      ? `<strong ${index === moves.length - 1 ? 'aria-current="step"' : ""} aria-label="${Math.floor(index / 2) + 1}${index % 2 ? '... ' : '. '}${esc(live.san?.[index] || moves[index])}">${esc(live.san?.[index] || moves[index])}</strong>`
      : "<strong></strong>";
    rows.push(`<div class="move-row"><span>${i / 2 + 1}.</span>${cell(i)}${cell(i + 1)}</div>`);
  }
  return `<div class="moves" id="phone-live-moves">${rows.join("") || '<p class="small muted">No moves recorded yet.</p>'}</div>`;
}
function showPhoneLive(live) {
  const restore = rememberFocus(),
    previousMoves = $("phone-live-moves");
  const scroll = previousMoves?.scrollTop || 0;
  const follow = !previousMoves || previousMoves.scrollHeight - previousMoves.clientHeight - scroll < 32;
  const moves = live.moves || [],
    known = typeof live.cells === "string" && /^[prnbqkPRNBQK.]{64}$/.test(live.cells),
    confirmed = live.stale || ["attention", "result", "saved", "checking"].includes(live.phase),
    finished = live.phase === "saved",
    turn = moves.length % 2 ? "Black" : "White",
    title = unavailable ? "Windows app unreachable" : phoneLiveTitle(live),
    positionLabel = !known ? "Position not confirmed" : unavailable || confirmed ? "Last confirmed position" : live.phase === "ready" ? "Starting position" : "Live phone position";
  const descriptions = {
    setup: "Set up all 32 pieces on the phone’s board. Wait for Ready before playing.",
    checking: "Keep the pieces still while the phone checks the board position.",
    syncing: "Waiting for the phone to confirm a fresh board reading.",
    ready: "The phone is ready. Your first move starts recording and updates this display automatically.",
    recording: "Each confirmed move appears here automatically. The phone keeps the full recording.",
    attention: "Check the board and any instructions on your phone. This display shows the last confirmed position and moves.",
    result: "Hold the kings in place until the phone confirms the result.",
    saved: "Open Games to review the score once the archive arrives. Reset the pieces to play again.",
  };
  const description = unavailable
    ? "Reopen PlyKeep on this PC. The board will update when the connection returns."
    : live.stale
      ? "Waiting for the phone to reconnect. Check Wi-Fi and the recording status on your phone."
      : descriptions[live.phase];
  const who = known && !finished && !unavailable && !confirmed ? turn : "",
    large = document.fullscreenElement === main,
    expand = large ? "Exit full screen" : "Full screen",
    last = moves.length ? (Math.ceil(moves.length / 2) + (moves.length % 2 ? ". " : "… ") + live.san.at(-1)) : "",
    summary = [title, last, finished ? result(live.result) : who && who + " to move"].filter(Boolean).join(" · ");
  main.innerHTML = `<div id="phone-live" class="shell phone-live-shell" data-phase="${esc(live.phase)}" data-stale="${Boolean(live.stale)}">
    <section class="stage" aria-label="Phone board position">
      <div id="phone-live-position-label" class="phone-position-label ${confirmed || unavailable ? "paused" : ""}">${esc(large ? summary : positionLabel)}</div>
      ${player(flip ? "White" : "Black", flip, who === (flip ? "White" : "Black") ? "To move" : "")}
      <div class="phone-board ${known ? "" : "unconfirmed"}">${board(known ? live.cells : ".".repeat(64), flip, known ? moves.at(-1) : "")}
      ${known ? "" : '<div class="phone-board-wait"><span>Waiting for board position</span><small>Follow setup on your phone</small></div>'}</div>
      <div class="line">${player(flip ? "Black" : "White", !flip, who === (flip ? "Black" : "White") ? "To move" : "")}
      <div class="row">${document.fullscreenEnabled ? link("phone-screen", expand, "enlarge") : ""}
      <button type="button" class="flat" data-action="flip" title="Flip board" aria-label="Flip board">${icon("flip")}</button></div></div>
    </section>
    <aside class="help">
      <div class="stack intro"><span class="eyebrow">${icon("phone")} Android phone · Read-only display</span><h1 id="phone-live-status" role="status">${esc(title)}</h1><p class="copy">${esc(description)}</p></div>
      <section class="panel stack" aria-label="Phone score"><div class="line wrapline"><h2>Moves</h2><span class="tag">${moves.length} half-move${moves.length === 1 ? "" : "s"}</span></div>
      <p id="phone-live-turn" class="phone-turn">${finished ? "Game finished" : !known ? "Waiting for board reading" : turn + " to move"}${known && !finished && (confirmed || unavailable) ? " · last confirmed" : ""}</p>
      ${phoneLiveScore(live)}
      ${finished ? `<div class="line rule"><span class="small muted">Result</span><strong id="phone-live-result">${esc(result(live.result))}</strong></div>` : ""}</section>
      ${!finished && known ? '<p class="small muted">Correct moves or finish the game on your phone. Analysis unlocks after play.</p>' : ""}
      <div class="row wrapline"><a class="btn secondary" href="#phone">${icon("wifi")}Phone connection</a><a class="link" href="#library">Saved games${icon("next")}</a></div>
    </aside></div>`;
  const score = $("phone-live-moves");
  score.scrollTop = follow ? score.scrollHeight : scroll;
  if ($("live-text").textContent !== summary) $("live-text").textContent = summary;
  scrollRegions();
  restore?.();
}
function showBoard() {
  const live = phoneLive();
  if (live) {
    showPhoneLive(live);
    return;
  }
  if (document.fullscreenElement === main) document.exitFullscreen().catch(fail);
  const restore = rememberFocus(),
    oldSelection = $("port")?.selectedOptions[0]?.dataset.selection;
  const r = state,
    g = game,
    offline = !r.device && !g && !r.cells && !r.draft;
  if (r.error) {
    main.innerHTML = `<section class="panel stack">
      <h1>Recording stopped</h1>
      <p>Pause play. Keep a paper score and leave the pieces in place. Check storage and restart the recorder before continuing.</p>
      <p>If there is enough free space, save a database backup from Activity. Preserve the original recording and any wireless archives.</p>
      <a class="link" href="#activity">${icon("stack")} Check storage and backups</a>
      </section>`;
    $("live-text").textContent = "Recording stopped. " + r.error;
    restore?.();
    return;
  }
  let right = "";
  if (offline && r.phone_receiving) {
    right = `<div class="stack intro"><span class="eyebrow">Windows receiver on</span><h1>Waiting for phone</h1>
      <p class="copy">Plug the board into your paired phone and start recording. Keep both devices on the same home network. Confirmed moves will appear here.</p></div>
      <section class="panel stack"><div class="line wrapline"><a class="btn secondary" href="#phone">${icon("phone")}Phone connection</a>${link("device", "Use PC USB instead", "plug")}</div>
      <p class="small muted">On Android, check <strong>Sync → Share live board</strong>. You can also record offline and transfer the game later.</p></section>${extras()}`;
  } else if (offline) {
    right = `<div class="stack intro"><span class="eyebrow">Wooden USB e-Board</span><h1>Connect your board</h1><p class="copy">Set up the starting position and play. Each move is saved here, even when Wi-Fi is off.</p></div>
      <section class="panel stack connect-panel">${portControls()}</section>${extras()}`;
  } else {
    const attention = r.issue;
    const action = attention
      ? `<div class="notice stack tight"><strong>Check the position</strong><p>${attention.kind === "castle_pending" ? "Complete castling or confirm the rook move." : attention.kind === "takeback" ? "An earlier position is on the board. Confirm the takeback." : "Hold the position steady and check the pieces."}</p>${attention.squares.length ? `<p>Changed squares · ${attention.squares.map(esc).join(", ")}</p>` : ""}${link("repair", "Check possible corrections", "edit")}</div>`
      : "";
    const desc = {
      offline: "Recording is paused. The last saved moves are safe.",
      syncing: "Waiting for a fresh full-board reading.",
      setup: "Set up all 32 pieces. Wait for Ready before the first move.",
      ready: positionConfirmed(r)
        ? r.last_reset
          ? "Board reset. Your previous score is in Games. Move a piece to begin the next game."
          : "Play either way round. Your first move starts the record."
        : "Keep the pieces still until the board confirms the position.",
      result: "Keep all pieces still for at least five seconds, until the game is saved.",
      recording: r.resetting
        ? "Leave the pieces at the starting position to save this score and prepare for the next game."
        : "Moves are saved locally. Engine analysis is locked during play.",
      attention: "The last confirmed moves are saved.",
      failed: "Check storage and restart the recorder.",
    };
    const direction =
      r.phase === "setup" && !r.setup
        ? "Orientation unconfirmed"
        : (r.setup?.rotated ?? r.rotated)
          ? "Rotated board"
          : "USB e-Board";
    right = `<div class="stack intro"><span class="eyebrow">${direction}${r.firmware ? " · v" + esc(r.firmware) : ""}</span><h1>${esc(phaseText(r))}</h1><p class="copy">${esc(r.link === "disconnected" || r.link === "opening" ? r.message : desc[r.phase])}</p></div>
      ${r.setup ? `<div class="panel stack tight"><h2 class="subhead">For a new game</h2>${r.setup.differences.map((d) => `<div class="line"><strong>${esc(d.square)}</strong><span class="small">${esc(d.actual)} → ${esc(d.expected)}</span></div>`).join("")}</div>` : ""}
      ${r.phase === "setup" ? `<div class="notice stack tight"><strong>Not recording yet</strong><p>Already playing? Enter the exact moves from the start to continue.</p>${link("resume", "Enter moves played", "edit")}</div>` : ""}
      ${action}${flagBox(g)}
      ${r.draft ? `<div class="inset stack tight"><strong>Keeping a draft</strong><p class="small">${r.draft} position${r.draft === 1 ? "" : "s"} saved for review. Confirm the score now or keep playing and review after the game.</p>${!g ? btn("finish", "Save draft", "check") : ""}</div>` : ""}
      ${
        g
          ? `<section class="panel stack"><div class="line"><h2>Moves</h2>${link("edit", "Details", "edit")}</div>${scoreList(g, true)}
        <div class="line rule">${link("repair", "Correct moves")}${btn("finish", r.draft ? "Save draft" : "Finish game", "check")}</div></section>`
          : `<section class="panel stack"><div class="line"><h2 class="subhead">${r.draft ? "Players" : "Next game"}</h2>${link("players", "Edit", "edit")}</div>${player(r.players.white, true, "White")}${player(r.players.black, false, "Black")}</section>`
      }
      ${r.last_game_id && !g ? btn("lastgame", "Review last game", "chart", "secondary") : ""}
      ${r.device && !r.fixed ? link("disconnect", "Disconnect board", "plug") : !r.device ? btn("device", "Reconnect board", "plug") : ""}
      ${r.sweep && !r.blocked ? squareGuide() : ""}${g ? tableCard() : benchGuide()}`;
  }
  main.innerHTML = `<div class="shell ${offline ? "offline-shell" : ""}">${stage(g, true)}<aside class="help">${right}</aside></div>`;
  if ($("moves")) $("moves").scrollTop = $("moves").scrollHeight;
  restorePort($("port"), oldSelection);
  const announce =
    phaseText(r) +
    (g?.moves?.length ? " · " + moveText(g, g.moves.length) : "") +
    (r.issue?.squares.length ? " · " + r.issue.squares.join(", ") : "");
  if ($("live-text").textContent !== announce) $("live-text").textContent = announce;
  scrollRegions();
  restore?.();
}

function prettyEval(p) {
  if (p.mate === 0) return result(p.result);
  if (p.mate != null) return (p.mate > 0 ? "+" : "−") + "M" + Math.abs(p.mate);
  if (p.cp == null) return "—";
  return (p.cp > 0 ? "+" : "") + (p.cp / 100).toFixed(2).replace("-", "−");
}
function highlights(g) {
  const ps = g.analysis.positions;
  return (
    ps
      .slice(1)
      .map((p, i) => {
        const white = g.positions[i].fen.split(" ")[1] === "w";
        const against = (s) => s.mate !== null && s.mate !== 0 && (white ? s.mate < 0 : s.mate > 0);
        const forces = against(p) && !against(ps[i]);
        return { index: i + 1, swing: p.swing || 0, forces, alternative: ps[i].best !== g.moves[i] };
      })
      .filter((x) => x.forces || (x.swing >= 10 && x.alternative))
      // Mate can appear repeatedly in an already lost position. Keep the moves
      // that changed the expected score most and use mate to break ties.
      .sort((a, b) => b.swing - a.swing || Number(b.forces) - Number(a.forces))
      .slice(0, 3)
  );
}
function practicePoints(g) {
  if (!g.analysis || g.live || g.draft || state.blocked) return [];
  // Only offer positions with a distinct, replayable suggestion. Engine scores can
  // shift into a mate evaluation even when the recorded move was the top choice.
  return highlights(g).flatMap(({ index }) => {
    const fork = index - 1,
      suggestion = g.analysis.positions[fork];
    if (!suggestion?.best || !suggestion.line?.[0] || suggestion.best === g.moves[fork]) return [];
    const [, side, , , , number] = g.positions[fork].fen.split(" ");
    return [{ fork, number, black: side === "b", best: suggestion.best, line: suggestion.line }];
  });
}
function practiceButton(g) {
  return practicePoints(g).length ? btn("practice", "Practice turning points", "play", "secondary wide") : "";
}
function showPractice(g) {
  const b = branch,
    practice = b.practice;
  const { points, index, revealed } = practice;
  const point = points[index],
    color = point.black ? "Black" : "White";
  const played = b.positions[1],
    matched = played?.uci === point.best;
  const destinations = b.selected
    ? [...new Set(b.legal.filter((s) => s.startsWith(b.selected)).map((s) => s.slice(2, 4)))]
    : [];
  const prompt = b.selected
    ? b.selected + " → " + destinations.join(", ")
    : color + " to move. Select a piece, then its destination.";
  const answer = revealed
    ? "The saved suggestion"
    : b.termination === "checkmate"
      ? "Checkmate!"
      : matched
        ? "Your move matches this review"
        : b.termination
          ? "This ends in " + b.termination.replaceAll("_", " ")
          : played?.uci === g.moves[ply]
            ? "You repeated the game move"
            : "You found a different line";
  main.innerHTML = `<div class="shell practice">
    ${stage(g, false)}
    <aside class="stack">
      <div class="stack tight">
        <span class="eyebrow">Position ${index + 1} of ${points.length} · Move ${esc(point.number)}</span>
        <h1 class="summary">${played ? "Compare moves" : "What would you play?"}</h1>
        <p class="copy">${esc(g.white)} vs ${esc(g.black)}</p>
      </div>
      <section class="panel stack trial">
        ${
          played
            ? `<div class="best stack tight">
          <strong tabindex="-1" role="status">${esc(answer)}${revealed ? "" : " · " + esc(played.san)}</strong>
          <div class="line"><span>Played in the game</span><strong>${esc(moveText(g, ply + 1))}</strong></div>
          <div class="line"><span>${esc(practice.engine)} preferred</span><strong>${esc(point.line[0])}</strong></div>
          <p class="variation">${point.line.map(esc).join(" ")}</p>
          <p class="small muted">Other moves can also be good. Explore the position to compare them.</p>
        </div>
        ${index + 1 < points.length ? btn("practice-next", "Next position", "next") : btn("exit-line", "Finish practice", "check")}
        ${btn("practice-explore", "Explore this move", "play", "secondary")}
        ${link("practice-retry", "Try this position again", "refresh")}`
            : `
        <strong role="status">${esc(prompt)}</strong>
        <p class="copy">Try one move before seeing the game move and the engine’s suggestion. The recorded score stays unchanged.</p>
        ${btn("practice-reveal", "Show suggestion", "arrow", "secondary")}`
        }
      </section>
    </aside>
  </div>`;
}
async function practiceAt(index, previous) {
  const points = previous?.points || practicePoints(game);
  if (!points[index] || unavailable || state.blocked) return;
  const back = previous?.back || { ply, tab, flip };
  const context = {
    points,
    index,
    back,
    uid: game.uid,
    revision: game.revision,
    engine: game.analysis.engine,
  };
  await explore([], 0, "", true, context);
}
function chart(g) {
  const scores = g.analysis.positions,
    n = g.moves.length;
  const points = scores
    .map((p, i) => {
      let cp = p.cp ?? 0;
      if (p.mate != null) cp = p.mate > 0 || (p.mate === 0 && p.result === "1-0") ? 1200 : -1200;
      return `${(i / n) * 600},${50 - 44 * Math.tanh(cp / 300)}`;
    })
    .join(" ");
  return `<button type="button" class="chart" data-action="chart" aria-label="Evaluation by move. Click to jump or use arrow keys."><svg viewBox="0 0 600 100" preserveAspectRatio="none" aria-hidden="true"><rect width="600" height="100" fill="#244b40"/><polygon fill="#eee4cd" points="0,100 ${points} 600,100"/><path d="M0 50H600" stroke="#9ca992" stroke-dasharray="5 5" stroke-width="1.5"/><polyline fill="none" stroke="#667b64" stroke-width="1.5" points="${points}"/><path d="M${(600 * ply) / n} 0v100" stroke="#eb893e" stroke-width="5"/></svg></button>`;
}
function analysisPanel(g) {
  if (state.blocked)
    return `<div class="inset">${icon("lock")} ${unavailable ? "Reconnect to the recorder to resume review." : "Finish the game on the board to unlock analysis."}</div>`;
  if (branch?.manual) return trialPanel(g);
  if (branch) {
    return `<div class="stack">
      <h2>Suggested line</h2>
      <p class="small muted">From ${esc(moveText(g, ply))} · Your recorded game stays unchanged.</p>
      <div class="turns">${branch.positions.map((s, i) => `<button data-action="branch-jump" data-index="${i}" class="${branch.step === i ? "on" : ""}" aria-pressed="${branch.step === i}">${i ? esc(moveText(branch, i)) : "Start"}</button>`).join("")}</div>
      ${branch.step === 0 ? "" : `<p class="copy">${esc(moveText(branch, branch.step))}${branch.positions[branch.step + 1] ? " · Next " + esc(branch.positions[branch.step + 1].san) : " · End of line"}</p>`}
      ${btn("try", "Try moves from here", "play")}${btn("exit-line", "Return to game", "back", "secondary")}</div>`;
  }
  const job = state.job;
  if (job?.state === "running") {
    return `<div class="stack"><h2 class="subhead">${job.batch ? `Quick review · game ${job.completed + 1} of ${job.count}` : job.id === g.id ? "Reviewing positions" : "Reviewing another game"}</h2><progress aria-label="Review progress" class="wide" value="${job.done}" max="${job.total}"></progress><p class="small muted">${job.done} of ${job.total} positions · Stockfish</p>${btn("cancel", job.batch ? "Stop all reviews" : "Stop analysis", "stop", "secondary", `data-token="${esc(job.token || "")}"`)}</div>`;
  }
  const info = job?.id === g.id && job.state === "error" ? `<div class="notice">${esc(job.error)}</div>` : "";
  if (!g.analysis) {
    return (
      info +
      `<div class="stack"><h2>Post-game review</h2>
      ${
        state.engine
          ? `<p class="copy">Stockfish checks every position on this computer. Review the biggest changes and compare the lines it suggests.</p>
      <div class="stack tight">${btn("quick", "Quick review · 0.15 s per position", "chart")}
      ${btn("deep", "Deeper review · 0.6 s per position", "", "secondary")}</div>`
          : `<p class="copy">On Windows, open <strong>Add Stockfish.cmd</strong> in the PlyKeep folder, then restart PlyKeep. You can also download the PGN to review elsewhere.</p>
      ${link("export", "Download PGN", "download")}`
      }
    </div>`
    );
  }
  const a = g.analysis,
    p = a.positions[ply],
    prev = a.positions[ply - 1],
    turns = highlights(g);
  const checkmate = p.mate === 0 || g.positions[ply].san?.endsWith("#");
  const other = prev?.best && prev.best !== g.moves[ply - 1] ? prev.line[0] : "";
  const recommendation = !checkmate || other?.endsWith("#") ? other : "";
  const turn = turns.find((x) => x.index === ply);
  const insight = turn?.forces
    ? `The engine now sees a forced mate for ${p.mate > 0 ? "White" : "Black"}.`
    : p.swing >= 10 && recommendation
      ? `Estimated score fell by ${p.swing.toFixed(1)} percentage points.`
      : "";
  return (
    info +
    `<div class="stack">
    <div class="line"><span class="eyebrow">${esc(a.engine)} · ${a.seconds}s</span><strong class="evaluation">${prettyEval(p)}</strong></div>
    <div class="stack tight">${chart(g)}<div class="line small muted"><span>White’s perspective</span><span>${p.depth ? "Depth " + p.depth : "Game over"}</span></div></div>
    <div class="stack tight"><h2 class="subhead">Turning points</h2>
    ${turns.length ? `<div class="turns">${turns.map((x) => `<button data-action="jump" data-ply="${x.index}" class="${x.index === ply ? "on" : ""}">${moveText(g, x.index)} · ${x.forces ? "Mate" : "−" + x.swing.toFixed(1) + " pp"}</button>`).join("")}</div>` : `<p class="small muted">No large score drops or newly allowed mates detected.</p>`}
    <p class="small muted">Drops of 10+ percentage points in estimated score and newly detected mates, ranked by score loss. Engine estimates vary with search time.</p>${practiceButton(g)}</div>
    <div class="best stack tight"><h3>${esc(moveText(g, ply))}</h3>
      ${insight ? `<p class="small">${esc(insight)}</p>` : ""}
      ${recommendation ? `<div class="small">${checkmate ? "Another checkmate" : "Preferred move"} · <strong>${esc(recommendation)}</strong></div><button class="link" data-action="before">See the alternative ${icon("arrow")}</button>` : ""}
      ${p.line.length ? `<p class="small muted">Suggested continuation</p><div class="variation">${p.line.slice(0, 8).map(esc).join(" ")}</div><div class="line wrapline">${link("arrow", showArrow ? "Hide arrow" : "Show first move", "arrow")}${link("line", "Play through line", "play")}</div>` : ""}
    </div>
    <div class="line wrapline">${state.engine ? link("deep", "Review again", "refresh") : ""}${link("annotated", "Annotated PGN", "download")}</div>
  </div>`
  );
}
function positionNotes(g) {
  const entry = g.annotations?.[ply];
  const saved = Object.keys(g.annotations || {})
    .map(Number)
    .sort((a, b) => a - b);
  const at = g.times?.[ply - 1]?.at;
  return `<div class="stack tight rule">
    <div class="line wrapline"><span class="eyebrow">${entry?.starred ? "★ " : ""}${esc(moveText(g, ply))}</span>${link("note", entry ? "Edit note" : "Note or bookmark", "bookmark")}</div>
    ${at ? `<small>Observed <time title="${esc(at)}">${esc(new Date(at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "long" }))}</time></small>` : ""}
    ${entry?.text ? `<p class="notes">${esc(entry.text)}</p>` : ""}
    ${saved.length ? `<div class="turns saved">${saved.map((n) => `<button data-action="jump" data-ply="${n}" class="${n === ply ? "on" : ""}" title="${esc(g.annotations[n].text)}">${g.annotations[n].starred ? "★ " : ""}${esc(moveText(g, n))}</button>`).join("")}</div>` : ""}
  </div>`;
}
function trialPanel(g) {
  const b = branch,
    score = b.evaluation?.position,
    ended = b.termination;
  const choices = b.selected ? b.legal.filter((m) => m.startsWith(b.selected)).map((m) => m.slice(2, 4)) : [];
  const color = b.positions[b.step].fen.split(" ")[1] === "w" ? "White" : "Black";
  const prompt = ended
    ? result(b.result) + " · " + ended.replaceAll("_", " ")
    : b.step === b.limit
      ? "Line limit reached. Step back to try another move."
      : b.selected
        ? b.selected + " → " + [...new Set(choices)].join(", ")
        : color + " to move. Select a piece, then its destination.";
  return `<div class="stack trial">
    <div class="stack tight"><div class="line"><h2>Try moves</h2>${tag(b.step + " / " + b.limit + " plies")}</div>
      <p class="copy">From ${esc(moveText(g, ply))}. Your recorded game stays unchanged.</p>
    </div>
    <div class="best stack tight"><strong role="status">${esc(prompt)}</strong>
      ${b.san ? `<p class="variation">${esc(b.san)}</p>` : ""}
      ${
        score
          ? `<div class="line"><strong class="evaluation">${prettyEval(score)}</strong><small>${esc(b.evaluation.engine)} · depth ${score.depth}</small></div>
      <p class="small muted">White’s perspective · ${b.evaluation.seconds} s</p>
      <div class="variation">${score.line.map(esc).join(" ")}</div>
      ${score.best && b.step < b.limit ? link("try-best", "Play " + score.line[0], "play") : ""}`
          : ""
      }
    </div>
    ${ended && !b.step && ply ? btn("trial-earlier", "Try from the previous move", "prev") : ""}
    ${b.history.length ? `<div class="line wrapline">${link("reset-line", "Back to start", "refresh")}${b.step ? link("note-line", "Add line to note", "bookmark") : ""}</div>` : ""}
    ${state.engine && !ended ? btn("evaluate", evaluationRequest ? "Evaluating…" : score ? "Evaluate again" : "Evaluate this position", "chart", "", evaluationRequest || state.evaluating || state.job?.state === "running" ? "disabled" : "") : ""}
    ${state.job?.state === "running" || state.evaluating ? '<p class="small muted">The engine is busy. You can try moves while it finishes.</p>' : ""}
    <p class="small muted">Use the arrows on the board to select a square and Enter to choose it. Esc clears a selection or returns to your game.</p>
    ${btn("exit-line", "Return to game", "back", "secondary")}
  </div>`;
}
function focusSquare(s) {
  if (!branch?.manual) return;
  const el = main.querySelector(`[data-action="square"][data-index="${s}"]`);
  if (!el) return;
  main.querySelectorAll('.sq[tabindex="0"]').forEach((item) => (item.tabIndex = -1));
  branch.cursor = s;
  el.tabIndex = 0;
  el.focus({ preventScroll: true });
  el.scrollIntoView({ block: "nearest", inline: "nearest" });
}
async function explore(
  history,
  step = history.length,
  cursor = "",
  focus = true,
  practice = branch?.practice,
) {
  stopEvaluation();
  const original = branch,
    id = game.id,
    token = loading,
    before = ply;
  const point = practice?.points[practice.index],
    fork = point?.fork ?? ply;
  if (state.blocked || unavailable) return;
  const preview = await api("games/" + id + "/try", {
    ply: fork,
    moves: history.slice(0, step),
    revision: game.revision,
  });
  if (!(await reviewStillAvailable(token))) return;
  if (token !== loading || branch !== original || ply !== before || state.blocked || unavailable) return;
  if (practice && !step) {
    if (!preview.legal.includes(point.best))
      throw Error("This suggestion cannot be replayed. Run the review again.");
    ply = fork;
    if (original?.practice?.index !== practice.index) flip = point.black;
  }
  if (practice && step && history[0] === point.best && preview.positions[1].san !== point.line[0]) {
    throw Error("This saved line no longer matches the position. Run the review again.");
  }
  const start = cursor || preview.legal[0]?.slice(0, 2) || "e4";
  branch = {
    ...preview,
    step,
    history,
    manual: true,
    selected: "",
    cursor: start,
    fromTab: original?.fromTab || tab,
    practice,
  };
  tab = "analysis";
  showArrow = false;
  showGame();
  if (practice && step) {
    $("review-text").textContent = "";
    main.querySelector(".trial [role=status]")?.focus();
    return;
  }
  if (focus) {
    revealBoard();
    focusSquare(start);
  }
  $("review-text").textContent =
    (step ? moveText(branch, step) + " · " : "") + main.querySelector(".trial [role=status]").textContent;
}
function exitBranch() {
  stopEvaluation();
  const back = branch?.practice?.back;
  const action = back ? "practice" : branch?.manual ? "try" : "line";
  if (branch?.manual) tab = branch.fromTab;
  if (back) ({ ply, flip, tab } = back);
  branch = null;
  showGame();
  main.querySelector(`[data-action="${action}"]`)?.focus();
}
async function trialMove(move) {
  const b = branch;
  if (!b?.manual || !b.legal.includes(move) || b.step >= b.limit) return;
  const history = b.history.slice(0, b.step).concat(move);
  await explore(history, history.length, move.slice(2, 4));
}
async function chooseSquare(s) {
  const b = branch;
  if (!b?.manual || state.blocked) return;
  stopEvaluation();
  if (!b.legal.length || b.step >= b.limit) {
    note(b.step ? "Step back to try a different move." : "Return to the game and choose an earlier move.");
    return;
  }
  const candidates = b.selected ? b.legal.filter((m) => m.startsWith(b.selected + s)) : [];
  if (candidates.length === 1) return trialMove(candidates[0]);
  if (candidates.length > 1) {
    overlayData = { source: b, candidates };
    dialog(
      "Promote on " + s,
      `<div class="turns">${candidates.map((m, i) => `<button type="button" data-action="promote" data-index="${i}">${names[m[4]][0].toUpperCase() + names[m[4]].slice(1)}</button>`).join("")}</div>`,
    );
    return;
  }
  const possible = b.legal.some((m) => m.startsWith(s));
  if (!possible) {
    note(b.selected ? "Choose a highlighted square." : "Choose a piece with a legal move.");
    focusSquare(s);
    return;
  }
  b.cursor = s;
  b.selected = b.selected === s ? "" : s;
  showGame();
  focusSquare(s);
  $("review-text").textContent = main.querySelector(".trial [role=status]").textContent;
}
function proposal(g, op) {
  return [...g.positions.slice(1, 1 + g.moves.length - op.rollback).map((p) => p.san), ...op.san];
}
function showDraft(g) {
  const multiple = g.choices.length > 1;
  const choices = g.choices
    .map(
      (op, i) => `<section class="panel stack">
    <div class="line"><h2 class="subhead">Possible score${multiple ? " " + (i + 1) : ""}</h2>${tag(halfMoves(op.line.length))}</div>
    <p class="small muted">Uncertain from half-move ${g.moves.length - op.rollback + 1}. ${op.rollback ? "This line replaces the last recorded move." : ""}</p>
    <p class="notes">${proposal(g, op)
      .map(
        (s, p) =>
          `<span class="${p >= g.moves.length - op.rollback ? "proposed" : ""}">${p % 2 ? "" : p / 2 + 1 + ". "}${esc(s)}</span>`,
      )
      .join(" ")}</p>
    ${btn("recover", multiple ? "Check score " + (i + 1) : "Check this score", "edit", "secondary", 'data-index="' + i + '"')}</section>`,
    )
    .join("");
  main.innerHTML = `<div class="line hero"><a href="#library" class="link">${icon("back")} Games</a>${tag("Unconfirmed", "warn")}</div>
    <div class="shell">
      <section class="stage" aria-label="Position supporting the draft">${player(flip ? g.white : g.black, flip)}${board(g.draft.cells, flip)}
        <div class="line">${player(flip ? g.black : g.white, !flip)}<button type="button" class="flat" data-action="flip" aria-label="Flip board">${icon("flip")}</button></div>
        <p class="small muted">Last position matched by these lines · ${g.draft.observations} saved reading${g.draft.observations === 1 ? "" : "s"}</p>
      </section>
      <aside class="stack">
        <div class="stack tight"><span class="eyebrow">${esc(readableDate(g))} · ${esc(g.event)}</span><h1 class="summary">Review the missing moves</h1></div>
        ${flagBox(g)}
        <div class="notice">${multiple ? "Different scores fit these pieces." : "A possible score fits the pieces."} The <strong>highlighted moves</strong> are uncertain. The final moves may be missing. Check your scoresheet before saving a copy.</div>
        ${choices}
        <div class="line wrapline">${link("correct", g.moves.length ? "Review only confirmed moves" : "Enter the score manually", "edit")}<a class="link" href="#library">Leave for later</a></div>
        <div class="line wrapline">${readingsLink(g)}<a class="link" href="#activity/${g.id}">Game activity</a></div>
      </aside>
    </div>`;
}
function readingsLink(g) {
  if (!g.has_readings) return "";
  const position = g.draft ? "" : "/" + ply;
  return `<a class="link" href="#readings/${g.id}${position}">${icon("stack")} ${g.source === "sample" ? "Simulate board readings" : "Board readings"}</a>`;
}
function pauseNote() {
  const { draft, resume, original } = overlayData;
  const editor = modal.open && modal.querySelector('form[data-submit="note"]');
  if (!editor || !draft) return;
  const text = editor.elements.text.value,
    starred = editor.elements.starred.checked;
  pausedNotes.delete(resume);
  if (text === (original?.text || "") && starred === !!original?.starred) return;
  pausedNotes.add(Object.assign(draft, { text, starred }));
}
function forgetNote(editor) {
  const draft = editor.draft;
  pausedNotes.delete(editor.resume);
  editor.draft = null;
  // Back and Forward can both happen before a successful save reply arrives.
  if (pausedNotes.delete(draft) && game?.uid === draft.uid && route.startsWith("game/")) showGame();
}
function pausedFor(g) {
  if (state.blocked || unavailable) return [];
  return [...pausedNotes].filter((note) => note.uid === g.uid);
}
function hasUnsavedNote() {
  if (pausedNotes.size) return true;
  const editor = modal.open && modal.querySelector('form[data-submit="note"]');
  if (!editor || !overlayData.draft) return false;
  const original = overlayData.original;
  return (
    editor.elements.text.value !== (original?.text || "") ||
    editor.elements.starred.checked !== !!original?.starred
  );
}
function showGame() {
  const g = game;
  if (!g) return;
  if (!branch?.manual) $("review-text").textContent = "";
  const restore = rememberFocus();
  if (g.draft) {
    showDraft(g);
    scrollRegions();
    restore?.();
    return;
  }
  if (branch?.practice) {
    if (
      !state.blocked &&
      g.analysis &&
      g.uid === branch.practice.uid &&
      g.revision === branch.practice.revision
    ) {
      showPractice(g);
      restore?.();
      return;
    }
    branch = null;
    $("review-text").textContent = "";
  }
  let scroll = $("moves")?.scrollTop || 0;
  const savedDate = g.date.startsWith("?") ? "" : g.date.replaceAll(".", "-");
  const annotated = g.analysed && !state.blocked;
  const paused = pausedFor(g);
  const opening = branch?.manual ? branch.opening : g.opening;
  const subtitle =
    (branch?.manual ? "Variation · " : branch ? "Recorded game · " : "") +
    (opening ? `${esc(opening.eco)} · ${esc(opening.name)}` : esc(g.event));
  const side =
    tab === "analysis"
      ? analysisPanel(g)
      : `<div class="stack">
    <div class="line"><strong>Score</strong><span class="muted small">${halfMoves(g.moves.length)}</span></div>
    ${scoreList(g)}
    ${positionNotes(g)}
    ${g.notes ? `<div class="rule stack tight"><span class="eyebrow">Notes</span><p class="notes">${esc(g.notes)}</p></div>` : ""}
    <div class="line rule wrapline">${link("edit", "Game details", "edit")}${link("correct", "Correct a copy")}</div>
    <div class="line wrapline">${readingsLink(g)}<a class="link" href="#activity/${g.id}">Game activity</a></div>
    ${!annotated ? btn("analysis", "Analyse game", "chart", "wide", state.blocked ? "disabled" : "") : practiceButton(g)}
    ${state.blocked ? '<p class="small muted">Finish the game on the board to unlock analysis.</p>' : ""}
  </div>`;
  main.innerHTML = `<div class="line hero mobile"><a href="#library" class="link">${icon("back")} Games</a>
    <div class="row wrapline">${!branch && g.moves.length && !state.blocked ? btn("try", "Try moves", "play", "mini") : ""}${btn("export", "Export PGN", "download", "secondary mini")}</div></div>
    <div class="shell">${stage(g, false)}
      <aside class="stack">
        <div class="stack tight">
          <div class="line"><div class="row wrapline">${tag(sources[g.source] || "Local")}${savedDate ? "<small>" + esc(savedDate) + "</small>" : ""}</div><span class="result">${branch ? "Game · " : ""}${esc(gameResult(g))}</span></div>
          <h1 class="summary">${esc(g.white)} <span class="muted">vs</span> ${esc(g.black)}</h1>
          <p class="copy">${subtitle}</p>
        </div>
        ${flagBox(g)}
        ${
          paused.length
            ? `<div class="notice stack tight">
          <strong>${paused.length === 1 ? "Unsaved note" : "Unsaved notes"}</strong>
          <p>Kept only in this tab. Save before reloading or closing it.</p>
          ${paused.map((item, i) => `<button type="button" class="link" data-action="resume-note" data-index="${i}">${icon("edit")} Review · ${esc(item.label)}${item.revision !== g.revision ? " · Earlier version" : ""}</button>`).join("")}
        </div>`
            : ""
        }
        <div class="seg">${["moves", "analysis"].map((t) => `<button data-action="${t}" aria-pressed="${t === tab}" class="${tab === t ? "on" : ""}">${t === "moves" ? "Moves" : "Analysis"}</button>`).join("")}</div>
        <section class="panel stack">${side}${tab === "analysis" && !branch && g.analysis && !state.blocked ? positionNotes(g) : ""}</section>
      </aside>
    </div>`;
  if ($("moves")) {
    const list = $("moves"),
      selected = list.querySelector(".on");
    list.scrollTop = scroll;
    if (selected) {
      const active = selected.getBoundingClientRect(),
        outer = list.getBoundingClientRect();
      if (active.top < outer.top || active.bottom > outer.bottom)
        list.scrollTop += active.top - outer.top - outer.height / 2 + active.height / 2;
    } else list.scrollTop = 0;
  }
  scrollRegions();
  restore?.();
}
function setPly(to, arrowOn = false) {
  if (!game || game.draft || !route.startsWith("game/")) return;
  stopEvaluation();
  branch = null;
  ply = Math.min(game.moves.length, Math.max(0, Number(to) || 0));
  showArrow = arrowOn;
  showGame();
  if (arrowOn) revealBoard();
}
function revealBoard() {
  const stage = main.querySelector(".stage");
  if (stage && stage.getBoundingClientRect().top < 0) stage.scrollIntoView({ block: "start" });
}
function branchAt(step) {
  if (!branch || state.blocked) return;
  if (branch.manual) {
    const target = Math.max(0, Math.min(step, branch.history.length));
    if (target !== branch.step) return explore(branch.history, target, branch.cursor, false);
    return;
  }
  branch.step = Math.max(0, Math.min(step, branch.positions.length - 1));
  showGame();
}
function readableDate(g) {
  return g.date?.startsWith("?") ? "Undated" : g.date.replaceAll(".", "-");
}
// Select only scores already visible in this library view. Preserve the exact
// identity and revision shown in the dialog if the list changes in another tab.
function canReviewTogether(g) {
  return g.plies > 0 && !g.live && !g.draft && !g.analysed && !g.flags.length && g.source !== "sample";
}
function reviewChoices() {
  if (state.blocked || unavailable || state.job?.state === "running" || state.evaluating)
    throw Error("Wait for play or the active review to finish.");
  const choices = games.filter(canReviewTogether);
  if (!choices.length || $("game-list")?.getAttribute("aria-busy") === "true")
    throw Error("Wait for the current game list.");
  const selected = choices.map(({ id, uid, revision }) => ({ id, uid, revision }));
  overlayData = { reviewGames: selected };
  let plies = 0;
  const rows = choices.map((g, i) => {
    plies += g.plies;
    return `<label class="checkrow select-game">
    <input type="checkbox" name="game" value="${g.id}" data-plies="${g.plies}" ${i < 12 && plies <= 4096 ? "checked" : ""}>
    <span class="stack tight grow"><strong>${esc(g.white)} vs ${esc(g.black)}</strong>
    <small>#${g.id} · ${esc(readableDate(g))} · ${halfMoves(g.plies)} · ${wasReset(g) ? "Board reset · " : ""}${esc(gameResult(g))}</small>
    ${g.opening ? `<small>${esc(g.opening)}</small>` : ""}</span></label>`;
  });
  dialog(
    "Quick review",
    `
    <p>Choose up to 12 games. Starting play here stops Stockfish. Completed reviews stay saved.</p>
    <div class="line"><strong>${choices.length} available</strong>${link("select-reviews", "Clear selection")}</div>
    <div class="review-choices" role="group" aria-label="Games for review">${rows.join("")}</div>
    <p class="small">Excludes examples, drafts, flagged scores and games already analysed.</p>
    <div id="selection-summary" role="status"></div>`,
    "review-games",
    "Start review",
  );
  updateReviewChoices();
}
function updateReviewChoices() {
  const inputs = modal.querySelectorAll("input[name=game]:checked");
  const plies = Array.from(inputs).reduce((n, b) => n + Number(b.dataset.plies), 0);
  const count = inputs.length;
  const n = Math.ceil((plies + count) * 0.15);
  const duration = n < 60 ? n + " s" : Math.ceil(n / 60) + " min";
  const error = !count
    ? "Choose at least one game."
    : count > 12
      ? "Choose at most 12 games."
      : plies > 4096
        ? "Choose up to 4,096 half-moves in total."
        : "";
  $("selection-summary").textContent = error || `${count} selected · about ${duration}`;
  modal.querySelector('[data-action="select-reviews"]').textContent = count
    ? "Clear selection"
    : "Select recent";
  modal.querySelector('[type="submit"]').disabled = Boolean(error);
}
let dismissedReview = "";
function updateReviewSession() {
  const area = $("review-session");
  if (!area) return;
  const job = state.job;
  const running = job?.state === "running";
  const button = $("review-games");
  if (button) {
    button.hidden =
      !state.engine || state.blocked || button.dataset.available !== "yes" || Boolean(running && job.batch);
    button.disabled =
      running || state.evaluating || unavailable || $("game-list")?.getAttribute("aria-busy") === "true";
  }
  area.hidden = !job?.batch || job.token === dismissedReview || state.blocked || unavailable;
  if (area.hidden) return;
  const key = job.token + "-" + job.state;
  if (key !== area.dataset.key) {
    area.dataset.key = key;
    const status = { done: "Review complete", error: "Review interrupted", cancelled: "Review stopped" };
    area.innerHTML = running
      ? `<div class="grow stack tight"><strong role="status"></strong>
      <progress aria-label="Quick review progress" class="wide"></progress><small class="muted"></small></div>
      ${btn("cancel", "Stop review", "stop", "secondary", `data-token="${esc(job.token)}"`)}`
      : `<div class="grow stack tight" role="status"><strong>${esc(status[job.state])} · ${job.completed} of ${job.count} saved</strong>
      ${job.error ? `<p class="small">${esc(job.error)}</p>` : ""}
      ${job.state === "done" ? `<a class="link" href="#game/${job.id}">Open last game ${icon("next")}</a>` : ""}</div>
      ${link("dismiss-review", "Dismiss", "close")}`;
  }
  if (running) {
    const title = `Quick review · ${Math.min(job.completed + 1, job.count)} of ${job.count}`;
    const heading = area.querySelector("strong");
    if (heading.textContent !== title) heading.textContent = title;
    const progress = area.querySelector("progress");
    progress.max = job.total;
    progress.value = job.done;
    area.querySelector("small").textContent =
      `Game #${job.id} · ${job.done} of ${job.total} positions · ${job.completed} saved`;
  }
}
function libraryCards() {
  const restore = rememberFocus();
  const list = $("game-list");
  if (!list) return;
  list.innerHTML = games
    .map(
      (g) => `<a href="${g.live ? "#board" : "#game/" + g.id}" class="game-card" data-id="${g.id}">
    ${board(g.cells || START, false, "", [], "", true)}
    <div class="stack tight"><div class="line wrapline"><div class="row wrapline">
      ${tag(g.live ? "Live" : sources[g.source] || "Game", g.live ? "good" : "")}
      ${wasReset(g) ? tag("Board reset") : ""}
      ${g.draft ? tag("Draft", "warn") : g.flags.length ? tag("Check", "warn") : g.analysed ? tag("Analysed", "good") : ""}
    </div><span class="result">${g.live || g.draft ? "" : esc(gameResult(g))}</span></div>
      <div>${player(g.white, true)}${player(g.black, false)}</div>
      <div class="title">${esc(readableDate(g))} · ${g.draft ? "Review moves" : halfMoves(g.plies)} · ${esc(g.event)}</div>
      ${g.opening ? `<div class="title" title="${esc(g.opening)}">${esc(g.opening)}</div>` : ""}
    </div></a>`,
    )
    .join("");
  $("no-results").hidden = games.length > 0;
  $("more").innerHTML = hasMore ? btn("more", "Load older games", "", "secondary") : "";
  list.removeAttribute("aria-busy");
  if ($("review-games")) $("review-games").dataset.available = games.some(canReviewTogether) ? "yes" : "no";
  updateReviewSession();
  restore?.();
}
function showLibrary() {
  const any = Boolean(state.counts.games || games.length || by || filter);
  main.innerHTML =
    titleRow(
      "Your games",
      "Local archive",
      btn("import", "Import PGN", "upload", "secondary") +
        (any ? btn("batch", "Export games", "download", "secondary") : "") +
        (any ? btn("review-games", "Review games", "chart", "secondary", 'id="review-games" hidden') : "") +
        (!state.fixed ? btn("wireless", "Pull from board", "wifi") : ""),
    ) +
    `
    ${
      any
        ? `<div class="filters"><input type="search" id="search" maxlength="120" aria-label="Search games" placeholder="Search players, opening, event, date or notes" value="${esc(filter)}"><select aria-label="Filter games" id="filter">${Object.entries(
            {
              "": "All games",
              completed: "Completed",
              reset: "Board resets",
              flagged: "Needs checking",
              board: "USB games",
              bridge: "Wireless games",
              import: "PGN imports",
              correction: "Corrections",
              sample: "Examples",
              analysed: "Analysed",
            },
          )
            .map(([key, text]) => `<option value="${key}" ${key === by ? "selected" : ""}>${text}</option>`)
            .join("")}</select></div>`
        : ""
    }
    <section id="review-session" class="line" aria-label="Review session" hidden></section>
    <div class="game-list" id="game-list"></div>
    <div class="empty" id="no-results" hidden><span class="hero-icon">${icon("stack", true)}</span>
      <h2>${any ? "No matching games" : "Your first game starts at the board"}</h2>
      <p class="copy">${any ? "Try a different filter or a shorter search." : "Record a game, import a PGN or try a sample position."}</p>
      ${any ? btn("clear", "Clear filters", "", "secondary") : `<div class="row wrapline"><a class="btn" href="#board">Go to board</a>${btn("example", "Try an example", "play", "secondary")}</div>`}
    </div>
    <div id="more" class="line" style="margin-top:18px"></div>`;
  libraryCards();
}
function eventLine(e) {
  const d = e.detail;
  const descriptions = {
    move: d.san || d.uci,
    started: d.rotated ? "Rotated board" : "White at bottom",
    finished:
      d.reason === "pieces reset" && d.result === "*"
        ? "Board reset · No result"
        : `${result(d.result)} · ${d.reason || ""}`,
    connection: d.message,
    attention: d.issue?.squares?.join(", "),
    sent: { 42: "Position requested", 44: "Field updates requested", "4d": "Firmware requested" }[d.hex],
    gap: d.reason,
    invalid: d.reason,
    ready: "Starting position recognised",
    check_recorder_time: "Recorder time shifted by over five minutes. Check the date in Game details.",
    correction: "Corrected against the board",
    adjustment: `${d.previous} → ${d.replacement}`,
    analysed: d.engine,
    imported: d.source === "bridge" ? "Copied from recorder" : `${d.plies} half-moves`,
    edited: "Game details updated",
    example: "Example game recorded",
    defaults: "Next players updated",
    draft: `${d.count} possible score(s)`,
    draft_saved: "Saved for manual review",
    pending_at_reset: `Check final placement · ${d.uci}`,
    resumed: `${d.provided?.length || 0} half-moves entered manually`,
    pull: `${d.imported} added · ${d.skipped} skipped · ${d.active || 0} still live · ${d.conflicts} differing copies${d.capacity_warning ? " · " + d.capacity_warning : ""}`,
    corrected_copy: `Original game #${d.original}`,
    note: `Note updated · ${positionName(d.ply)}`,
  };
  const at = new Date(e.at);
  const time = at.toLocaleTimeString([], { hourCycle: "h23" });
  return `<div class="log-row"><time title="${esc(e.at)}" datetime="${esc(e.at)}">${esc(at.toLocaleDateString())}<br>${esc(time)}</time><strong>${esc(e.kind.replaceAll("_", " "))}${e.game_id ? ` · <a href="#game/${e.game_id}" aria-label="Open game ${e.game_id}">#${e.game_id}</a>` : ""}</strong><span>${esc(descriptions[e.kind] || "")}</span></div>`;
}
async function activityPage(token, more = false) {
  const gameId = route.split("/")[1];
  const params = new URLSearchParams({ limit: 101, routine: includeRoutine });
  if (gameId) params.set("game_id", gameId);
  if (more && activityRows.length) params.set("before", activityRows.at(-1).id);
  const events = await api("events?" + params);
  if (token !== loading) return;
  earlier = events.length > 100;
  const page = events.slice(0, 100);
  activityRows = more ? activityRows.concat(page) : page;
  if (more) {
    $("log").insertAdjacentHTML("beforeend", page.map(eventLine).join(""));
    $("earlier").hidden = !earlier;
    const start = $("log").children[activityRows.length - page.length];
    if (start) {
      start.tabIndex = -1;
      start.focus({ preventScroll: true });
      start.scrollIntoView({ block: "nearest" });
    }
  } else {
    showActivity(gameId);
    // The wireless archives can grow much faster than the desktop ledger. Count only
    // on opening or refreshing Activity, away from the live board poll.
    const summary = $("archive-space");
    if (!summary) return;
    try {
      const totals = await api("archive-space");
      if (token !== loading || !summary.isConnected) return;
      const large = totals.bytes >= 1073741824;
      const size = totals.bytes / (large ? 1073741824 : 1048576);
      const rounded = size > 0 && size < 0.1 ? "<0.1" : size.toFixed(1);
      summary.textContent = totals.archives
        ? `${totals.archives.toLocaleString()} recorder snapshot${totals.archives === 1 ? "" : "s"} · ${rounded} ${large ? "GiB" : "MiB"} total file size before disk compression. Full backup ZIP verifies the contents.`
        : "No recorder snapshots on this PC yet.";
    } catch {
      if (token !== loading || !summary.isConnected) return;
      summary.classList.add("notice");
      summary.textContent =
        "Unable to count recorder snapshots. Check the local archives folder before backing up.";
    }
  }
}
function updateDiagnostics() {
  if (!$("readings")) return;
  if (unavailable) {
    $("readings").innerHTML = '<p class="notice">Recorder unreachable. Waiting for a fresh reading.</p>';
    $("storage").textContent = "Storage unavailable.";
    $("stats").hidden = true;
    return;
  }
  $("stats").hidden = false;
  const direction = !state.cells
    ? "—"
    : state.phase === "setup" && !state.setup
      ? "Unconfirmed"
      : (state.setup?.rotated ?? state.rotated)
        ? "Rotated"
        : "Normal";
  const stats = {
    Games: state.counts.games,
    "USB reads": state.counts.chunks,
    Events: state.counts.events,
    "Free space": (state.free_mb / 1024).toFixed(1) + " GiB",
  };
  const fields = {
    Connection: phaseText(state),
    "Recorder session": state.session.slice(0, 8),
    "Board firmware": state.firmware || "Unknown",
    "Bad frames this run": state.bad_frames,
    "Last full reading": state.dump_age == null ? "—" : state.dump_age + " s ago",
    "Board orientation": direction,
  };
  const values = Object.entries(fields)
    .map(([k, v]) => `<div class="line"><span class="muted">${k}</span><strong>${esc(v)}</strong></div>`)
    .join("");
  const note = state.cells
    ? freshLayout(state)
      ? "Full position received. Confirm the pieces in Board."
      : "Waiting for a fresh full reading."
    : state.message;
  $("readings").innerHTML = values + `<p class="copy">${esc(note)}</p>`;
  $("stats").innerHTML = Object.entries(stats)
    .map(([k, v]) => `<div><dt>${k}</dt><dd>${v.toLocaleString()}</dd></div>`)
    .join("");
  const size = state.ledger_bytes / 1048576;
  $("storage").textContent =
    "Archive · " +
    (size < 0.1 ? "<0.1" : size.toFixed(1)) +
    " MiB. Allow room for a full temporary copy on the recorder and a copy in Downloads.";
  $("storage").classList.toggle("notice", size + 256 > state.free_mb);
}
function showActivity(gameId) {
  const restore = rememberFocus();
  const download = state.fixed
    ? btn("backup", "Download backup", "download")
    : state.error
      ? ""
      : btn("collection", "Full backup ZIP", "download");
  main.innerHTML =
    titleRow(
      gameId ? "Activity for game #" + gameId : "Recorder activity",
      "Local storage",
      btn("activity", "Refresh", "refresh", "secondary") + download,
    ) +
    `
    <div id="backup-status" class="notice break stack tight" role="status" hidden></div>
    ${gameId ? `<div class="line wrapline hero"><a class="link" href="#game/${gameId}">${icon("back")} Return to game</a><a class="link" href="#activity">All activity</a></div>` : ""}
    <dl class="stats" id="stats"></dl>
    <div class="shell">
      <section class="panel stack"><div class="line"><h2>Recent events</h2>${tag("Local time")}</div>
      <label class="checkrow"><input type="checkbox" id="routine" ${includeRoutine ? "checked" : ""}>Include routine USB requests</label>
      <div id="log">${activityRows.map(eventLine).join("") || '<p class="copy">No matching events yet.</p>'}</div>
      <div id="earlier" ${earlier ? "" : "hidden"}>${btn("earlier", "Show earlier events", "", "secondary wide")}</div></section>
      <aside class="stack"><section class="panel stack"><h2>USB diagnostics</h2>
        <div class="stack" id="readings"></div>
        <p class="copy" id="storage"></p>
        ${state.error ? "" : link("device", "Connection settings", "plug")}
      </section>
      ${phoneGuide()}
      <div class="panel stack tight"><h2 class="subhead">Keep a second copy</h2>
        ${state.fixed ? "" : '<p id="archive-space" class="copy">Checking recorder snapshot sizes…</p>'}
        <p class="copy">${state.fixed ? "The database includes saved games, names, reviews and raw USB readings." : "The full ZIP includes the desktop database and all recorder snapshots already copied to this PC."} Backups contain private data and are unencrypted.</p>
        ${
          state.fixed
            ? ""
            : `<p class="copy">The smaller database download includes scores, notes, reviews and this PC’s USB log. Save the archives folder too if you use a phone or Pi.</p>
          ${btn("backup", "Download database only", "download", "secondary wide")}
          ${state.error ? "" : link("wireless", "Pull from a Raspberry Pi", "wifi")}`
        }
      </div>
      ${squareGuide()}${benchGuide()}${tableCard()}${guides()}
      <section class="panel stack tight"><h2 class="subhead">About PlyKeep</h2>
        <p class="copy">An independent, open-source recorder for two players. Distributed without warranty.</p>
        <p class="copy"><a href="/licence" target="_blank" rel="noreferrer">GPL version 3</a> ·
        <a href="/notices" target="_blank" rel="noreferrer">Credits and notices</a></p>
      </section></aside>
    </div>`;
  updateDiagnostics();
  showBackupStatus();
  restore?.();
}

let phoneView = null;

function hidePairingCode(view) {
  clearInterval(view.timer);
  if (view.image) {
    view.image.removeAttribute("src");
    view.image.remove();
    view.image = null;
  }
}

function leavePhone() {
  if (phoneView) hidePairingCode(phoneView);
  phoneView = null;
}

function phoneReceipt(r) {
  if (!r)
    return `<div class="stack"><h2>On your phone</h2>
      <ol class="phone-steps stack">
        <li><strong>Pair once</strong><p class="copy">Show the code here. In PlyKeep on Android, choose <strong>Sync → Scan pairing code</strong>.</p></li>
        <li><strong>Play offline</strong><p class="copy">Connect the board to your phone by USB. Games and sensor readings stay on the phone.</p></li>
        <li><strong>Review on this PC</strong><p class="copy">Keep PlyKeep running here. Your phone sends its history when paired, then new games and readings over Wi-Fi. Find them in Games.</p></li>
      </ol>
    </div>`;
  const ids = [...(r.ids || [])].reverse(),
    changes = r.differences || [];
  return `<div class="stack">
    <div class="stack tight"><div class="line wrapline"><h2>Latest transfer</h2>${tag("Saved", "good")}</div>
      <time datetime="${esc(r.at)}">${esc(new Date(r.at).toLocaleString())}</time></div>
    <p><strong>${esc(r.imported)} new game${r.imported === 1 ? "" : "s"}</strong> · ${esc(r.skipped)} skipped${r.active ? " · " + esc(r.active) + " still live" : ""}</p>
    ${
      ids.length
        ? `<div class="row wrapline" role="group" aria-label="New desktop games">${ids.length < r.imported ? "<small>Most recent</small>" : ""}${ids
            .map(
              (id) =>
                `<a class="btn secondary mini" href="#game/${esc(id)}">Game #${esc(id)}${icon("next")}</a>`,
            )
            .join("")}</div>`
        : ""
    }
    ${
      r.conflicts
        ? `<div class="notice stack tight"><strong>${esc(r.conflicts)} differing ${r.conflicts === 1 ? "copy" : "copies"}</strong>
      <p>Your desktop edits are intact. The original phone scores are in the snapshot.</p>
      ${changes.length < r.conflicts ? "<p>Showing the first " + changes.length + " differences.</p>" : ""}
      <div class="stack tight" role="group" aria-label="Differing desktop games">${changes.map((row) => `<a href="#game/${esc(row.id)}">Game #${esc(row.id)} · ${esc(row.categories.join(", "))}</a>`).join("")}</div></div>`
        : ""
    }
    ${r.capacity_warning ? `<p class="notice">${esc(r.capacity_warning)}</p>` : ""}
    <details id="phone-snapshot"><summary>Saved phone snapshot</summary><p class="small break">${esc(r.archive)}</p>
      <p class="copy">The full backup ZIP in <a href="#activity">Activity</a> includes this file and your desktop library.</p></details>
  </div>`;
}

function phoneControls(info, showing) {
  const { host, port, addresses } = info;
  if (!host)
    return `<div class="stack tight"><h2>Choose your network</h2>
        <p class="copy">Connect the phone to your home Wi-Fi. This PC can use Wi-Fi or Ethernet on the same network.</p></div>
      <div class="stack tight"><label for="phone-address">This PC’s IPv4 address</label>
      <select id="phone-address" class="mono" ${addresses.length ? "" : "disabled"}>
        <option value="">${addresses.length ? "Choose an address…" : "No private address found"}</option>
        ${addresses.map((ip) => `<option value="${esc(ip)}">${esc(ip)}</option>`).join("")}
      </select>
      <p class="small muted">${addresses.length ? "Match the IPv4 address in Windows Settings → Network &amp; internet → your connection’s properties." : "Connect this PC to your home network, then choose Refresh."}</p></div>
      <p class="copy">This enables encrypted uploads on TCP port ${esc(port)} each time you open PlyKeep. Keep firewall access limited to private networks. The dashboard stays on this PC.</p>
      ${btn("phone-start", "Enable receiver", "wifi", "wide", "disabled")}`;
  if (!addresses.includes(host))
    return `<h2>Check your network</h2><p class="notice">${esc(host)} is no longer listed on this PC. Reconnect to your home network or pause the receiver, select the new address and pair again.</p>
      ${btn("phone-pause", "Pause receiver", "stop", "secondary")}`;
  return `<div class="stack tight">
    <h2>${showing ? "Scan with your phone" : info.paired ? "Pairing complete" : "Ready for phone uploads"}</h2>
    <div class="mono break">${esc(host)} · TCP ${esc(port)}</div>
    </div>
    ${
      showing
        ? `<p>On Android, open PlyKeep → <strong>Sync</strong> → <strong>Scan pairing code</strong>.</p>
    <div id="phone-code"></div>
    <div class="line wrapline"><span class="small muted">One use · <span id="phone-time" class="mono" role="timer"></span> left</span>${link("phone-cancel", "Cancel code", "close")}</div>`
        : info.inviting
          ? `<p class="notice">A pairing code is active. Cancel it to issue a new one.</p>${btn("phone-cancel", "Cancel active code", "close", "secondary")}`
          : `<p class="copy">${info.paired ? "Your phone can now send completed games here." : "Already paired at this address? Your phone can send updates whenever the receiver is on."}</p>
      <p class="copy">On the same home Wi-Fi, <a href="#board">Board</a> follows your phone automatically during play. The phone can still record games offline.</p>
      <p class="small muted">Show the code only to a phone you trust. It works once and expires in two minutes.</p>
      ${btn("phone-invite", info.paired ? "Pair another phone" : "Show pairing code", "phone")}`
    }
    <div class="line wrapline rule">${link("phone-pause", "Pause receiver", "stop")}<small>Pairings stay saved</small></div>`;
}

function showPhone(view) {
  const info = view.info;
  const restore = rememberFocus(),
    chosen = $("phone-address")?.value;
  const expanded = [...main.querySelectorAll("details[open]")].map((d) => d.id);
  main.innerHTML = titleRow(
    "Phone sync",
    "Android · Home Wi-Fi",
    btn("phone-refresh", "Refresh", "refresh", "secondary") +
      `<a class="btn secondary" href="#board">${icon("phone")}View board</a>` +
      `<a class="btn secondary" href="#library">${icon("stack")}View games</a>`,
  );
  main.insertAdjacentHTML("beforeend", `<div id="phone-live-preview">${phoneLiveLink()}</div>`);
  if (view.failed || !info?.available || state.error) {
    const message = view.failed
      ? "Unable to check the receiver. Refresh before pairing."
      : state.error
        ? "Resolve the desktop storage error before syncing."
        : "Receive phone games from the Windows version of PlyKeep.";
    main.insertAdjacentHTML(
      "beforeend",
      `<div class="notice" role="status">${message} <a href="#activity">Open Activity</a></div>`,
    );
    restore?.();
    return;
  }
  main.insertAdjacentHTML(
    "beforeend",
    `<div class="shell phone-page">
    <section class="panel stack large" aria-label="Phone receiver">
      <div class="line wrapline"><div class="row">${icon("wifi")}<strong>Windows receiver</strong></div>
        ${tag(info.host ? "Receiver on" : "Receiver off", info.host ? "good" : "")}</div>
      ${info.issue ? `<p class="notice" role="alert">${esc(info.issue)}</p>` : ""}
      ${view.blocked ? `<p class="notice">Transfers wait during USB recording on this PC. Finish any open game and disconnect the board on the <a href="#board">Board</a> page.</p>` : ""}
      ${phoneControls(info, Boolean(view.image))}
    </section>
    <aside class="stack large">
      <section id="phone-receipt" class="panel">${phoneReceipt(info.receipt)}</section>
      <div class="stack">
        <details id="phone-help"><summary>Connection help</summary>
          <p class="copy">Use a trusted home network. If Windows Firewall asks, allow PlyKeep on private networks only. Leave public access off.</p>
          <p class="copy">If this PC’s address changes, pause the receiver, select its new address and pair again. Keep the console window open while syncing.</p></details>
        <details id="phone-offline"><summary>Transfer without Wi-Fi</summary>
          <p class="copy">On Android, choose <strong>Export full archive</strong>. Copy the file privately to this PC, close PlyKeep and run <strong>Import Phone Games.cmd</strong>.</p></details>
        ${link("phone-revoke", "Revoke all phones", "lock")}
      </div>
    </aside>
  </div>`,
  );
  if (chosen && info.addresses.includes(chosen) && $("phone-address")) {
    $("phone-address").value = chosen;
    main.querySelector("[data-action=phone-start]").disabled = false;
  }
  for (const item of main.querySelectorAll("details")) item.open = expanded.includes(item.id);
  if (view.image) {
    $("phone-code").append(view.image);
    $("phone-time").textContent = view.remaining;
  }
  restore?.();
}

function displayCode(view, qr, seconds, sentAt) {
  const image = new Image();
  image.alt = "One-use code for the Android app";
  image.draggable = false;
  image.src = qr;
  view.image = image;
  const end = sentAt + seconds * 1000;
  function update() {
    const left = Math.ceil((end - Date.now()) / 1000);
    if (left <= 0) {
      hidePairingCode(view);
      showPhone(view);
      view.checkAt = 0;
      return;
    }
    view.remaining = Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
    if ($("phone-time")) $("phone-time").textContent = view.remaining;
  }
  view.timer = setInterval(update, 500);
  update();
}

async function phoneStatus(view, action, host) {
  const request = ++view.request;
  const sentAt = Date.now();
  // Do not keep a scannable invitation on screen while its cancellation is pending.
  if (["cancel", "pause", "revoke"].includes(action)) hidePairingCode(view);
  view.checkAt = Infinity;
  try {
    const { qr, seconds, ...data } = await api("phone", action ? { action, host } : undefined);
    if (phoneView !== view || view.request !== request) return;
    const blocked = Boolean(state.device || state.game_id || state.draft || (state.blocked && !phoneLive()));
    const changed =
      JSON.stringify(data) !== JSON.stringify(view.info) ||
      view.blocked !== blocked ||
      view.error !== state.error;
    if (!changed && !action && !view.failed) return;
    // Only the tab that requested this invitation knows its QR. A second tab can
    // revoke or replace it. Never leave an obsolete image open on the first tab.
    const valid = data.inviting && data.addresses.includes(data.host) && !state.error;
    if (!valid || data.invite_id !== view.info?.invite_id || qr) hidePairingCode(view);
    const paired = data.paired && !view.info?.paired && view.info?.inviting;
    const received = view.info && data.receipt?.at !== view.info.receipt?.at;
    Object.assign(view, { info: data, blocked, error: state.error, failed: false });
    if (valid && qr && !document.hidden) displayCode(view, qr, seconds, sentAt);
    showPhone(view);
    if (qr && view.image) {
      $("phone-code").scrollIntoView({ block: "center" });
      main.querySelector("[data-action=phone-cancel]").focus({ preventScroll: true });
    }
    if (action === "pause") $("phone-address")?.focus();
    if (paired) note("Phone paired. The code can’t be reused.");
    if (received && data.receipt) note("Phone archive saved. See Latest transfer.");
    return data;
  } catch (err) {
    if (phoneView !== view || view.request !== request) return;
    if (action) {
      view.failed = true;
      throw err;
    }
    hidePairingCode(view);
    view.failed = true;
    showPhone(view);
  } finally {
    if (view.request === request) view.checkAt = performance.now() + (view.info?.inviting ? 1000 : 4500);
  }
}

function dialog(title, body, action = "", submit = "") {
  if (!modal.open) {
    opener = rememberFocus();
    modal.dataset.session = main.dataset.session || "";
  }
  modal.innerHTML = `<form data-submit="${action}"><div class="line"><h2 id="dialog-title">${esc(title)}</h2><button class="close" type="button" data-action="close" aria-label="Close">${icon("close")}</button></div>
    ${body}<p class="error" id="form-error" role="alert" hidden></p>
    ${submit ? `<div class="submit">${btn("close", "Cancel", "", "secondary")}<button class="btn" type="submit">${esc(submit)}</button></div>` : ""}</form>`;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
  $("dialog-title").tabIndex = -1;
  $("dialog-title").focus({ preventScroll: true });
}
modal.addEventListener("close", () => {
  if (modal.open) return;
  overlayData = {};
  opener?.();
  opener = null;
  modal.replaceChildren();
});
const input = (label, name, value, max = 255) =>
  `<label>${label}<input required name="${name}" maxlength="${max}" value="${esc(value)}"></label>`;
const selectResult = (value) =>
  `<label>Result<select name="result" required>${value == null ? '<option value="" disabled selected>Choose a result</option>' : ""}${Object.entries({
    "*": "Unknown · *",
    "1-0": "White wins · 1–0",
    "0-1": "Black wins · 0–1",
    "1/2-1/2": "Draw · ½–½",
  })
    .map(([v, label]) => `<option value="${v}" ${v === value ? "selected" : ""}>${label}</option>`)
    .join("")}</select></label>`;
function editForm(g) {
  const p = g || state.players;
  const notes =
    g?.notes?.length > 8192
      ? "<p>The imported note is too long for this editor. It will stay with the game unchanged.</p>"
      : `<label>Notes<textarea name="notes" maxlength="8192">${esc(g?.notes)}</textarea></label>`;
  overlayData = g ? { id: g.id, revision: g.revision } : {};
  dialog(
    g ? "Game details" : "Next game",
    `<div class="form-grid">${input("White", "white", p.white)}${input("Black", "black", p.black)}</div>
    ${input("Event", "event", p.event)}
    <div class="form-grid">${input("Site", "site", p.site)}${input("Round", "round", p.round)}</div>
    ${g ? `<div class="form-grid">${input("Date · YYYY.MM.DD", "date", g.date, 10)}${g.live ? "" : selectResult(p.result)}</div>${notes}` : "<p>These names will be used for new games. You can edit them later.</p>"}`,
    g ? "edit" : "players",
    "Save details",
  );
}
async function fixForm() {
  const token = loading;
  const r = await latestState();
  if (token !== loading || route !== "board") return;
  let data = { id: r.game_id, revision: game?.revision || 0, cells: r.cells, options: [] };
  if (!r.cells) throw Error("Reconnect the board to verify a correction.");
  if (r.issue) data = await api("options");
  if (token !== loading || route !== "board") return;
  if (r.issue?.kind === "takeback" && r.issue.plies > 1)
    data.options.push({ rollback: r.issue.plies, moves: [], san: [], next: "" });
  overlayData = data;
  const buttons = data.options.map(
    (op, i) =>
      `<button type="button" class="btn secondary wide" data-action="option" data-index="${i}">${op.rollback ? "Undo " + op.rollback + (op.san.length ? " · " : "") : ""}${op.san.map(esc).join(" ")}${op.next ? " · " + op.next + " to move" : ""}</button>`,
  );
  const last = game?.moves.length || 0;
  dialog(
    "Check the score",
    `
    <p>The physical board must match the correction. Only choose a line you actually played.</p>
    ${buttons.length ? buttons.join("") + '<div class="divider">or enter the actual moves</div>' : ""}
    <label>Half-moves to undo<input name="rollback" type="number" min="0" max="${last}" value="0" required></label>
    <label>Moves to add<input name="moves" placeholder="e4 e5 Nf3" maxlength="3328" autocomplete="off"></label>
    <p>Use SAN or UCI separated by spaces. Omit move numbers. Changes stay in the event log.</p>`,
    "repair",
    "Apply correction",
  );
}
const freshLayout = (r) =>
  r.link === "connected" &&
  r.confirmed_layout === true &&
  r.dump_age != null &&
  r.dump_age >= 0 &&
  r.dump_age <= 5;
const positionConfirmed = (r) => freshLayout(r) && r.cells === r.expected && !r.draft && !r.issue;
function phaseText(r) {
  if (r.error) return "Recording stopped";
  if (r.link === "opening") return "Connecting";
  if (r.link === "disconnected") return "Reconnecting";
  if (r.phase === "recording" && r.resetting) return "Checking for reset";
  if (r.phase === "ready" && (!positionConfirmed(r) || r.blocked)) return "Checking position";
  return (
    {
      offline: "Disconnected",
      ready: "Ready to play",
      setup: "Set up the pieces",
      syncing: "Reading board",
      attention: "Check board",
      recording: "Recording",
      result: "Checking result",
      failed: "Recording stopped",
    }[r.phase] || "Offline"
  );
}
function header(r = state) {
  const phone = phoneLive(r),
    waiting = r.phone_receiving && !r.device && !r.game_id && !r.draft && !r.error && !phone;
  $("top-status").textContent = phone
    ? phone.phase === "recording" && !phone.stale ? "Live on PC" : phoneLiveTitle(phone)
    : waiting ? "Receiver on" : route === "phone" && r.phase === "offline" ? "USB offline" : phaseText(r);
  $("device").dataset.action = phone ? "board" : waiting ? "phone" : "device";
  $("device").setAttribute("aria-label", phone ? phoneLiveTitle(phone) + ". Open Board" :
    waiting ? "Receiver on. Open phone connection" : "USB board " + phaseText(r));
  const stalled = r.link === "connected" && r.cells && r.dump_age > 5;
  const confirmed = positionConfirmed(r) && (r.phase === "recording" || (r.phase === "ready" && !r.blocked));
  const warning = phone
    ? phone.stale || ["attention", "result"].includes(phone.phase)
    : r.error || r.issue || r.link === "disconnected" || stalled;
  const healthy = phone ? ["ready", "recording", "saved"].includes(phone.phase) : confirmed;
  $("device").className = "status " + (warning ? "warn" : healthy ? "good" : "");
  const storage =
    r.free_mb < r.ledger_bytes / 1048576
      ? "Free space on the recorder before creating a backup. Keep the original ledger safe."
      : r.free_mb < 256
        ? "Storage is low. Back up and free space before continuing."
        : "";
  const drift = Math.abs(Date.now() - Date.parse(r.recorder_time));
  const clock =
    drift > 300000
      ? "Recorder and browser clocks differ by over five minutes. Check game dates and move times."
      : "";
  const stale = phone?.stale && route !== "board"
    ? "Waiting for the phone to reconnect. Check the current game on your phone."
    : stalled && !phone ? "No recent full USB reading. Pause play and check the board connection." : "";
  $("alert").textContent = r.error || [stale, storage, clock].filter(Boolean).join(" ");
  $("alert").hidden = !$("alert").textContent;
  for (const name of ["board", "library", "activity"]) {
    const active =
      route === name ||
      (name === "board" && route === "squares") ||
      (name === "library" && /^(game|readings)\//.test(route)) ||
      (name === "activity" && (route.startsWith("activity/") || route === "phone"));
    $("nav-" + name).classList.toggle("active", active);
    if (active) $("nav-" + name).setAttribute("aria-current", "page");
    else $("nav-" + name).removeAttribute("aria-current");
  }
}
let navigating = false,
  retryPage = false;
async function navigate(keep = false) {
  const token = ++loading;
  leavePhone();
  navigating = true;
  retryPage = false;
  if (!keep) {
    pauseNote();
    endCover();
    if ($("toast").dataset.keep !== "true") $("toast").hidden = true;
    $("toast").dataset.keep = "false";
    sensorKeys = null;
    squareCheck = null;
    activityRows = [];
    busy = false;
    activeButton = null;
    stopEvaluation();
    game = null;
    branch = null;
    showArrow = false;
    $("review-text").textContent = "";
    $("live-text").textContent = "";
    main.innerHTML = '<p class="muted" role="status">Opening…</p>';
  }
  try {
    await paint(keep, token);
  } catch (error) {
    if (token !== loading) return;
    retryPage = true;
    lockReview();
    if (!keep || route.startsWith("game/"))
      main.innerHTML = '<p class="notice" role="status">Unable to load this page. Retrying…</p>';
    throw error;
  } finally {
    if (token === loading) navigating = false;
  }
}
async function paint(keep, token) {
  clearTimeout(searchDelay);
  queryVersion++;
  if (!keep && modal.open) modal.close();
  const target = location.hash.slice(1) || "board";
  const s = await latestState();
  if (token !== loading) return;
  unavailable = false;
  state = s;
  route = target;
  if (route !== "board" && document.fullscreenElement === main) await document.exitFullscreen();
  header();
  if (s.blocked) lockReview();
  if (!keep) {
    ply = 0;
    tab = "moves";
    flip = false;
    showArrow = false;
    branch = null;
    window.scrollTo(0, 0);
  }
  if (route === "board") {
    const [current, choices] = await Promise.all([
      s.game_id ? api("games/" + s.game_id) : null,
      !s.device && !phoneLive(s) ? api("ports") : [],
    ]);
    if (token !== loading) return;
    game = current;
    usb = choices;
    if (game && !game.live) {
      go("game/" + game.id);
      return;
    }
    showBoard();
  } else if (route === "phone") {
    game = null;
    phoneView = { request: 0 };
    await phoneStatus(phoneView);
    if (token !== loading) return;
  } else if (route === "squares") {
    if (s.game_id) {
      go("board");
      return;
    }
    game = null;
    if (!squareCheck) {
      const viewer = await import("/static/squares.js");
      if (token !== loading) return;
      squareCheck = viewer.showSquares(main, { board, icon, saveDownload });
    }
    squareCheck(s);
  } else if (route === "library") {
    game = null;
    await refreshLibrary("open");
    if (token !== loading) return;
  } else if (/^activity(?:\/[1-9]\d{0,17})?$/.test(route)) {
    game = null;
    if (!keep) includeRoutine = false;
    await activityPage(token);
    if (token !== loading) return;
  } else if (/^readings\/[1-9]\d{0,17}(?:\/\d{1,4})?$/.test(route)) {
    game = null;
    sensorKeys = null;
    const [, id, targetPly] = route.split("/");
    readingReturn = { id, ply: targetPly === undefined ? null : Number(targetPly) };
    main.innerHTML = `<div class="stack"><a class="link" href="#game/${id}">${icon("back")} Return to game</a><p role="status">Checking the saved recording…</p></div>`;
    try {
      const [data, viewer] = await Promise.all([
        api("games/" + id + "/readings"),
        import("/static/readings.js"),
      ]);
      if (token !== loading) return;
      sensorKeys = viewer.showReadings(main, data, readingReturn.ply, { esc, tag, player, icon, board });
    } catch (err) {
      if (token !== loading) return;
      main.innerHTML = `<div class="stack"><a class="link" href="#game/${id}">${icon("back")} Return to game</a><h1>Board readings unavailable</h1><p class="notice">${esc(err.message)}</p><div>${btn("activity", "Try again", "refresh", "secondary")}</div></div>`;
    }
  } else if (/^game\/[1-9]\d*$/.test(route)) {
    let record;
    try {
      record = await api("games/" + target.slice(5));
    } catch (e) {
      if (token === loading) {
        note(e.message);
        go("library");
      }
      return;
    }
    if (token !== loading) return;
    if (record.live) {
      go("board");
      return;
    }
    if (record.analysis && !(await reviewStillAvailable(token))) delete record.analysis;
    if (token !== loading) return;
    game = record;
    if (unavailable || state.blocked) {
      delete game.analysis;
      branch = null;
      showArrow = false;
    }
    if (!keep) ply = game.source === "sample" ? Math.min(9, game.moves.length) : game.moves.length;
    if (!keep && readingReturn?.id === String(game.id) && readingReturn.ply != null) ply = readingReturn.ply;
    ply = Math.min(ply, game.moves.length);
    showGame();
  } else {
    go("board");
    return;
  }
  if (!route.startsWith("readings/")) readingReturn = null;
  main.dataset.session = s.session;
  if (modal.open && modal.dataset.session !== s.session) {
    modal.querySelectorAll('[data-action="download-game"]').forEach((button) => button.remove());
    fail(Error("Recorder changed. Copy any unsaved text and reopen this form on the right recorder."));
  }
  seen = s.version;
  lastPhase = phaseText(s);
}
async function refreshLibrary(mode = "update") {
  if (route !== "library") return;
  if (mode === "more" && (!hasMore || $("game-list")?.getAttribute("aria-busy") === "true")) return;
  const key = ++queryVersion,
    token = loading;
  const replacement = mode === "more" ? [...games] : [];
  const target = mode === "update" ? Math.max(games.length, 100) : replacement.length + 100;
  // A new arrival can push the focused game past the last loaded page. Read
  // through its id, even if an edit has removed it from the current filter.
  const focused = mode === "update" && Number(main.querySelector(".game-card:focus")?.dataset.id);
  const enough = () => replacement.length >= target && (!focused || replacement.at(-1).id <= focused);
  $("game-list")?.setAttribute("aria-busy", "true");
  let another = false;
  while (!enough()) {
    const params = new URLSearchParams({ query: filter, by, limit: 101 });
    if (replacement.length) params.set("before", replacement.at(-1).id);
    let rows;
    try {
      rows = await api("games?" + params);
    } catch (error) {
      if (key !== queryVersion || token !== loading) return;
      if (mode === "search" && $("game-list")) {
        if ($("review-games")) {
          $("review-games").dataset.available = "no";
          updateReviewSession();
        }
        $("game-list").removeAttribute("aria-busy");
        $("game-list").innerHTML =
          `<div class="notice stack"><p>Search unavailable. Check the connection.</p>${link("retry-search", "Try again", "refresh")}</div>`;
        $("no-results").hidden = true;
        return;
      }
      $("game-list")?.removeAttribute("aria-busy");
      throw error;
    }
    if (route !== "library" || key !== queryVersion || token !== loading) return;
    let used = 0;
    while (used < Math.min(100, rows.length) && !enough()) replacement.push(rows[used++]);
    another = used < rows.length;
    if (!another) break;
  }
  const full = mode === "open" || !$("game-list") || (!$("search") && replacement.length);
  hasMore = another;
  games = replacement;
  if (full) showLibrary();
  else libraryCards();
}
function searchGames() {
  queryVersion++;
  clearTimeout(searchDelay);
  hasMore = false;
  if ($("more")) $("more").innerHTML = "";
  $("game-list")?.setAttribute("aria-busy", "true");
  updateReviewSession();
  searchDelay = setTimeout(() => refreshLibrary("search").catch(fail), 160);
}
function lockReview() {
  $("review-text").textContent = "";
  stopEvaluation();
  if (modal.open && overlayData.reviewGames) modal.close();
  if (route === "library") updateReviewSession();
  if (modal.open && (overlayData.source?.manual || overlayData.fromTrial)) {
    pauseNote();
    modal.close();
  }
  showArrow = false;
  branch = null;
  if (game) delete game.analysis;
  modal.querySelector('[data-mode="annotated"]')?.remove();
}
// A suspended browser can wake with a buffered reply and a paused timeout.
const contactTime = () => ({ ticks: performance.now(), wall: Date.now() });
const expiredContact = (t) => performance.now() - t.ticks > 3100 || Math.abs(Date.now() - t.wall) > 3100;
let polling = null,
  unavailable = false,
  lastContact = null;
let issued = 0,
  received = 0,
  lastState = null,
  coverGeneration = 0;
async function latestState(pending) {
  const request = ++issued,
    started = pending?.started ?? contactTime(),
    signal = pending?.controller.signal;
  const response = await api("state", undefined, signal);
  signal?.throwIfAborted();
  if (request > received) {
    if (expiredContact(started)) throw Error("Recorder status expired. Retrying…");
    lastState = response;
    received = request;
    lastContact = contactTime();
  }
  return { ...lastState };
}
async function reviewStillAvailable(token) {
  if (token !== loading || unavailable || state.blocked) return false;
  const session = state.session;
  let fresh;
  try {
    fresh = await latestState();
  } catch {
    if (token === loading) lostContact();
    return false;
  }
  if (token !== loading) return false;
  if (fresh.blocked || fresh.session !== session) {
    state.blocked = true;
    lockReview();
    header(fresh);
    if (game && route.startsWith("game/") && !game.live) showGame();
    return false;
  }
  return !unavailable && !state.blocked;
}
function endCover() {
  coverGeneration++;
  document.body.classList.remove("checking");
  $("checking").hidden = true;
}
function coverReview() {
  if (!(location.hash.startsWith("#game/") || route.startsWith("game/"))) return;
  coverGeneration++;
  document.body.classList.add("checking");
  $("checking").hidden = false;
}
async function onVisible() {
  if (document.hidden) {
    cancelBoardPoll();
    coverReview();
    if (phoneView?.image) {
      hidePairingCode(phoneView);
      showPhone(phoneView);
    }
    return;
  }
  if (!document.body.classList.contains("checking")) {
    poll(true);
    return;
  }
  const generation = coverGeneration;
  try {
    const fresh = await latestState();
    if (generation !== coverGeneration || !state) return;
    if (fresh.blocked || fresh.session !== state.session) {
      state.blocked = true;
      lockReview();
      header(fresh);
      if (game && !game.live) showGame();
    }
  } catch {
    if (generation === coverGeneration) lostContact();
  } finally {
    if (generation === coverGeneration && !document.hidden) {
      endCover();
      poll();
    }
  }
}
function lostContact() {
  if (!state || unavailable) return;
  unavailable = true;
  if (phoneView) {
    phoneView.request++;
    hidePairingCode(phoneView);
    phoneView.failed = true;
    showPhone(phoneView);
  }
  state.blocked = true;
  lockReview();
  updateDiagnostics();
  if (route === "squares") squareCheck?.(null);
  if (route === "board" && phoneLive()) showPhoneLive(phoneLive());
  else if (route === "board" && state.cells) {
    const heading = main.querySelector(".intro h1"),
      copy = main.querySelector(".intro .copy");
    if (heading) heading.textContent = "Recorder unreachable";
    if (copy)
      copy.textContent = "This is the last position received. Check the connection before continuing.";
  }
  if (route.startsWith("game/") && game && !game.live) showGame();
  $("top-status").textContent = phoneLive() ? "Windows app unreachable" : "Offline";
  $("device").setAttribute("aria-label", "Recorder unreachable. Display paused");
  $("device").className = "status warn";
  $("alert").textContent = phoneLive()
    ? "Lost contact with the Windows receiver. Retrying…"
    : "Lost contact with the recorder. Check the app or SSH tunnel. Retrying…";
  $("alert").hidden = false;
}
function cancelBoardPoll() {
  if (route !== "board" || !polling) return;
  polling.controller.abort();
  polling = null;
}
async function poll(resuming = false) {
  if (state && expiredContact(lastContact)) lostContact();
  // Focus can follow visibilitychange immediately. Share that fresh request,
  // but never wait for a regular board poll started before returning.
  if (polling && (expiredContact(polling.started) || (resuming && !polling.resuming)))
    cancelBoardPoll();
  if (polling || !state || document.hidden) return;
  const token = loading,
    pending = { started: contactTime(), controller: new AbortController(), resuming };
  polling = pending;
  try {
    const fresh = await latestState(pending);
    if (token !== loading || polling !== pending) return;
    if (busy || navigating) {
      if (!unavailable) header(fresh);
      if ($("readings") && state.session === fresh.session && !unavailable) {
        state = fresh;
        updateDiagnostics();
      }
      if (fresh.blocked && !state.blocked) {
        state.blocked = true;
        lockReview();
        if (route.startsWith("game/") && game && !game.live && !retryPage) showGame();
      }
      return;
    }
    if (retryPage) {
      navigate(false).catch(fail);
      return;
    }
    const resumePhone = unavailable && route === "board" && phoneLive() && phoneLive(fresh);
    if (unavailable) {
      unavailable = false;
      // The same host can restore a complete phone position from this reply,
      // or keep the selected step in an already verified sensor history.
      const resumeReadings = sensorKeys && route.startsWith("readings/");
      if (state.session !== fresh.session || !(resumePhone || resumeReadings)) {
        navigate(true).catch(fail);
        return;
      }
    }
    const old = state;
    state = fresh;
    header();
    updateDiagnostics();
    if (state.blocked) lockReview();
    if (old.session !== fresh.session) {
      lockReview();
      navigate(true).catch(fail);
      return;
    }
    const changed = fresh.library_revision !== old.library_revision;
    // Live snapshots have their own heartbeat and do not change the USB recorder version.
    const phoneChanged =
      resumePhone ||
      fresh.phone_receiving !== old.phone_receiving ||
      JSON.stringify(fresh.phone_live) !== JSON.stringify(old.phone_live);
    if (fresh.error !== old.error && (route.startsWith("activity") || route === "squares")) {
      if (route === "squares") go("board");
      else navigate(true).catch(fail);
      return;
    }
    if (route === "phone" && phoneView) {
      if (phoneChanged && $("phone-live-preview")) $("phone-live-preview").innerHTML = phoneLiveLink();
      if (
        changed ||
        fresh.device !== old.device ||
        fresh.blocked !== old.blocked ||
        fresh.error !== old.error ||
        performance.now() >= phoneView.checkAt
      )
        void phoneStatus(phoneView);
    } else if (route === "squares") {
      if (fresh.game_id) go("board");
      else squareCheck?.(fresh);
    } else if (route.startsWith("game/")) {
      if (state.blocked && !old.blocked) {
        showGame();
      }
      if (
        changed ||
        old.blocked !== state.blocked ||
        old.job?.state !== fresh.job?.state ||
        old.job?.token !== fresh.job?.token ||
        old.job?.id !== fresh.job?.id
      ) {
        navigate(true).catch(fail);
      } else if (old.evaluating !== fresh.evaluating && !evaluationRequest && tab === "analysis") {
        showGame();
      } else if (tab === "analysis" && fresh.job?.state === "running") {
        const p = main.querySelector("progress");
        if (p) {
          p.value = fresh.job.done;
          p.nextElementSibling.textContent =
            fresh.job.done + " of " + fresh.job.total + " positions · Stockfish";
        }
      }
    } else if (
      route === "board" && phoneChanged &&
      !fresh.device && !old.device && !fresh.game_id && !old.game_id &&
      fresh.draft === old.draft && fresh.error === old.error
    ) {
      showBoard();
      seen = fresh.version;
      lastPhase = phaseText(fresh);
    } else if (
      route === "board" &&
      (seen !== fresh.version ||
        lastPhase !== phaseText(fresh) ||
        fresh.game_id !== old.game_id ||
        fresh.device !== old.device ||
        phoneChanged ||
        (changed && fresh.game_id) ||
        JSON.stringify(fresh.players) !== JSON.stringify(old.players))
    ) {
      // The first move and a king signal can settle in the same transaction.
      const openingResult =
        !old.game_id &&
        old.phase === "result" &&
        fresh.phase === "setup" &&
        fresh.last_game_id &&
        fresh.last_game_id !== old.last_game_id;
      if (
        (openingResult || (old.game_id && fresh.last_game_id === old.game_id)) &&
        !fresh.game_id &&
        !modal.open &&
        fresh.phase !== "ready"
      ) {
        go("game/" + fresh.last_game_id);
      } else navigate(true).catch(fail);
    } else if (route === "library") {
      updateReviewSession();
      if (changed) await refreshLibrary();
    }
  } catch {
    if (token !== loading || polling !== pending) return;
    lostContact();
  } finally {
    if (polling === pending) polling = null;
  }
}
const deviceDialog = () =>
  dialog(
    "USB connection",
    state.error
      ? `<p>${esc(state.error)}</p>`
      : state.device
        ? `<p>${esc(state.cells ? "USB board connected. Confirm the pieces in the Board view." : state.message)}</p>
  ${state.fixed ? "<p>The service manages this USB port.</p>" : btn("disconnect", "Disconnect board", "plug", "secondary")}`
        : `<div class="stack">${portControls(true)}</div>`,
  );
function downloadLink(g, mode, text) {
  return btn("download-game", text, "download", "secondary wide", `data-game="${g.id}" data-mode="${mode}"`);
}
async function gamePGN(id, mode) {
  // A direct link could download the same row number from a different recorder.
  let res;
  try {
    res = await fetch(`/api/games/${id}/pgn?mode=${mode}`, {
      headers: actionHeaders(),
      signal: AbortSignal.timeout(20000),
    });
  } catch {
    throw Error("Cannot download. Check the recorder or SSH tunnel and try again.");
  }
  if (!res.ok) throw Error((await res.json().catch(() => ({}))).detail || "Could not export this game.");
  if (!res.headers.get("Content-Type")?.startsWith("application/x-chess-pgn"))
    throw Error("The recorder did not return a PGN file.");
  try {
    return await res.blob();
  } catch {
    throw Error("Incomplete PGN download. Reconnect and try again.");
  }
}
function saveDownload(blob, filename) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
function reviewImport(text, report) {
  const n = report.valid.length,
    excluded = report.rejected.length;
  overlayData = { text, report };
  dialog(
    "Review the import",
    `<p><strong>${n} of ${report.total} games passed.</strong> Nothing has been saved yet. Repeating this exact file skips saved games. If you repair a score, import only that game.</p>
    ${
      excluded
        ? `<p>Keep the original file. ${excluded} rejected game${excluded === 1 ? "" : "s"} will stay out of the library.</p>
      <div class="rejected stack tight" tabindex="0" role="region" aria-label="Rejected games">${report.rejected.map((r) => `<div><strong>Game ${r.index} · starts on line ${r.line}</strong><p>${esc(r.error)}</p></div>`).join("")}</div>
      ${link("rejections", "Save error list", "download")}`
        : ""
    }
    ${!n ? btn("close", "Close") : ""}`,
    "save-valid",
    n ? `Import ${n} valid game${n === 1 ? "" : "s"}` : "",
  );
}
let backupJob = null;
function showBackupStatus() {
  const box = $("backup-status");
  if (!box) return;
  const job = backupJob?.session === state.session ? backupJob : null;
  box.hidden = !job;
  box.textContent = job?.message || "";
  if (job?.hash) box.insertAdjacentHTML("beforeend", link("save-checksum", "Save checksum", "download"));
  for (const button of main.querySelectorAll('[data-action="backup"],[data-action="collection"]')) {
    button.disabled = Boolean(backupJob?.active);
  }
}
async function backup(full) {
  if (backupJob?.active) return;
  const job = {
    session: state.session,
    active: true,
    message: full
      ? "Verifying the database and original recorder snapshots. Large libraries can take several minutes."
      : "Preparing a verified database…",
  };
  backupJob = job;
  showBackupStatus();
  try {
    const request = { headers: actionHeaders() };
    if (full) Object.assign(request, { method: "POST", body: "{}" });
    const res = await fetch(full ? "/api/collection" : "/api/snapshot", request);
    if (!res.ok) {
      job.message =
        (await res.json().catch(() => ({}))).detail ||
        "Backup unavailable. Check free storage and try again.";
      return;
    }
    const hash = res.headers.get("X-SHA256");
    const blob = await res.blob();
    if (
      !/^[0-9a-f]{64}$/.test(hash) ||
      !blob.size ||
      blob.size !== Number(res.headers.get("Content-Length"))
    ) {
      job.message = "Incomplete backup. Reconnect and try again.";
      return;
    }
    const name = full
      ? "plykeep-" + hash.slice(0, 12) + ".zip"
      : "ledger-" + hash.slice(0, 12) + ".sqlite3";
    saveDownload(blob, name);
    const count = (key, unit) => {
      const n = res.headers.get(key);
      return n + " " + unit + (n === "1" ? "" : "s");
    };
    const counts = full
      ? count("X-Games", "game") + " · " + count("X-Archives", "recorder snapshot") + ". "
      : "";
    job.name = name;
    job.hash = hash;
    job.message =
      counts +
      "Check your downloads for " +
      name +
      ". Keep it private. " +
      (full ? "Save this checksum for Restore PlyKeep Games. " : "") +
      "SHA-256 " +
      hash;
    note("Verified backup prepared. Check your downloads.");
  } catch {
    job.message =
      "Could not download the backup. Check the connection and free space. For a large ZIP, use the bundle command on the PC.";
  } finally {
    job.active = false;
    showBackupStatus();
  }
}
async function action(el, event) {
  const act = el.dataset.action;
  const ticket = loading;
  const current = () => ticket === loading && route === (location.hash.slice(1) || "board");
  switch (act) {
    case "save-checksum": {
      const job = backupJob;
      if (job?.hash && job.session === state.session) {
        saveDownload(
          new Blob([job.hash + "\r\n"], { type: "text/plain;charset=UTF-8" }),
          job.name + ".sha256.txt",
        );
      }
      break;
    }
    case "close":
      modal.close();
      break;
    case "board":
      go("board");
      break;
    case "phone":
      go("phone");
      break;
    case "phone-screen":
      if (document.fullscreenElement === main) await document.exitFullscreen();
      else if (route === "board" && phoneLive()) await main.requestFullscreen();
      break;
    case "device": {
      const ports = state.fixed ? [] : await api("ports");
      if (current()) {
        usb = ports;
        deviceDialog();
      }
      break;
    }
    case "refresh": {
      const previous = el.closest("section,dialog")?.querySelector("[data-port]");
      const ports = await api("ports");
      if (!current() || !el.isConnected) return;
      usb = ports;
      if (modal.open) {
        const prior = previous?.selectedOptions[0]?.dataset.selection;
        deviceDialog();
        restorePort($("dialog-port"), prior);
      } else if (route === "board") showBoard();
      break;
    }
    case "connect": {
      const select = el.closest("dialog,section").querySelector("select");
      const selection = select.selectedOptions[0]?.dataset.selection;
      if (!select.value || !selection) throw Error("Select the USB board.");
      await api("connect", { device: select.value, selection });
      if (current()) {
        modal.close();
        go("board");
      }
      break;
    }
    case "disconnect":
      await api("disconnect", {});
      if (current()) {
        modal.close();
        await navigate(true);
      }
      break;
    case "example": {
      const sample = await api("example", {});
      if (current()) go("game/" + sample.id);
      break;
    }
    case "players":
      editForm(null);
      break;
    case "edit":
      editForm(game);
      break;
    case "repair":
      await fixForm();
      break;
    case "resume":
      overlayData = { cells: state.cells };
      dialog(
        "Continue from your score",
        `<p>Only use a known score starting at move one. The final position must match all the pieces on the board. Earlier moves will be marked as entered manually.</p>
        <label>Moves in order<textarea rows="4" name="moves" placeholder="d4 Nf6 c4" maxlength="3328" spellcheck="false" required></textarea></label>
        <p>Use SAN or UCI separated by spaces. Omit move numbers. Wait until the board is still.</p>`,
        "resume",
        "Start recording here",
      );
      break;
    case "resume-note":
    case "note":
    case "note-line": {
      const paused = pausedFor(game);
      const resume =
        act === "resume-note"
          ? paused[Number(el.dataset.index)]
          : paused.findLast((item) => item.revision === game.revision && item.ply === ply);
      if (act === "resume-note") {
        if (!resume) return;
        setPly(resume.ply);
        if (resume.revision !== game.revision) {
          overlayData = { fromTrial: true, resume };
          dialog(
            "Note from an earlier version",
            `<p>The game changed while this note was paused. Copy any text you want to keep into the latest note.</p><label>Unsaved text<textarea rows="6" readonly></textarea></label><p>${resume.starred ? "Bookmarked" : "No bookmark"} · ${esc(resume.label)}</p>${btn("discard-note", "Discard unsaved copy", "", "secondary")}`,
          );
          modal.querySelector("textarea").value = resume.text;
          return;
        }
      }
      const original = game.annotations?.[ply],
        entry = resume || original;
      const trial = act === "note-line";
      if (trial && (!branch?.manual || !branch.san || state.blocked)) return;
      const text = [entry?.text, trial ? "Variation · " + branch.san : ""].filter(Boolean).join("\n");
      if (text.length > 2048)
        throw Error(
          "Shorten the current note or variation first. Each position has room for 2,048 characters.",
        );
      const draft = { uid: game.uid, revision: game.revision, ply, label: moveText(game, ply) };
      overlayData = {
        id: game.id,
        revision: game.revision,
        ply,
        fromTrial: trial || !!resume,
        resume,
        original,
        draft,
      };
      dialog(
        "Note on " + moveText(game, ply),
        `<label>Position note<textarea rows="4" name="text" maxlength="2048" placeholder="What did you consider here?"></textarea></label>
        <label class="checkrow"><input type="checkbox" name="starred" ${entry?.starred ? "checked" : ""}>Bookmark this position</label>
        <p>Personal notes and bookmarks appear in both PGN exports. Clear both fields to remove an entry.</p>${resume ? link("discard-note", "Discard unsaved copy") : ""}`,
        "note",
        "Save note",
      );
      // HTML parsing would swallow the first line break in a resumed draft.
      modal.querySelector("textarea").value = text;
      break;
    }
    case "discard-note":
      forgetNote(overlayData);
      modal.close();
      showGame();
      break;
    case "option": {
      const op = overlayData.options[el.dataset.index];
      const chosen = op.san.join(" ") || "Takeback";
      overlayData.selected = op;
      dialog(
        "Confirm correction",
        `<p>Undo ${op.rollback} half-move(s) and record the following line.</p><h3>${esc(chosen)}</h3>${op.next ? "<p>" + esc(op.next) + " to move.</p>" : ""}`,
        "option",
        "Confirm correction",
      );
      break;
    }
    case "recover":
    case "correct": {
      overlayData = { id: game.id, revision: game.revision };
      const op = act === "recover" ? game.choices[el.dataset.index] : null;
      const line = op ? proposal(game, op) : game.positions.slice(1).map((p) => p.san);
      const score =
        game.draft && !op
          ? "*"
          : op && op.outcome !== "*"
            ? op.outcome
            : game.draft?.reported_result || game.result;
      dialog(
        game.draft ? "Confirm the complete score" : "Correct a copy",
        `<p>${game.draft ? "Check every move, including the end. Save only a line you played. The original draft stays available." : "Edit the move list in SAN or UCI. The original game keeps its review and position notes."}</p><label>Moves in order<textarea rows="5" spellcheck="false" name="moves" required>${esc(line.join(" "))}</textarea></label>${selectResult(score)}`,
        "copy",
        "Save as new game",
      );
      break;
    }
    case "finish":
      overlayData = { id: game?.id || 0, revision: game?.revision || 0, draft_key: state.draft_key };
      dialog(
        state.draft ? "Save draft" : "Finish game",
        `<p>${state.draft ? "Review the missing moves before exporting or analysing. Choose the reported result if known." : halfMoves(game.moves.length) + " saved. Choose the result, then reset the pieces for the next game."}</p>${flagBox(game)}${selectResult()}`,
        "finish",
        state.draft ? "Save for review" : "Finish and review",
      );
      break;
    case "lastgame":
      go("game/" + state.last_game_id);
      break;
    case "flip":
      flip = !flip;
      if (route === "board") showBoard();
      else showGame();
      break;
    case "first":
      setPly(0);
      break;
    case "prev":
      setPly(ply - 1);
      break;
    case "next":
      setPly(ply + 1);
      break;
    case "last":
      setPly(game.moves.length);
      break;
    case "jump":
      setPly(el.dataset.ply);
      break;
    case "before":
      setPly(ply - 1, true);
      break;
    case "moves":
    case "analysis":
      stopEvaluation();
      tab = act;
      branch = null;
      showArrow = false;
      showGame();
      break;
    case "chart": {
      const box = el.getBoundingClientRect();
      if (event.detail) setPly(Math.round(((event.clientX - box.left) * game.moves.length) / box.width));
      else setPly(ply + 1);
      break;
    }
    case "arrow":
      showArrow = !showArrow;
      showGame();
      if (showArrow) revealBoard();
      break;
    case "line": {
      const before = ply;
      const preview = await api("games/" + game.id + "/line/" + ply);
      if (!(await reviewStillAvailable(ticket))) return;
      if (current() && before === ply && !unavailable && !state.blocked) {
        branch = { ...preview, step: 0 };
        showArrow = false;
        showGame();
        revealBoard();
      }
      break;
    }
    case "try":
      await explore(branch ? branch.positions.slice(1, branch.step + 1).map((p) => p.uci) : []);
      break;
    case "practice":
      await practiceAt(0);
      break;
    case "practice-next":
      await practiceAt(branch.practice.index + 1, branch.practice);
      break;
    case "practice-retry":
      await practiceAt(branch.practice.index, branch.practice);
      break;
    case "practice-reveal": {
      const practice = branch?.practice;
      if (!practice || branch.step) break;
      const move = practice.points[practice.index].best;
      await explore([move], 1, move.slice(2, 4), false, { ...practice, revealed: true });
      break;
    }
    case "practice-explore": {
      if (!branch?.practice || !branch.step || !(await reviewStillAvailable(ticket))) break;
      if (!current() || !branch?.practice || state.blocked) break;
      branch.practice = null;
      showGame();
      revealBoard();
      focusSquare(branch.cursor);
      break;
    }
    case "square":
      await chooseSquare(el.dataset.index);
      break;
    case "promote": {
      if (!branch?.manual || branch !== overlayData.source) return;
      const move = overlayData.candidates[Number(el.dataset.index)];
      modal.close();
      await trialMove(move);
      break;
    }
    case "reset-line":
      await explore([]);
      break;
    case "trial-earlier":
      if (branch?.manual && ply > 0) {
        exitBranch();
        setPly(ply - 1);
        await explore([]);
      }
      break;
    case "try-best":
      if (branch?.evaluation) await trialMove(branch.evaluation.position.best);
      break;
    case "evaluate": {
      const b = branch;
      if (!b?.manual || state.blocked || unavailable || evaluationRequest) return;
      const controller = new AbortController();
      evaluationRequest = controller;
      el.disabled = true;
      el.textContent = "Evaluating…";
      try {
        const answer = await api(
          "games/" + game.id + "/evaluate",
          { ply, moves: b.history.slice(0, b.step), revision: game.revision },
          controller.signal,
        );
        if (controller.signal.aborted || !(await reviewStillAvailable(ticket))) return;
        if (controller.signal.aborted || !current() || branch !== b || state.blocked || unavailable) return;
        evaluationRequest = null;
        b.evaluation = answer;
        b.selected = "";
        showGame();
        $("review-text").textContent =
          answer.engine + " · " + prettyEval(answer.position) + " · " + answer.position.line.join(" ");
      } catch (err) {
        if (!controller.signal.aborted && current()) throw err;
      } finally {
        if (controller === evaluationRequest) {
          evaluationRequest = null;
          if (
            branch === b &&
            !el.isConnected &&
            !state.blocked &&
            !unavailable &&
            route === "game/" + game?.id
          )
            showGame();
        }
        if (el.isConnected) {
          el.disabled = false;
          el.textContent = "Evaluate this position";
        }
      }
      break;
    }
    case "branch-prev":
      if (branch) await branchAt(branch.step - 1);
      break;
    case "branch-next":
      if (branch) await branchAt(branch.step + 1);
      break;
    case "branch-jump":
      await branchAt(Number(el.dataset.index));
      revealBoard();
      break;
    case "exit-line":
      exitBranch();
      break;
    case "quick":
    case "deep": {
      const job = await api("games/" + game.id + "/analyse", { preset: act });
      if (current()) {
        state.job = job;
        tab = "analysis";
        showGame();
      }
      break;
    }
    case "cancel":
      await api("cancel", el.dataset.token ? { token: el.dataset.token } : {});
      break;
    case "review-games":
      reviewChoices();
      break;
    case "select-reviews": {
      const clear = Boolean(modal.querySelector("input[name=game]:checked"));
      let total = 0;
      modal.querySelectorAll("input[name=game]").forEach((box, index) => {
        total += Number(box.dataset.plies);
        box.checked = !clear && index < 12 && total <= 4096;
      });
      updateReviewChoices();
      break;
    }
    case "dismiss-review":
      dismissedReview = state.job?.token;
      updateReviewSession();
      break;
    case "import":
      dialog(
        "Import PGN",
        `<p>Choose a UTF-8 file of standard chess games with final result markers. Main lines only, up to 2 MiB and 256 games. Original comments are kept in the source download.</p><label>PGN file<input type="file" name="file" accept=".pgn,.txt" required></label>
        <label class="checkrow"><input type="checkbox" name="preview">Check a file with damaged games</label><p>Normally the whole file must pass. Use this option to review a multi-game file with separate Event headers and choose whether to save the valid scores.</p>`,
        "import",
        "Import games",
      );
      break;
    case "rejections": {
      const details = overlayData.report.rejected.map(
        (r) => `Game ${r.index} · Event line ${r.line} · ${r.error}`,
      );
      saveDownload(
        new Blob([details.join("\r\n") + "\r\n"], { type: "text/plain;charset=UTF-8" }),
        "games-to-check.txt",
      );
      break;
    }
    case "batch":
      dialog(
        "Export games",
        `<p>Download all confirmed scores or choose one played date. Includes personal notes and corrected copies. Skips live games, drafts, examples and empty scores.</p>
        <label>Played date · optional<input type="date" name="played"></label>
        <p>Library filters do not apply. A PGN can contain up to 256 games, 25,000 half-moves and 2 MiB. For a full backup including sensor data, use Activity.</p>`,
        "batch",
        "Download PGN",
      );
      break;
    case "export":
      dialog(
        "Export game",
        `<p>${esc(game.white)} vs ${esc(game.black)} · ${esc(gameResult(game))}</p>${downloadLink(game, "plain", "Clean score with game notes")}${game.analysis && !state.blocked ? downloadLink(game, "annotated", "With engine annotations") : ""}${game.has_original ? downloadLink(game, "original", "Original imported PGN") : ""}`,
      );
      break;
    case "download-game":
    case "annotated": {
      const id = el.dataset.game || game.id,
        mode = el.dataset.mode || "annotated";
      const blob = await gamePGN(id, mode);
      if (mode === "annotated" && !(await reviewStillAvailable(ticket))) return;
      if (!current() || !el.isConnected) return;
      saveDownload(blob, `game-${id}-${mode}.pgn`);
      if (act === "download-game") modal.close();
      break;
    }
    case "clear":
      filter = by = "";
      await refreshLibrary("open");
      break;
    case "more":
      await refreshLibrary("more");
      break;
    case "retry-search":
      await refreshLibrary("search");
      break;
    case "activity":
      await navigate(true);
      break;
    case "phone-start":
    case "phone-pause":
    case "phone-refresh":
    case "phone-invite":
    case "phone-cancel": {
      if (!phoneView || !current()) return;
      const host = act === "phone-start" ? $("phone-address").value : undefined;
      if (host === "") throw Error("Choose this PC’s private address first.");
      await phoneStatus(phoneView, act === "phone-refresh" ? undefined : act.slice(6), host);
      break;
    }
    case "phone-revoke":
      dialog(
        "Revoke all phones?",
        "<p>This pauses the receiver, cancels the pairing code and ends access for every paired phone. To sync again, enable the receiver and pair each phone again.</p><p>Your saved games and recordings stay intact.</p>",
        "revoke-phones",
        "Revoke all phones",
      );
      break;
    case "earlier":
      if (!navigating) await activityPage(ticket, true);
      break;
    case "wireless":
      dialog(
        "Pull from board",
        `<p>For a Raspberry Pi, use the private SSH tunnel on this computer, listening on 127.0.0.1 port 8766. Only connect to a recorder you trust.</p>
        <p>A full verified snapshot is saved locally. Closed games are added to Games. Existing scores and edits stay intact.</p>${phoneGuide()}${guides()}`,
        "pull",
        "Pull archive",
      );
      break;
  }
}
function moveArray(text) {
  return text.trim().split(/\s+/).filter(Boolean);
}
async function whileSaving(form, write) {
  // FormData is already captured. Don't accept edits that a late reply would erase.
  const controls = [...form.elements].filter((el) => !el.disabled);
  const button = form.querySelector('[type="submit"]'),
    previous = button.textContent;
  form.setAttribute("aria-busy", "true");
  for (const input of controls) input.disabled = true;
  button.textContent = "Saving…";
  try {
    return await write();
  } finally {
    form.removeAttribute("aria-busy");
    button.textContent = previous;
    for (const input of controls) input.disabled = false;
  }
}
async function submit(form) {
  const values = Object.fromEntries(new FormData(form)),
    type = form.dataset.submit,
    d = overlayData;
  const ticket = loading;
  const current = () => ticket === loading && form.isConnected && modal.open;
  if (type === "revoke-phones" && phoneView) {
    const confirmed = await whileSaving(form, () => phoneStatus(phoneView, "revoke"));
    if (current()) {
      if (!confirmed) throw Error("Could not confirm revocation. Check the receiver and try again.");
      modal.close();
      note("Access revoked for all phones. The receiver is off.");
    }
    return;
  }
  if (type === "review-games") {
    const selected = new Set(new FormData(form).getAll("game").map(Number));
    const chosen = d.reviewGames.filter((g) => selected.has(g.id));
    if (!chosen.length || chosen.length > 12) throw Error("Choose between 1 and 12 scores.");
    const job = await api("review-games", { games: chosen });
    if (!current()) return;
    state.job = job;
    modal.close();
    updateReviewSession();
    $("review-session")?.scrollIntoView({ block: "nearest" });
    return;
  }
  if (type === "batch") {
    const date = values.played.replaceAll("-", ".");
    let res;
    try {
      res = await fetch("/api/export" + (date ? "?date=" + encodeURIComponent(date) : ""), {
        headers: actionHeaders(),
      });
    } catch {
      throw Error("Cannot download. Check the recorder or SSH tunnel and try again.");
    }
    if (!res.ok)
      throw Error((await res.json().catch(() => ({}))).detail || "Export failed. Check the selected date.");
    const blob = await res.blob();
    if (!current()) return;
    saveDownload(blob, "games-" + (values.played || "all") + ".pgn");
    modal.close();
    note(`${res.headers.get("X-Included")} exported · ${res.headers.get("X-Omitted")} skipped`);
    return;
  }
  if (type === "import" || type === "save-valid") {
    let text = d.text;
    if (type === "import") {
      if (values.file.size > 2097152) throw Error("Use a PGN file of 2 MiB or less.");
      try {
        text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(
          await values.file.arrayBuffer(),
        );
      } catch {
        throw Error("Save the file as UTF-8 and try again.");
      }
      if (!current()) return;
      if (values.preview) {
        const report = await api("import/preview", text);
        if (current()) reviewImport(text, report);
        return;
      }
    }
    const summary = await whileSaving(form, () =>
      api(type === "import" ? "import" : "import/valid?digest=" + d.report.digest, text),
    );
    note(
      `${summary.imported} imported · ${summary.skipped} already saved${summary.rejected?.length ? " · " + summary.rejected.length + " rejected" : ""}`,
      true,
    );
    if (!current()) return;
    modal.close();
    filter = by = "";
    go(summary.ids.length === 1 ? "game/" + summary.ids[0] : "library");
    return;
  }
  if (type === "players") await api("players", values);
  if (type === "resume") {
    await api("resume", { cells: d.cells, moves: moveArray(values.moves) });
    note("Score matched. Recording has resumed.");
  }
  if (type === "note" || type === "edit") {
    return whileSaving(form, async () => {
      const changes =
        type === "note"
          ? { revision: d.revision, ply: d.ply, text: values.text, starred: values.starred === "on" }
          : { ...values, result: values.result || "*", revision: d.revision };
      await api("games/" + d.id + "/" + type, changes, AbortSignal.timeout(16000));
      if (type === "note") forgetNote(d);
      if (!current()) return;
      if (d.fromTrial) {
        stopEvaluation();
        branch = null;
        tab = "moves";
      }
      await navigate(true);
      if (form.isConnected) modal.close();
    });
  }
  if (type === "finish") {
    const answer = await api("games/" + d.id + "/finish", {
      result: values.result,
      revision: d.revision,
      draft_key: d.draft_key,
    });
    if (!current()) return;
    modal.close();
    go("game/" + answer.id);
    return;
  }
  if (type === "option" || type === "repair") {
    const op =
      type === "option" ? d.selected : { rollback: Number(values.rollback), moves: moveArray(values.moves) };
    const answer = await api("repair", {
      id: d.id,
      cells: d.cells,
      revision: d.revision,
      rollback: op.rollback,
      moves: op.moves,
    });
    note("Correction saved to the game log.");
  }
  if (type === "copy") {
    const copy = await api("games/" + d.id + "/copy", {
      revision: d.revision,
      result: values.result,
      moves: moveArray(values.moves),
    });
    if (!current()) return;
    modal.close();
    go("game/" + copy.id);
    return;
  }
  if (type === "pull") {
    const r = await api("pull", {});
    if (!current()) return;
    filter = by = "";
    const differences = r.differences || [];
    const label = r.conflicts === 1 ? "1 differing copy" : r.conflicts + " differing copies";
    dialog(
      "Archive saved",
      `<p>${r.imported} new game${r.imported === 1 ? "" : "s"} · ${r.skipped} skipped · ${r.active} still live · ${label}</p>
      ${r.active ? "<p>Pull again after play to add the open game.</p>" : ""}
      ${r.capacity_warning ? `<p class="notice">${esc(r.capacity_warning)}</p>` : ""}
      ${
        r.conflicts
          ? `<p>Both versions are preserved. Local edits count as differences. Open a desktop game to review it.</p>
      <div class="rejected stack tight" role="group" aria-label="Differing desktop games">
        ${differences.map((row) => `<a class="link" href="#game/${esc(row.id)}">Game #${esc(row.id)} · ${esc(row.categories.join(", "))}</a>`).join("")}
      </div>`
          : ""
      }
      <details class="small muted"><summary>Pi snapshot · ${esc(r.archive.slice(7, 19))}</summary>
        <p class="break">${esc(r.archive)}</p><p>Examples stay in the snapshot.</p></details>
      ${btn("close", "Done")}`,
    );
    if (route === "library") await navigate(true);
    return;
  }
  if (!current()) return;
  await navigate(true);
  modal.close();
}
async function run(el, fn) {
  if (busy) return;
  const operation = Symbol();
  busy = operation;
  activeButton = el;
  const original = el?.disabled;
  if (el) el.disabled = true;
  try {
    await fn();
  } catch (err) {
    if (/game changed|unchanged, finished game/i.test(err.message)) await navigate(true).catch(() => {});
    fail(err);
  } finally {
    if (busy === operation) {
      busy = false;
      activeButton = null;
    }
    if (el) el.disabled = original;
  }
}
document.addEventListener("fullscreenchange", () => {
  if (route === "board" && phoneLive()) showPhoneLive(phoneLive());
});
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-action]");
  if (!button) return;
  if (button.dataset.action === "backup" || button.dataset.action === "collection") {
    // Long backups run independently so the board controls stay available.
    backup(button.dataset.action === "collection").catch(fail);
    return;
  }
  if (button.dataset.action === "evaluate") {
    if (!busy) action(button, event).catch(fail);
    return;
  }
  if (
    button.dataset.action === "close" &&
    modal.querySelector('form[data-submit="import"]:not([aria-busy="true"])')
  ) {
    modal.close();
    return;
  }
  run(button, () => action(button, event));
});
modal.addEventListener("cancel", (event) => {
  if (modal.querySelector('[aria-busy="true"]')) event.preventDefault();
});
modal.addEventListener("submit", (event) => {
  event.preventDefault();
  if (event.target.dataset.submit) run(event.submitter, () => submit(event.target));
});
document.addEventListener("change", (event) => {
  if (event.target.name === "game" && overlayData.reviewGames) updateReviewChoices();
  if (event.target.name === "preview")
    modal.querySelector('[type="submit"]').textContent = event.target.checked
      ? "Review file"
      : "Import games";
  if (event.target.id === "routine") {
    includeRoutine = event.target.checked;
    $("earlier").hidden = true;
    navigate(true).catch(fail);
  }
  if (event.target.hasAttribute("data-port"))
    event.target.closest("section,dialog").querySelector('[data-action="connect"]').disabled =
      !event.target.value;
  if (event.target.id === "phone-address")
    main.querySelector("[data-action=phone-start]").disabled = !event.target.value;
  if (event.target.id === "filter") {
    by = event.target.value;
    searchGames();
  }
});
document.addEventListener("input", (event) => {
  if (event.target.id === "search") {
    filter = event.target.value;
    searchGames();
  }
});
document.addEventListener("keydown", (event) => {
  if (!modal.open && sensorKeys && route.startsWith("readings/")) {
    sensorKeys(event);
    return;
  }
  if (
    event.target.closest(".notes,textarea,input,select") ||
    modal.open ||
    event.ctrlKey ||
    event.altKey ||
    event.metaKey ||
    !route.startsWith("game/") ||
    !game ||
    game.draft
  )
    return;
  if (branch) {
    if (event.key === "Escape") {
      if (branch.manual && branch.selected) {
        branch.selected = "";
        showGame();
        focusSquare(branch.cursor);
      } else exitBranch();
      return;
    }
    if (branch.manual && event.target.matches('[data-action="square"]')) {
      const i = idx(event.target.dataset.index),
        v = flip ? 63 - i : i;
      const clamp = (x) => Math.max(0, Math.min(7, x));
      const row = Math.floor(v / 8),
        col = v % 8;
      const next = {
        ArrowLeft: row * 8 + clamp(col - 1),
        ArrowRight: row * 8 + clamp(col + 1),
        ArrowUp: clamp(row - 1) * 8 + col,
        ArrowDown: clamp(row + 1) * 8 + col,
        Home: row * 8,
        End: row * 8 + 7,
      }[event.key];
      if (next != null) {
        event.preventDefault();
        if (!busy) focusSquare(square(flip ? 63 - next : next));
      }
      return;
    }
    if (branch.practice) return;
    const step = {
      ArrowLeft: branch.step - 1,
      ArrowRight: branch.step + 1,
      Home: 0,
      End: branch.manual ? branch.history.length : branch.positions.length - 1,
    }[event.key];
    if (step != null) {
      event.preventDefault();
      run(null, () => branchAt(step));
    }
    return;
  }
  const to = { ArrowLeft: ply - 1, ArrowRight: ply + 1, Home: 0, End: game.moves.length }[event.key];
  if (to != null) {
    event.preventDefault();
    setPly(to);
  }
});
window.addEventListener("hashchange", () => navigate().catch(fail));
window.addEventListener("beforeunload", (event) => {
  if (!hasUnsavedNote()) return;
  event.preventDefault();
  event.returnValue = "";
});
document.addEventListener("visibilitychange", onVisible);
window.addEventListener("focus", () => {
  if (route === "board" && phoneLive() && !document.hidden) poll(true);
});
window.addEventListener("pagehide", coverReview);
window.addEventListener("pageshow", onVisible);
setInterval(poll, 700);
navigate().catch((err) => {
  $("top-status").textContent = "Offline";
  $("device").className = "status warn";
  main.textContent = err.message;
  setTimeout(() => location.reload(), 3000);
});
