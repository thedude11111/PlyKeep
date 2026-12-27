"""Local dashboard. Bind to 127.0.0.1 only, including on the portable recorder."""

import errno
import hashlib
import re
import shutil
import sqlite3
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

import chess
import chess.svg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from .activity import recent_events
from .backup import snapshot
from .batch import export_games
from .drafts import MAX_SUFFIX, choices_for
from .library import corrected_copy, edit_game, example, example_readings, import_pgn
from .notation import MAX_PGN_BYTES, export_pgn
from .notes import MAX_NOTE_CHARS, save_note
from .openings import opening
from .partial import import_valid, preview_pgn
from .phone import Receiver
from .reconcile import cells_for
from .recorder import board_for, describe_game
from .runtime import MAX_REVIEW_GAMES, QUICK_SECONDS, ROOT, Runtime
from .search import rows_for
from .setup_board import setup_hint
from .store import DEFAULTS, utc
from .trace_source import trace_source
from .transport import ports
from .variation import MAX_VARIATION_PLIES, try_line

STATIC = ROOT / "dgtledger" / "web"
Name = Annotated[str, Field(min_length=1, max_length=255)]
Result = Literal["1-0", "0-1", "1/2-1/2", "*"]


class SnapshotResponse(FileResponse):
    def __init__(self, *args, release, **kwargs):
        super().__init__(*args, **kwargs)
        self.headers["Accept-Ranges"] = "none"
        self.release = release

    async def __call__(self, scope, receive, send):
        try:
            # Every retry generates a fresh file. Never let a client append a
            # newer ledger's bytes to an interrupted, older download.
            headers = [
                (name, value)
                for name, value in scope["headers"]
                if name.lower() not in (b"range", b"if-range")
            ]
            await super().__call__({**scope, "headers": headers}, receive, send)
        finally:
            self.release()


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Players(Body):
    white: Name
    black: Name
    event: Name = "Over the board"
    site: Name = "Local"
    round: Name = "?"


class Details(Players):
    revision: int = Field(ge=0)
    notes: str | None = Field(default=None, max_length=8192)
    result: Result
    date: str = Field(max_length=10)


class SerialChoice(Body):
    device: Name
    selection: Name


class PhoneAction(Body):
    action: Literal["start", "invite", "cancel", "pause", "revoke"]
    host: str = Field(default="", max_length=15)


class Revision(Body):
    revision: int = Field(ge=0)


class Note(Revision):
    ply: int = Field(ge=0, strict=True)
    text: str = Field(max_length=MAX_NOTE_CHARS)
    starred: bool = Field(strict=True)


class Finish(Revision):
    result: Result
    draft_key: str | None = Field(default=None, max_length=64)


class Repair(Revision):
    id: int | None = None
    cells: str = Field(min_length=64, max_length=64)
    rollback: int = Field(default=0, ge=0)
    moves: list[Annotated[str, Field(min_length=2, max_length=12)]] = Field(max_length=MAX_SUFFIX)


class Resume(Body):
    cells: str = Field(min_length=64, max_length=64)
    moves: list[Annotated[str, Field(min_length=2, max_length=12)]] = Field(
        min_length=1, max_length=MAX_SUFFIX
    )


class Copy(Revision):
    result: Result
    moves: list[Annotated[str, Field(min_length=2, max_length=12)]] = Field(max_length=2048)


class Analysis(Body):
    preset: Literal["quick", "deep"] = "quick"


class SelectedGame(Body):
    id: int = Field(gt=0, lt=2**63, strict=True)
    uid: str = Field(min_length=1, max_length=128)
    revision: int = Field(ge=0, lt=2**63, strict=True)


class ReviewGames(Body):
    games: list[SelectedGame] = Field(min_length=1, max_length=MAX_REVIEW_GAMES)


class CancelReview(Body):
    token: str = Field(default="", min_length=1, max_length=64)


class Variation(Revision):
    ply: int = Field(ge=0, strict=True)
    moves: list[Annotated[str, Field(min_length=4, max_length=5)]] = Field(
        max_length=MAX_VARIATION_PLIES
    )


async def _uploaded_pgn(request: Request) -> str:
    try:
        return (await request.body()).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Save the PGN as UTF-8 and try again.") from exc


def _pgn(text, filename):
    return Response(
        text,
        media_type="application/x-chess-pgn; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}.pgn"'},
    )


