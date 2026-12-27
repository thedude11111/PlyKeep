/** Post-game evidence viewer. A missing sensor position is never filled from the PGN. */
export function showReadings(root, data, requestedPly, { board, esc, icon, tag, player }) {
  const { steps, readings, gaps, rotated, white, black, id } = data;
  const simulated = data.source === "sample";
  const alerts = new Set([
    "attention",
    "correction",
    "adjustment",
    "invalid",
    "gap",
    "draft",
    "draft_saved",
    "pending_at_reset",
  ]);
  const points = [],
    issues = [];
  for (const [n, item] of steps.entries()) {
    if (alerts.has(item.kind)) issues.push(n);
    if (item.kind === "move" || item.kind === "resumed" || alerts.has(item.kind)) points.push(n);
  }
  const lastKnown = steps.findLastIndex((s) => s.cells);
  let index = requestedPly === 0 ? 0 : (issues[0] ?? 0),
    flipped = false;
  if (requestedPly > 0) {
    // Takebacks can repeat a ply. A manually entered opening has just one supporting reading.
    const recorded = steps.findLastIndex((s) => s.kind === "move" && s.ply === requestedPly);
    const target = recorded >= 0 ? recorded : steps.findIndex((s) => s.kind === "resumed");
    if (target >= 0) index = target;
  }
  const time = new Intl.DateTimeFormat(undefined, {
    hourCycle: "h23",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    fractionalSecondDigits: 3,
  });
  const short = (stamp) => time.format(new Date(stamp));
  const label = (s) => s.kind.replaceAll("_", " ");
  const warning = (s) => alerts.has(s.kind);
  const ctrl = (action, text) =>
    `<button type="button" data-control="${action}" title="${text}" aria-label="${text}">${icon(action)}</button>`;
  const landmark = (n) => `<option value="${n}">${n + 1} · ${esc(steps[n].text)}</option>`;

  root.innerHTML = `<section id="sensor-review">
    <div class="line hero wrapline"><a class="link" href="#game/${id}">${icon("back")} Return to game</a>
      <a class="link" href="#activity/${id}">Game activity</a>
    </div>
    <div class="shell">
      <section class="stage review-stage" tabindex="-1" aria-label="Physical position">
        <div id="sensor-layout"></div>
        <div class="controls">
          ${ctrl("first", "First reading")}${ctrl("prev", "Previous step")}
          <output id="step-counter"></output>
          ${ctrl("next", "Next step")}${ctrl("last", "Last step")}${ctrl("flip", "Flip board")}
        </div>
        <input type="range" id="step-seek" aria-label="Step through recorded readings" min="0" step="1" max="${steps.length - 1}">
        <div id="reading" role="status" aria-atomic="true"></div>
      </section>
      <aside class="stack">
        <div class="stack tight">
          <div class="line wrapline"><span class="eyebrow">${simulated ? "Simulated example" : data.source === "bridge" ? "Recorder snapshot" : "USB recording"} · ${rotated ? "Rotated" : "Normal"} board</span>${tag(gaps ? gaps + " gap" + (gaps === 1 ? "" : "s") : "Game #" + id, gaps ? "warn" : "")}</div>
          <h1>Board readings</h1>
          <p class="copy">${simulated ? "This example simulates the sensors. Step through the capture to see each piece lifted and placed." : readings.toLocaleString() + " sensor positions in recording order. Times use your browser’s time zone. A move can be saved after the next piece moves."}</p>
        </div>
        <section class="panel stack">
          ${
            points.length
              ? `<div class="line wrapline"><label for="step-jump">Jump to a move or event</label>
            ${issues.length ? '<button class="btn secondary" type="button" data-control="issue">Next issue</button>' : ""}</div>
            <select id="step-jump"><option value="">Choose a step…</option>${points.map(landmark).join("")}</select>`
              : ""
          }
          <div class="reading-list" role="group" aria-label="Surrounding readings"></div>
          <button class="btn secondary" type="button" data-control="position" aria-controls="sensor-layout">Show position</button>
          <small>Repeated identical positions are hidden. Use ← / → to step, Home or End to jump.</small>
        </section>
        <p class="copy">${simulated ? "These simulated readings are separate from your USB log. A real game shows times and any recorded gaps." : "This view preserves what the sensors reported. Missing readings, lifted pieces and corrections can disagree with the score. Return to the game to check a copy."}</p>
      </aside>
    </div>
  </section>`;

  const view = root.querySelector("#sensor-review");
  const layout = view.querySelector("#sensor-layout"),
    detail = view.querySelector("#reading");
  const list = view.querySelector(".reading-list"),
    counter = view.querySelector("#step-counter");
  const range = view.querySelector("#step-seek"),
    selector = view.querySelector("#step-jump");
  const control = (name) => view.querySelector(`[data-control="${name}"]`);
  const alertNext = control("issue");

  function present(target) {
    index = Math.max(0, Math.min(steps.length - 1, target));
    const s = steps[index];
    const when = s.at ? new Date(s.at) : null;
    const gapHint =
      index < lastKnown
        ? "Step forward to the next full board reading."
        : "No later position was recorded. Step back to the last known position.";
    const hint =
      s.kind === "resumed"
        ? "These moves have no individual sensor readings."
        : s.kind === "pending_at_reset"
          ? "Step back to check the move."
          : "";
    const position = s.cells
      ? board(s.cells, flipped, "", s.squares)
      : `<div class="unknown-reading">
      <div class="stack tight">${icon("plug", true)}<h2>No reliable position</h2><p>${gapHint}</p></div>
    </div>`;
    layout.innerHTML =
      player(flipped ? white : black, flipped) + position + player(flipped ? black : white, !flipped);
    detail.innerHTML = `<div class="line wrapline">${tag(label(s), warning(s) ? "warn" : "")}
      ${when ? `<time datetime="${esc(s.at)}">${esc(when.toLocaleDateString())} · ${esc(short(s.at))}</time>` : tag("Simulated")}</div>
      <div><strong>${esc(s.text)}</strong>${hint ? ` <span class="copy">${hint}</span>` : ""}</div>`;
    range.value = String(index);
    range.setAttribute("aria-valuetext", `Step ${index + 1} of ${steps.length} · ${s.text}`);
    counter.textContent = `${index + 1} / ${steps.length}`;
    if (selector) selector.value = points.includes(index) ? String(index) : "";
    if (alertNext) alertNext.textContent = issues.some((n) => n > index) ? "Next issue" : "First issue";

    const focusList = list.contains(document.activeElement);
    const from = Math.max(0, Math.min(index - 6, steps.length - 13));
    list.innerHTML = steps
      .slice(from, from + 13)
      .map((item, i) => {
        const n = from + i;
        return `<button type="button" data-step="${n}" class="${warning(item) ? "concern" : ""}"
        tabindex="${index === n ? 0 : -1}" aria-current="${index === n ? "step" : "false"}">
        <span class="ordinal">${n + 1}</span><span>${esc(item.text)}</span>
        ${item.at ? `<time datetime="${esc(item.at)}">${esc(short(item.at))}</time>` : ""}</button>`;
      })
      .join("");
    const active = list.querySelector('[aria-current="step"]');
    list.scrollTop = active.offsetTop - (list.clientHeight - active.offsetHeight) / 2;
    if (focusList) active.focus({ preventScroll: true });

    const focus = document.activeElement;
    for (const key of ["prev", "first"]) control(key).disabled = index === 0;
    for (const key of ["next", "last"]) control(key).disabled = index === steps.length - 1;
    if (view.contains(focus) && focus.disabled) {
      const fallback = control(index === 0 ? "next" : "prev");
      (fallback.disabled ? range : fallback).focus({ preventScroll: true });
    }
  }

  view.addEventListener("click", (event) => {
    const el = event.target.closest("button");
    if (!el) return;
    if (el.dataset.step !== undefined) {
      present(Number(el.dataset.step));
      return;
    }
    const action = el.dataset.control;
    if (action === "position") {
      const stage = view.querySelector(".review-stage");
      stage.focus({ preventScroll: true });
      stage.scrollIntoView({ block: "start" });
      return;
    }
    if (action === "flip") {
      flipped = !flipped;
      present(index);
      return;
    }
    if (action === "issue") {
      present(issues.find((n) => n > index) ?? issues[0]);
      return;
    }
    const next = { first: 0, prev: index - 1, next: index + 1, last: steps.length - 1 }[action];
    if (next !== undefined) present(next);
  });
  range.addEventListener("input", () => present(range.valueAsNumber));
  selector?.addEventListener("change", () => {
    if (selector.value !== "") present(Number(selector.value));
  });
  function onKey(event) {
    if (
      event.target.closest("input,select,button.status,dialog") ||
      event.ctrlKey ||
      event.altKey ||
      event.metaKey
    )
      return;
    const next = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: steps.length - 1 }[event.key];
    if (next !== undefined) {
      event.preventDefault();
      present(next);
    }
  }
  present(index);
  return onKey;
}
