"use strict";

// The worker sees only a closed score. Android and the journal also guard access.
const postGame = (() => {
  let job = null,
    report = null,
    issue = "",
    unavailable = false;

  function reason() {
    if (unavailable || state.error || !state.phase || state.stalled)
      return "Check the recorder before starting a review.";
    if (state.usb || state.game_id || state.pending || state.draft)
      return "Finish the game and disconnect the board for analysis.";
    if (state.clockRunning) return "Pause the table clock for analysis.";
    if (!state.canReview || document.hidden) return "Analysis is available after play.";
    if (game.draft || game.flags?.length) return "Check this score on the PC before analysing it.";
    if (!game.moves?.length) return "No moves to analyse.";
    return "";
  }

  function score(p) {
    if (p.result !== "*") return p.result === "1/2-1/2" ? "Draw" : p.result;
    if (p.mate != null) return (p.mate > 0 ? "+M" : "−M") + Math.abs(p.mate);
    return (p.cp > 0 ? "+" : "") + (p.cp / 100).toFixed(2).replace("-", "−");
  }

  // White's estimated score uses the same win plus half-draw convention as Windows.
  function chart(rows) {
    const x = (i) => ((i * 300) / Math.max(1, rows.length - 1)).toFixed(2);
    if (!rows.every((p) => p.wdl)) return "";
    const y = (p) => (63 - (60 * (p.wdl[0] + p.wdl[1] / 2)) / 1000).toFixed(2);
    const points = rows.map((p, i) => x(i) + "," + y(p)).join(" ");
    return `<div class="evalPlot">
      <svg role="img" aria-label="White’s estimated score over the game" viewBox="0 0 300 66" preserveAspectRatio="none">
        <rect width="300" height="66" fill="#f6f5ed" />
        <polygon points="0,66 ${points} 300,66" fill="#cbe1d1" />
        <path d="M0 33H300" stroke="#889b8e" stroke-dasharray="4,3"/>
        <polyline points="${points}" stroke="#234f42" fill="none" stroke-width="1.7" stroke-linejoin="round"/>
        <path d="M${x(step)} 0V66" stroke="#88431d" stroke-width="1.6"/>
        <circle cx="${x(step)}" cy="${y(rows[step])}" r="3.7" fill="#88431d" />
      </svg>
      <input type="range" id="plotStep" min="0" max="${rows.length - 1}" value="${step}" aria-label="Jump to a position on the analysis graph">
    </div>`;
  }

  function turns(rows) {
    return rows
      .slice(1)
      .map((p, i) => {
        const white = game.positions[i].fen.split(" ")[1] === "w";
        const against = (s) => s.mate != null && (white ? s.mate < 0 : s.mate > 0);
        const mate = against(p) && !against(rows[i]);
        const swing = p.swing || 0;
        return { i, mate, swing, different: rows[i].best && rows[i].best !== game.moves[i] };
      })
      .filter((p) => p.different && (p.mate || p.swing >= 10))
      .sort((a, b) => b.swing - a.swing || Number(b.mate) - Number(a.mate))
      .slice(0, 3)
      .map(({ i, mate, swing }) => {
        const san = game.positions[i + 1].san;
        const move = Math.floor(i / 2) + 1 + (i % 2 ? "… " : ". ") + san;
        return `<button class="moment ${i === step ? "current" : ""}" data-do="moment-${i}">
          <strong>${esc(move)}</strong><span>${mate ? "Allows mate" : "−" + swing.toFixed(1) + " pp"}</span>
          ${icon("right", 16)}</button>`;
      })
      .join("");
  }

  function result() {
    const rows = report.positions;
    const p = rows[step];
    const played = game.positions[step + 1]?.san;
    const moves = p.line.slice(0, 5);
    const moments = turns(rows);
    const choice = played ? `Played <b>${esc(played)}</b> · ` : "";
    const current =
      p.result !== "*"
        ? p.mate === 0
          ? "Checkmate"
          : "Drawn position"
        : `${choice}${game.positions[step].fen.split(" ")[1] === "w" ? "White" : "Black"}’s top move <b>${esc(moves[0])}</b>`;
    return `<section class="card stack gap analysisCard">
      <div class="between"><h3>${esc(report.engine)}</h3><strong class="evalNumber">${esc(score(p))}</strong></div>
      <div class="stack tight"><p>${current}</p>
      ${moves.length > 1 ? `<p class="caption">Line · ${esc(moves.join(" "))}</p>` : ""}</div>
      ${chart(rows)}
      <p class="caption">Positive scores favour White. Tap the graph to move through the game.</p>
      <div class="stack tight"><h3>Turning points</h3>
      ${moments || '<p class="caption">No large drops with a clear alternative found.</p>'}
      ${moments ? '<p class="caption">Tap a move to see the position before it. Drops are in percentage points of estimated score.</p>' : ""}
      </div>
      <div class="between"><span class="caption">${game.id ? "Saved on this phone" : "Example review"}</span>${link("hideReview", "Hide")}</div>
      ${game.id ? button("reviewPGN", "Save annotated PGN", "download", "secondary") : ""}
    </section>`;
  }

  function content() {
    const why = reason();
    if (why) return `<p class="caption">${esc(why)}</p>`;
    if (job)
      return `<section class="card stack gap analysisCard"><div class="between"><h3>Analysing on this phone</h3>
        ${link("stopReview", "Stop", "close")}</div>
        <progress aria-label="Analysed positions" max="${job.total}" value="${job.done}"></progress>
        <p class="caption" role="status">${job.done} of ${job.total} positions · Keep this screen open</p></section>`;
    if (report) return result();
    return `<div class="stack tight">
      ${issue ? trouble(issue) : ""}
      ${button("analyse", game.analysed ? "Show analysis" : "Analyse game", "analysis", "secondary")}
      <p class="caption centre">Stockfish 19 Lite · Offline on this phone</p>
    </div>`;
  }

  function paint() {
    const area = $("quickReview");
    if (route === "review" && area) area.innerHTML = content();
  }

  function cancel(r) {
    if (!r?.token) return;
    call("review", { mode: "cancel", id: r.id, token: r.token }).catch(() => {});
    r.token = null;
  }

  function stop(note = "") {
    const r = job;
    job = null;
    report = null;
    issue = note;
    r?.engine?.close();
    cancel(r);
  }

  function suspend() {
    if (route === "review" && (job || report)) {
      stop(job ? "Analysis stopped. Keep the review open to finish." : "");
      paint();
    }
  }

  function observe(ok, previous) {
    const changed = unavailable !== !ok;
    unavailable = !ok;
    if (route !== "review") return;
    if (reason() && (job || report)) {
      stop();
      paint();
    } else if (
      changed ||
      ["canReview", "clockRunning", "usb", "game_id", "draft", "pending", "phase", "stalled", "error"].some(
        (k) => state[k] !== previous[k],
      )
    )
      paint();
  }

  async function start() {
    if (job || route !== "review" || reason()) return;
    stopPlaying();
    issue = "";
    const r = { id: game.id, done: 0, total: game.positions.length };
    job = r;
    draw(true);
    try {
      if (game.analysed) {
        const saved = await call("review", { id: r.id, mode: "load" });
        if (r !== job || reason()) return;
        if (saved.report) {
          report = saved.report;
          return;
        }
      }
      const initial = await call("review", { id: r.id, mode: "start" });
      r.token = initial.token;
      if (r !== job || reason()) return;
      r.engine = new window.OfflineEngine();
      await r.engine.start();
      let result = initial;
      while (r === job && !reason() && !result.report) {
        const ply = result.next;
        if (!Number.isInteger(ply) || ply !== r.done || ply >= r.total)
          throw Error("Unexpected position. Reopen this game.");
        const info = await r.engine.search(game.start_fen, game.moves.slice(0, ply));
        if (r !== job || reason()) return;
        result = await call("review", { id: r.id, mode: "step", token: r.token, ply, info });
        if (r !== job || reason()) return;
        r.done++;
        if (result.report) {
          r.token = null;
          report = result.report;
          game.analysed = true;
        } else {
          const bar = document.querySelector("#quickReview progress");
          if (bar) {
            bar.value = r.done;
            bar.nextElementSibling.textContent =
              r.done + " of " + r.total + " positions · Keep this screen open";
          }
        }
      }
    } catch (error) {
      if (r === job) issue = (error.message || "Review unavailable.") + " Your score is unchanged.";
    } finally {
      r.engine?.close();
      cancel(r);
      if (r === job) {
        job = null;
        if (reason()) report = null;
        paint();
      }
    }
  }

  return { content, start, stop, paint, observe, suspend };
})();
window.ledgerSuspend = postGame.suspend;
