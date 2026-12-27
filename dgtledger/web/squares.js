/** Optional bench check. Only existing full dumps can confirm a square. */
const path = Array.from({ length: 64 }, (_, i) => {
  const row = Math.floor(i / 8),
    col = i % 8;
  return (7 - row) * 8 + (row % 2 ? 7 - col : col);
});
const name = (i) => "abcdefgh"[i % 8] + (8 - Math.floor(i / 8));
const EMPTY = ".".repeat(64);
const fresh = (s) =>
  s?.sweep &&
  s.phase === "setup" &&
  !s.blocked &&
  s.link === "connected" &&
  s.dump_age != null &&
  s.dump_age >= 0 &&
  s.dump_age <= 4 &&
  s.sweep.raw?.length === 64;

export function showSquares(root, { board, icon, saveDownload }) {
  root.innerHTML = `<section id="square-check" class="shell">
    <div class="stage review-stage">
      <div class="line branch-head">
        <span class="eyebrow">Placement guide</span>
        <a class="link" href="#board">${icon("back")} Return to board</a>
      </div>
      <div class="line"><strong class="target-square"></strong><span class="scan-count"></span></div>
      <div class="scan-map"></div>
      <progress value="0" max="64" class="wide" aria-label="Squares confirmed"></progress>
      <div class="small muted">✓ Observed · × Skipped · Pawn marks the next square</div>
    </div>
    <aside class="stack">
      <div class="stack tight">
        <div class="eyebrow">Optional hardware test</div>
        <h1>Check each square</h1>
        <p class="copy">Allow several minutes. Keep one white pawn on each target until a full reading confirms it, normally about three seconds. Keep the dashboard visible.</p>
      </div>
      <section class="panel stack">
        <div class="best stack tight" role="status" aria-atomic="true">
          <h2 class="subhead" id="scan-prompt"></h2><p id="scan-detail"></p>
        </div>
        <div id="scan-missing" class="copy" hidden></div>
        <button type="button" class="btn" id="scan-start">Start check</button>
        <button type="button" class="btn secondary" id="scan-skip" hidden>Skip this square</button>
        <button type="button" class="btn" id="scan-report" hidden>Save test report</button>
        <button type="button" class="link" id="scan-reset" hidden>Start over</button>
      </section>
      <div class="stack tight">
        <h2 class="subhead">If a square is missed</h2>
        <p class="copy">Centre the pawn. Try a different white pawn and move nearby electronics away. A skipped square may reflect placement, interference or a faulty piece. This check cannot diagnose the cause.</p>
        <p class="copy">The guide keeps progress in this tab until you leave. The recorder continues to log USB readings. Set up the starting position only after the check.</p>
      </div>
    </aside>
  </section>`;
  const el = (s) => root.querySelector(s);
  const start = el("#scan-start"),
    skip = el("#scan-skip"),
    restart = el("#scan-reset"),
    save = el("#scan-report");
  const setText = (selector, text) => {
    const node = el(selector);
    if (node.textContent !== text) node.textContent = text;
  };
  let current = null,
    run = null,
    stopReason = "",
    previousMap = "",
    paused = false;
  function refresh() {
    const n = run?.done.length || 0,
      count = run?.done.filter(Boolean).length || 0;
    const active = run && n < 64,
      complete = Boolean(run?.finished),
      target = active ? name(path[n]) : "";
    const ready = fresh(current);
    // A reading already present when the browser reconnects cannot credit a
    // square. If the pawn is already on target, leave it for the next poll.
    const value = current?.sweep?.raw;
    const at = value?.indexOf("P");
    const holding =
      active &&
      /^\.*P\.*$/.test(value) &&
      ((run.rotated ? 63 - at : at) === path[n] || (n === 0 && 63 - at === path[0]));
    start.hidden = Boolean(run);
    start.disabled = !ready || current?.sweep.raw !== EMPTY;
    skip.hidden = !active || n === 0;
    skip.disabled = !current || paused;
    restart.hidden = !run;
    save.hidden = !complete;
    el("progress").value = count;
    setText(
      ".target-square",
      complete
        ? "Check finished"
        : !current
          ? "Recorder unavailable"
          : current.blocked || current.phase === "ready"
            ? "Return to board"
            : current.link !== "connected"
              ? "Connect the board"
              : holding
                ? "Hold on " + target
                : paused || (run && !ready)
                  ? "Hold still"
                  : active
                    ? "Place on " + target
                    : run
                      ? "Remove the pawn"
                      : stopReason
                        ? "Check interrupted"
                        : "White side facing you",
    );
    setText(".scan-count", count + " / 64 observed");
    const omitted = run?.done.flatMap((ok, i) => (ok ? [] : [name(path[i])])) || [];
    el("#scan-missing").hidden = !omitted.length;
    setText("#scan-missing", "Skipped · " + omitted.join(", "));
    const signature = run ? run.done.join("|") : "idle";
    if (previousMap !== signature) {
      previousMap = signature;
      const targetCells = active ? EMPTY.slice(0, path[n]) + "P" + EMPTY.slice(path[n] + 1) : EMPTY;
      el(".scan-map").innerHTML = board(targetCells, false, "", active ? [target] : []);
      const squares = el(".scan-map").querySelectorAll(".sq");
      run?.done.forEach((ok, i) => {
        const cell = squares[path[i]];
        cell.classList.add(ok ? "observed" : "skipped");
        cell.setAttribute("aria-label", name(path[i]) + (ok ? " observed" : " skipped"));
      });
      if (active) squares[path[n]].setAttribute("aria-label", target + " target");
    }
    let heading, detail;
    if (complete) {
      heading = count === 64 ? "All 64 squares reported" : count + " squares observed";
      detail =
        count === 64
          ? "The board reported the white pawn at every target. Test the complete set before recording a game."
          : "Check the skipped squares again before relying on this board.";
    } else if (!current) {
      heading = "Recorder unavailable";
      detail = "Reconnect to the dashboard. No square is credited while offline.";
    } else if (current.blocked || current.phase === "ready") {
      heading = "Leave the pieces in place";
      detail =
        "Return to Board. Start this check with an empty board before setup or after a game has finished.";
    } else if (current.link !== "connected") {
      heading = "Connect the USB board";
      detail = "Start with an empty board before setting up a game.";
    } else if (!run) {
      heading = stopReason || (!start.disabled ? "Empty board confirmed" : "Start with an empty board");
      detail = !start.disabled
        ? "Sit with a dark square on your left. Select Start check, then place the white pawn on a1."
        : "Keep the board empty until the next full reading. Do not clear a game in progress.";
    } else if (!active) {
      heading = "Remove the white pawn";
      detail = "Wait for one final full reading of the empty board.";
    } else if (holding) {
      heading = "Keep the pawn on " + target;
      detail = "Hold still for a new full reading. If the guide does not advance, check the USB connection.";
    } else {
      heading = "Place the white pawn on " + target;
      if (paused || !ready) detail = "Hold the pawn still until the next full reading.";
      else if (value === EMPTY) detail = "The board currently reports no pieces.";
      else if (!/^\.*P\.*$/.test(value)) detail = "Use only one white pawn. Remove any other pieces.";
      else if (n === 0)
        detail = "Use the dark corner nearest your left hand. The guide will check the board orientation.";
      else {
        const detected = name(run.rotated ? 63 - value.indexOf("P") : value.indexOf("P"));
        detail =
          "Last reported · " + detected + ". Move the pawn to " + target + " and wait for confirmation.";
      }
    }
    setText("#scan-prompt", heading);
    setText("#scan-detail", detail);
  }
  function update(s) {
    current = s;
    if (run && !run.finished) {
      if (!s) paused = true;
      else if (
        s.session !== run.session ||
        s.last_game_id !== run.lastGame ||
        s.sweep?.connection !== run.connection ||
        s.blocked ||
        s.phase !== "setup"
      ) {
        stopReason = "Reading interrupted. Start again.";
        run = null;
      } else if (paused) {
        run.last = s.sweep.number;
        paused = false;
      } else if (fresh(s) && s.sweep.number > run.last) {
        const { raw, number } = s.sweep;
        run.last = number;
        if (run.done.length === 64) {
          if (raw === EMPTY) run.finished = new Date().toISOString();
        } else if (/^\.*P\.*$/.test(raw)) {
          const at = raw.indexOf("P");
          if (!run.done.length) run.rotated = at === 63 - path[0];
          if ((run.rotated ? 63 - at : at) === path[run.done.length]) run.done.push(true);
        }
      }
    }
    refresh();
  }
  start.onclick = () => {
    if (run || !fresh(current) || current.sweep.raw !== EMPTY) return;
    stopReason = "";
    paused = false;
    run = {
      session: current.session,
      lastGame: current.last_game_id,
      connection: current.sweep.connection,
      last: current.sweep.number,
      done: [],
      rotated: false,
      started: new Date().toISOString(),
      firmware: current.firmware,
    };
    refresh();
    el(".stage").scrollIntoView({ block: "nearest" });
  };
  skip.onclick = () => {
    if (!run || !run.done.length || run.done.length === 64 || paused || !current) return;
    run.done.push(false);
    run.last = current.sweep.number;
    refresh();
  };
  restart.onclick = () => {
    run = null;
    stopReason = "";
    refresh();
  };
  save.onclick = () => {
    if (!run?.finished) return;
    const result = [
      "PlyKeep · White pawn square check",
      run.started + " to " + run.finished,
      "Firmware " + (run.firmware || "unknown"),
      "Orientation " + (run.rotated ? "rotated" : "normal"),
      run.done.filter(Boolean).length + " / 64 observed",
      "This checks one piece under the conditions at the table.",
      ...run.done.map((ok, i) => name(path[i]) + "  " + (ok ? "observed" : "skipped")),
    ];
    saveDownload(
      new Blob([result.join("\r\n") + "\r\n"], { type: "text/plain;charset=UTF-8" }),
      "dgt-square-check-" + run.finished.slice(0, 10) + ".txt",
    );
  };
  return update;
}
