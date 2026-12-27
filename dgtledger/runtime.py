"""One USB owner and one optional post-game worker, independent of any browser."""

import logging
import shutil
import threading
import uuid
from pathlib import Path

from .analysis import analyse, evaluate_position
from .live import LiveBoard
from .recorder import START, Recorder
from .store import Store
from .transport import ports, run_serial
from .variation import MAX_VARIATION_PLIES

LOG = logging.getLogger("dgtledger")
ROOT = Path(__file__).resolve().parent.parent
QUICK_SECONDS = 0.15
MAX_REVIEW_GAMES = 12
MAX_REVIEW_PLIES = 4096


def engine_path(configured=None):
    if configured:
        p = Path(configured).expanduser().resolve()
        if not p.is_file():
            raise ValueError("Specified engine executable not found")
        return str(p)
    exe = ROOT / ".local/engine/stockfish/stockfish-windows-x86-64-universal.exe"
    if exe.is_file():
        return str(exe)
    return shutil.which("stockfish")


class Runtime:
    def __init__(self, store: Store, *, device=None, engine=None):
        self.store = store
        self.fixed_device = device
        self.device = None
        self.engine = engine
        self.rec = Recorder(store)
        self.stopping = threading.Event()
        self.serial_stop = threading.Event()
        self.tick_thread = self.reader = self.worker = None
        self.connect_lock = threading.Lock()
        self.cancel = threading.Event()
        self.phone_live = LiveBoard(self)
        self._evaluation_idle = threading.Event()
        self._evaluation_idle.set()
        self.job = None
        self.failure = None

    def start(self):
        self.tick_thread = threading.Thread(target=self._ticker, name="settle", daemon=True)
        self.tick_thread.start()
        if self.fixed_device:
            self.connect(self.fixed_device)

    def _fail(self, exc):
        # An uncommitted game projection must not continue to be displayed after
        # a failed transaction. Reopen from committed data on the next launch.
        LOG.error("Recording halted (%s). Check storage and restart.", type(exc).__name__)
        self.failure = (
            f"Recording stopped ({type(exc).__name__}). Check storage and restart PlyKeep."
        )
        self.serial_stop.set()
        self.cancel.set()

    def _ticker(self):
        while not self.stopping.wait(0.05):
            if self.failure:
                return
            if self.rec.source_error:
                self._fail(RuntimeError(self.rec.source_error))
                return
            try:
                self.rec.tick()
            except Exception as exc:  # noqa: BLE001 - thread boundary, surface failures to the UI
                self._fail(exc)
                return

    def _reader(self, port, selection):
        try:
            run_serial(
                port,
                self.rec.feed,
                self.rec.status,
                self.serial_stop,
                selection=selection,
                dump_request=self.rec.dump_request,
                on_write=self.rec.sent,
            )
        except Exception as exc:  # noqa: BLE001 - thread boundary, surface failures to the UI
            self._fail(exc)

    def connect(self, device, *, selection=None):
        with self.connect_lock:
            if self.failure or self.stopping.is_set():
                raise ValueError("Restart the recorder before reconnecting")
            if self.fixed_device and self.fixed_device != device:
                raise ValueError("This recorder has a fixed USB port.")
            if self.reader and self.reader.is_alive():
                raise ValueError("Disconnect the current board first.")
            if not self.fixed_device and not any(
                p["device"] == device and p["selection"] == selection
                for p in ports(for_selection=True)
            ):
                raise ValueError(
                    "USB device changed or missing. Refresh and select the board again."
                )
            self.cancel.set()
            self.serial_stop.clear()
            self.device = device
            self.phone_live.clear()
            self.reader = threading.Thread(
                target=self._reader, args=(device, selection), name="dgt-usb", daemon=True
            )
            try:
                self.reader.start()
            except RuntimeError as exc:
                # An unstarted Thread cannot be joined during disconnect or
                # shutdown. Leave the existing journal ready for another try.
                self.reader = None
                self.device = None
                self.serial_stop.set()
                raise ValueError("Could not start the USB reader. Try again.") from exc

    def disconnect(self):
        with self.connect_lock:
            self.cancel.set()
            self.serial_stop.set()
            if self.reader:
                self.reader.join(timeout=4)
                if self.reader.is_alive():
                    raise ValueError("The USB reader has not stopped yet.")
            self.device = None

    def close(self):
        # Serialize shutdown with review admission before waiting for workers.
        with self.store.lock:
            self.stopping.set()
            self.cancel.set()
        self.disconnect()
        for thread in (self.tick_thread, self.worker):
            if thread:
                thread.join(timeout=15)
                if thread.is_alive():
                    raise RuntimeError(f"Timed out stopping {thread.name}")
        if not self._evaluation_idle.wait(timeout=25):
            raise RuntimeError("Timed out stopping position review")

    @property
    def blocked(self):
        with self.store.lock:
            return self.local_blocked or self.phone_live.blocked

    @property
    def local_blocked(self):
        """Archive import cares only about the local recorder, engine use about both."""
        with self.store.lock:
            return bool(
                self.failure
                or self.rec.source_error
                or self.rec.game
                or self.rec.draft
                or (self.rec.armed and self.rec.physical != START)
                or self.store.setting("opening")
                or self.store.active()
            )

    def status(self):
        with self.store.lock:
            state = self.rec.state()
            state.update(
                library_revision=self.store.setting("library_revision", 0),
                session=self.store.run,
                engine=bool(self.engine),
                evaluating=not self._evaluation_idle.is_set(),
                job=self.job.copy() if self.job else None,
                fixed=bool(self.fixed_device),
                device=bool(self.device),
                counts=self.store.counts(),
                blocked=self.blocked,
                phone_live=self.phone_live.snapshot(),
            )
            # The recorder can detect a failed write before its worker catches it.
            # Do not pair a storage warning with the previous USB-open message.
            if failure := self.rec.source_error or self.failure:
                state.update(
                    error=failure,
                    message=failure,
                    phase="failed",
                    cells=None,
                    link="stopped",
                    game_id=None,
                )
            return state

    def _require_review_slot(self):
        # The caller holds the journal lock through acquisition of the single
        # engine slot. Never clear the cancellation of an existing review.
        if not self._evaluation_idle.is_set() or (self.worker and self.worker.is_alive()):
            raise ValueError("A review is already running.")
        self.cancel.clear()
        if self.stopping.is_set() or self.connect_lock.locked():
            raise ValueError("Wait for the recorder to be ready.")
        if not self.engine:
            raise ValueError("No engine is installed on this recorder. Review on the desktop.")
        if self.blocked:
            raise ValueError("Finish the live game before starting analysis.")

    def _confirmed_game(self, game_id):
        if type(game_id) is not int or not 0 < game_id < 2**63:
            raise LookupError("Game not found")
        game = self.store.get(game_id)
        if game["live"] or not game["moves"] or game.get("draft") is not None:
            raise ValueError("Choose a saved game with confirmed moves.")
        return game

    def evaluate(self, game_id, ply, moves, revision=None):
        """Return a temporary branch evaluation without changing the saved review."""
        with self.store.lock:
            self._require_review_slot()
            game = self._confirmed_game(game_id)
            if revision is not None and (type(revision) is not int or revision != game["revision"]):
                raise ValueError("Game changed. Reload the score.")
            if type(ply) is not int or not 0 <= ply <= len(game["moves"]):
                raise ValueError("Choose a position in this game.")
            if not isinstance(moves, list) or len(moves) > MAX_VARIATION_PLIES:
                raise ValueError(f"Use a list of up to {MAX_VARIATION_PLIES} half-moves.")
            version = self.rec.version
            self._evaluation_idle.clear()

        def check():
            with self.store.lock:
                if (
                    self.cancel.is_set()
                    or self.stopping.is_set()
                    or self.rec.version != version
                    or self.blocked
                ):
                    raise ValueError("Position review cancelled.")
                current = self.store.get(game_id)
                if current["uid"] != game["uid"] or current["revision"] != game["revision"]:
                    raise ValueError("Game changed. Reload the score.")

        try:
            # Validation, startup and search run on this request thread. The
            # recorder can continue committing USB reports throughout.
            result = evaluate_position(
                self.engine, game["start_fen"], game["moves"][:ply] + moves, check
            )
            check()
            return result
        finally:
            self._evaluation_idle.set()

    def review(self, game_id, seconds):
        with self.store.lock:
            self._require_review_slot()
            return self._start_review([self._confirmed_game(game_id)], seconds)

    def review_games(self, selected):
        """Admit the whole selection before opening a single, sequential engine job."""
        with self.store.lock:
            self._require_review_slot()
            if not 1 <= len(selected) <= MAX_REVIEW_GAMES:
                raise ValueError(f"Select between 1 and {MAX_REVIEW_GAMES} games.")
            games = []
            seen = set()
            plies = 0
            for ref in selected:
                game = self._confirmed_game(ref["id"])
                if game["id"] in seen:
                    raise ValueError("Select each game only once.")
                seen.add(game["id"])
                if game["uid"] != ref["uid"] or game["revision"] != ref["revision"]:
                    raise ValueError("Game changed. Close this window and select games again.")
                if game["source"] == "sample" or game["flags"] or game["analysed"]:
                    raise ValueError("Choose unanalysed games without warnings or examples.")
                plies += len(game["moves"])
                if plies > MAX_REVIEW_PLIES:
                    raise ValueError(f"Select at most {MAX_REVIEW_PLIES} half-moves in total.")
                # Leave large original imports and annotations out of the worker.
                games.append({k: game[k] for k in ("id", "uid", "revision", "start_fen", "moves")})
            return self._start_review(games, QUICK_SECONDS, batch=True)

    def _start_review(self, games, seconds, *, batch=False):
        # The caller owns the journal lock through thread startup. No competing
        # request can clear a cancellation between two games of one job.
        prior = self.job
        self.job = {
            "id": games[0]["id"],
            "state": "running",
            "done": 0,
            "total": len(games[0]["moves"]) + 1,
            "token": str(uuid.uuid4()),
        }
        if batch:
            self.job.update(batch=True, count=len(games), completed=0)
        self.worker = threading.Thread(
            target=self._review,
            args=(games, seconds, self.rec.version, self.rec.last_game_id),
            name="review",
            daemon=True,
        )
        try:
            self.worker.start()
        except RuntimeError as exc:
            self.worker = None
            self.job = prior
            raise ValueError("Could not start the analysis worker. Try again.") from exc
        return self.job.copy()

    def cancel_review(self, token=None):
        with self.store.lock:
            if token and (
                not self.job or self.job["state"] != "running" or self.job["token"] != token
            ):
                raise ValueError("That review is no longer running.")
            self.cancel.set()

    def _review(self, games, seconds, version, last_game_id):
        batch = self.job.get("batch", False)

        def progress(done, total):
            with self.store.lock:
                if self.cancel.is_set() or self.blocked or self.stopping.is_set():
                    raise InterruptedError
                # A game can start and finish between checks. Only a batch also
                # stops when pieces are put back without starting another game.
                if self.rec.last_game_id != last_game_id or (batch and self.rec.version != version):
                    raise InterruptedError
                self.job.update(done=done, total=total)

        try:
            for index, game in enumerate(games):
                with self.store.lock:
                    progress(0, len(game["moves"]) + 1)
                    if batch:
                        self._check_selection(game)
                result = analyse(
                    self.engine,
                    game["start_fen"],
                    game["moves"],
                    seconds=seconds,
                    progress=progress,
                )
                with self.store.lock:
                    with self.store.transaction():
                        progress(len(result["positions"]), len(result["positions"]))
                        self._check_selection(game)
                        self.store.put_analysis(game["id"], result)
                        self.store.event(
                            "analysed", game["id"], engine=result["engine"], seconds=seconds
                        )
                    if batch:
                        self.job["completed"] += 1
                    if index + 1 == len(games):
                        self.job["state"] = "done"
                    else:
                        following = games[index + 1]
                        self.job.update(
                            id=following["id"], done=0, total=len(following["moves"]) + 1
                        )
        except InterruptedError:
            with self.store.lock:
                self.job["state"] = "cancelled"
        except Exception as exc:  # noqa: BLE001 - thread boundary, surface failures to the UI
            LOG.error("Post-game review failed (%s)", type(exc).__name__)
            with self.store.lock:
                self.job.update(
                    state="error",
                    error=f"Review failed ({type(exc).__name__}). Check the engine and free space.",
                )

    def _check_selection(self, game):
        current = self.store.get(game["id"])
        if current["moves"] != game["moves"] or current["start_fen"] != game["start_fen"]:
            raise InterruptedError
        # Single-game analysis may intentionally replace a prior review. A
        # batch may only fill unchanged, still-empty slots selected by the user.
        if self.job.get("batch") and (
            current["uid"] != game["uid"]
            or current["revision"] != game["revision"]
            or current["analysed"]
            or current["live"]
        ):
            raise InterruptedError