def create_app(runtime: Runtime):
    store = runtime.store
    rec = runtime.rec
    download_lock = threading.Lock()
    pull_lock = threading.Lock()
    receiver = Receiver(runtime, pull_lock)

    def ledger_size():
        # page_count includes committed WAL pages that a portable backup needs.
        with store.lock:
            pages = store.db.execute("PRAGMA page_count").fetchone()[0]
            return pages * store.db.execute("PRAGMA page_size").fetchone()[0]

    @asynccontextmanager
    async def lifespan(_app):
        runtime.start()
        try:
            await run_in_threadpool(receiver.restore)
            yield
        finally:
            await run_in_threadpool(receiver.stop)
            await run_in_threadpool(runtime.close)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def private(request, call_next):
        host = request.headers.get("host", "").lower()
        origin = request.headers.get("origin")
        if (
            not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d{1,5})?", host)
            or (origin and origin.lower() != f"http://{host}")
            or request.headers.get("sec-fetch-site") == "cross-site"
        ):
            return Response("Local dashboard only", status_code=403)
        if (request.method != "GET" or request.url.path == "/api/snapshot") and request.headers.get(
            "x-ledger"
        ) != "1":
            return Response("Use the PlyKeep dashboard", status_code=403)
        # The same local port can point to a different Pi after an SSH reconnect.
        # Row IDs and revisions alone cannot identify the original recorder.
        expected = request.headers.get("x-dgt-session")
        if expected is not None and expected != store.run:
            return JSONResponse(
                {
                    "detail": "The recorder changed or restarted. Copy any unsaved text, "
                    "close this form and reopen the game on the right recorder."
                },
                status_code=409,
                headers={"Cache-Control": "no-store"},
            )
        if request.method == "POST":
            length = request.headers.get("content-length", "")
            if (
                not length.isascii()
                or not length.isdecimal()
                or len(length) > 9
                or int(length) > MAX_PGN_BYTES
            ):
                return JSONResponse({"detail": "Use files up to 2 MiB."}, status_code=413)
            if runtime.failure or rec.source_error:
                return JSONResponse(
                    {"detail": "Recording halted. Check storage and restart."}, status_code=503
                )
        response = await call_next(request)
        response.headers["Cache-Control"] = (
            "no-store" if request.url.path.startswith("/api/") else "no-cache"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
            "object-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            + (
                "script-src 'unsafe-inline'"
                if request.url.path in ("/guide", "/bench")
                else "script-src 'self'"
            )
        )
        return response

    @app.exception_handler(ValueError)
    async def invalid(_request, exc):
        return JSONResponse({"detail": str(exc)[:450]}, status_code=400)

    @app.exception_handler(LookupError)
    async def missing(_request, _exc):
        return JSONResponse({"detail": "Game not found."}, status_code=404)

    @app.exception_handler(sqlite3.Error)
    async def storage(_request, _exc):
        return JSONResponse(
            {"detail": "Storage error. Check free disk space and restart."}, status_code=503
        )

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/licence")
    def licence():
        return FileResponse(ROOT / "LICENSE", media_type="text/plain")

    @app.get("/notices")
    def notices():
        return FileResponse(ROOT / "NOTICE", media_type="text/plain")

    @app.get("/guide")
    def guide():
        return FileResponse(ROOT / "docs" / "sidecar.html")

    @app.get("/bench")
    def bench():
        return FileResponse(ROOT / "docs" / "bench.html")

    @app.get("/table-card")
    def table_card():
        return FileResponse(ROOT / "docs" / "table-card.html")

    # Relative links work both from an extracted kit and through the app.
    @app.get("/sidecar.html")
    @app.get("/bench.html")
    def linked_guide(request: Request):
        return RedirectResponse("/guide" if request.url.path == "/sidecar.html" else "/bench")

    @app.get("/static/{filename}")
    def assets(filename: str):
        if filename not in ("app.js", "readings.js", "squares.js", "app.css", "icon.svg"):
            raise HTTPException(404)
        media = {"js": "text/javascript", "css": "text/css", "svg": "image/svg+xml"}
        return FileResponse(STATIC / filename, media_type=media[filename.split(".")[-1]])

    @app.get("/piece/{name}.svg")
    def piece(name: str):
        if not re.fullmatch(r"[wb][KQRBNP]", name):
            raise HTTPException(404)
        symbol = name[1] if name[0] == "w" else name[1].lower()
        return Response(
            chess.svg.piece(chess.Piece.from_symbol(symbol), size=96), media_type="image/svg+xml"
        )

    @app.get("/api/state")
    def state():
        current = runtime.status()
        if current["phase"] == "setup":
            current["setup"] = setup_hint(current["cells"], current["rotated"])
        return {
            **current,
            "phone_receiving": receiver.listening,
            "players": store.setting("players", DEFAULTS),
            "free_mb": shutil.disk_usage(store.path.parent).free // (1024 * 1024),
            "ledger_bytes": ledger_size(),
            "recorder_time": utc(),
        }

    @app.get("/api/health")
    def health():
        return Response("dgt-ledger", media_type="text/plain", headers={"X-DGT-Session": store.run})

    @app.get("/api/ports")
    def list_ports():
        return [] if runtime.fixed_device else ports(for_selection=True)

    @app.post("/api/connect")
    def connect(body: SerialChoice):
        if runtime.fixed_device:
            raise ValueError("This recorder uses a fixed port.")
        runtime.connect(body.device, selection=body.selection)
        return {"started": True}

    @app.post("/api/disconnect")
    def disconnect():
        if runtime.fixed_device:
            raise ValueError("Stop the capture service to release its USB port.")
        runtime.disconnect()
        return {"stopped": True}

    @app.post("/api/players")
    def players(body: Players):
        with store.transaction():
            store.set_setting("players", body.model_dump())
            store.event("defaults")
        return body

    @app.get("/api/games")
    def games(
        before: int | None = Query(default=None, gt=0, lt=2**63),
        limit: int = Query(default=100, ge=1, le=500),
        query: str = Query(default="", max_length=120),
        by: str = Query(default="", max_length=16),
    ):
        return rows_for(store, before=before, limit=limit, query=query, by=by)

    @app.get("/api/games/{game_id}")
    def game(game_id: int):
        g = store.get(game_id)
        result = describe_game(g)
        result["has_original"] = bool(result.pop("original", None))
        result["has_readings"] = not g["live"] and g["source"] in ("board", "sample")
        if not g["live"] and g["source"] == "bridge":
            # The import event is only a hint for displaying the link.
            # The readings endpoint verifies the original file independently.
            with store.lock:
                receipt = store.db.execute(
                    "SELECT json_extract(detail,'$.original_source') FROM events"
                    " WHERE game_id=? AND kind='imported' LIMIT 1",
                    (game_id,),
                ).fetchone()
                result["has_readings"] = bool(receipt and receipt[0] in ("board", None))
        if not g["live"]:
            result["opening"] = opening(g["start_fen"], g["moves"])
            if g.get("draft"):
                result["choices"] = choices_for(board_for(g), g["draft"])
        with store.lock:
            if not g["live"] and not g.get("draft") and not runtime.blocked:
                result["analysis"] = store.analysis(game_id)
        return result

    @app.post("/api/games/{game_id}/edit")
    def edit(game_id: int, body: Details):
        version = edit_game(
            runtime,
            game_id,
            body.revision,
            body.model_dump(exclude={"revision"}, exclude_none=True),
        )
        return {"revision": version}

    @app.get("/api/games/{game_id}/readings")
    def readings(game_id: int):
        from .sensor_trace import sensor_trace

        record = store.get(game_id)
        if record["source"] == "sample":
            report = example_readings(store, record)
        else:
            path, source_id = trace_source(store, game_id)
            report = sensor_trace(path, source_id)
        return {
            "id": game_id,
            "white": record["white"],
            "black": record["black"],
            "source": record["source"],
            "date": record["date"],
            **report,
        }

    @app.post("/api/games/{game_id}/copy")
    def copy(game_id: int, body: Copy):
        return {"id": corrected_copy(store, game_id, body.revision, body.moves, body.result)}

    @app.post("/api/games/{game_id}/note")
    def note(game_id: int, body: Note):
        return {
            "revision": save_note(store, game_id, body.revision, body.ply, body.text, body.starred)
        }

    @app.get("/api/games/{game_id}/line/{ply}")
    def variation(game_id: int, ply: int):
        g = store.get(game_id)
        if g["live"] or g.get("draft") or runtime.blocked or not 0 <= ply <= len(g["moves"]):
            raise ValueError("Finish recording and choose a reviewed game.")
        analysis = store.analysis(game_id)
        if not analysis or not (line := analysis["positions"][ply]["line"]):
            raise ValueError("No suggested continuation at this position.")
        branch = board_for({**g, "moves": g["moves"][:ply]})
        steps = [{"cells": cells_for(branch), "fen": branch.fen(), "san": "", "uci": ""}]
        for san in line:
            if branch.is_game_over():
                break
            move = branch.push_san(san)
            steps.append(
                {"cells": cells_for(branch), "fen": branch.fen(), "san": san, "uci": move.uci()}
            )
        if runtime.blocked:
            raise ValueError("Recording started. Review is paused.")
        return {"positions": steps}

    @app.post("/api/games/{game_id}/try")
    def try_moves(game_id: int, body: Variation):
        if runtime.blocked:
            raise ValueError("Finish the live game before trying variations.")
        g = store.get(game_id)
        if body.revision != g["revision"]:
            raise ValueError("Game changed. Reopen the score to try a line.")
        branch = try_line(g, body.ply, body.moves)
        branch["opening"] = opening(g["start_fen"], g["moves"][: body.ply] + body.moves)
        if runtime.blocked:
            raise ValueError("Recording started. Review is paused.")
        return {**branch, "limit": MAX_VARIATION_PLIES}

    @app.post("/api/games/{game_id}/evaluate")
    def position_evaluation(game_id: int, body: Variation):
        return runtime.evaluate(game_id, body.ply, body.moves, body.revision)

    @app.post("/api/games/{game_id}/finish")
    def finish(game_id: int, body: Finish):
        return {
            "id": rec.finish(game_id or None, body.result, body.revision, draft_key=body.draft_key)
        }

    @app.get("/api/options")
    def options():
        from .options import recovery_options

        with store.lock:
            board = rec.board.copy()
            cells = rec.physical
            draft = rec.draft
            if not cells or not rec.issue or not rec.armed:
                raise ValueError("Waiting for a stable, unresolved position.")
            basis = {
                "id": rec.game_id,
                "revision": rec.game["revision"] if rec.game else 0,
                "cells": cells,
            }
        choices = recovery_options(board, cells)
        if draft and draft["cells"] == cells:
            for item in choices_for(board, draft):
                if not any(
                    o["rollback"] == item["rollback"] and o["moves"] == item["moves"]
                    for o in choices
                ):
                    choices.append(item)
        for option in choices:
            odd = (len(option["moves"]) - option["rollback"]) % 2
            option["next"] = "White" if board.turn != bool(odd) else "Black"
        return {**basis, "options": choices}

    @app.post("/api/repair")
    def repair(body: Repair):
        rec.repair(body.id, body.revision, body.cells, body.rollback, body.moves)
        return {"id": rec.game_id or rec.last_game_id}

    @app.post("/api/resume")
    def resume(body: Resume):
        return {"id": rec.resume(body.cells, body.moves)}

    @app.post("/api/example")
    def sample():
        return {"id": example(store)}

    @app.post("/api/import")
    async def upload(request: Request):
        return await run_in_threadpool(import_pgn, store, await _uploaded_pgn(request))

    @app.post("/api/import/preview")
    async def preview(request: Request):
        return await run_in_threadpool(preview_pgn, await _uploaded_pgn(request))

    @app.post("/api/import/valid")
    async def save_reviewed(request: Request, digest: str = Query(pattern="^[0-9a-f]{64}$")):
        return await run_in_threadpool(import_valid, store, await _uploaded_pgn(request), digest)

    @app.post("/api/games/{game_id}/analyse")
    def review(game_id: int, body: Analysis):
        return runtime.review(game_id, QUICK_SECONDS if body.preset == "quick" else 0.6)

    @app.post("/api/review-games")
    def review_games(body: ReviewGames):
        return runtime.review_games([game.model_dump() for game in body.games])

    @app.post("/api/cancel")
    def cancel(body: CancelReview | None = None):
        runtime.cancel_review(body.token if body else None)
        return {"requested": True}

    @app.get("/api/games/{game_id}/pgn")
    def pgn(game_id: int, mode: Literal["plain", "annotated", "original"] = "plain"):
        g = store.get(game_id)
        if g.get("draft"):
            raise ValueError("Confirm a recovered line as a new game before exporting.")
        if mode == "original":
            if not g.get("original"):
                raise ValueError("No source PGN for this game.")
            text = g["original"]
        else:
            analysis = None
            if mode == "annotated" and (
                runtime.blocked or not (analysis := store.analysis(game_id))
            ):
                raise ValueError("Analysis unavailable. Finish recording and run a review.")
            text = export_pgn(g, analysis)
        return _pgn(text, f"game-{game_id}-{mode}")

    @app.get("/api/events")
    def events(
        game_id: int | None = Query(default=None, gt=0, lt=2**63),
        before: int | None = Query(default=None, gt=0, lt=2**63),
        limit: int = Query(default=100, ge=1, le=500),
        routine: bool = False,
    ):
        return recent_events(store, before=before, limit=limit, game_id=game_id, routine=routine)

    @app.get("/api/archive-space")
    def archive_space():
        """Logical snapshot sizes on demand. A full backup verifies the actual contents."""
        import stat

        from .collection import _directory
        from .trace_source import _ARCHIVE, _unlinked

        if runtime.fixed_device:
            raise ValueError("Check saved recorder snapshots on the desktop recorder.")
        folder = store.path.parent / "archives"
        count = total = 0
        try:
            try:
                _directory(folder)
            except FileNotFoundError:
                return {"archives": 0, "bytes": 0}
            for path in folder.iterdir():
                if not _ARCHIVE.fullmatch(path.name):
                    continue  # Ignore unfinished pulls, sidecars and unrelated files.
                info = _unlinked(path)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("Expected a single regular file for each recorder snapshot.")
                count += 1
                total += info.st_size
        except OSError as exc:
            raise HTTPException(
                503, "Cannot measure recorder snapshots. Check the archives folder and retry."
            ) from exc
        return {"archives": count, "bytes": total}

    @app.get("/api/export")
    def bulk_export(date: str | None = Query(default=None, max_length=10)):
        text, included, omitted = export_games(store, date)
        if not included:
            raise ValueError("No confirmed games with moves in this selection.")
        response = _pgn(text, f"games-{date or 'all'}")
        response.headers["X-Included"] = str(included)
        response.headers["X-Omitted"] = str(omitted)
        return response

    @app.get("/api/snapshot")
    @app.post("/api/collection")
    def download(request: Request):
        collection = request.method == "POST"
        if collection and runtime.fixed_device:
            raise ValueError("Use the desktop recorder to back up the combined library.")
        if not download_lock.acquire(blocking=False):
            raise HTTPException(409, "A backup is already running.")
        tmp = None
        try:
            if shutil.disk_usage(store.path.parent).free < ledger_size():
                raise HTTPException(
                    507, "The recorder needs space for one more copy of the ledger."
                )
            tmp = tempfile.TemporaryDirectory(prefix="dgt-export-", dir=store.path.parent)
            if collection:
                from .collection import bundle

                path = Path(tmp.name) / "plykeep.zip"
                summary = bundle(store, path)
                digest = summary["sha256"]
                headers = {
                    "X-Games": str(summary["games"]),
                    "X-Archives": str(summary["archives"]),
                }
            else:
                path = snapshot(store.path, Path(tmp.name) / "ledger.sqlite3")
                with path.open("rb") as f:
                    digest = hashlib.file_digest(f, "sha256").hexdigest()
                headers = {}

            def release():
                try:
                    tmp.cleanup()
                finally:
                    download_lock.release()

            return SnapshotResponse(
                path,
                filename=f"{path.stem}-{digest[:12]}{path.suffix}",
                media_type="application/zip" if collection else "application/octet-stream",
                headers={"X-SHA256": digest, **headers},
                release=release,
            )
        except BaseException as exc:
            download_lock.release()
            if tmp:
                tmp.cleanup()
            if isinstance(exc, OSError):
                if exc.errno == errno.ENOSPC:
                    raise HTTPException(
                        507, "Not enough space. Use the bundle command on a larger private drive."
                    ) from exc
                raise HTTPException(
                    503, "Backup failed. Check the original files and available storage."
                ) from exc
            raise

    @app.get("/api/phone")
    def phone_status():
        return receiver.status()

    @app.post("/api/phone")
    def phone_action(body: PhoneAction):
        return receiver.change(body.action, body.host)

    @app.post("/api/pull")
    def pull_games():
        from .transfer import pull

        if runtime.fixed_device:
            raise ValueError("Pull the archive from the desktop.")
        if not pull_lock.acquire(blocking=False):
            raise HTTPException(409, "An archive transfer is already running.")
        try:
            return pull(store, port=8766)
        except OSError as exc:
            raise ValueError(
                "Cannot copy the archive. Check the SSH tunnel on port 8766 and available storage."
            ) from exc
        finally:
            pull_lock.release()

    return app
