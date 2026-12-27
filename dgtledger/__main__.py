"""PlyKeep command line and local server."""

import argparse
import hashlib
import http.client
import json
import os
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from contextlib import closing, contextmanager, suppress
from pathlib import Path

from .backup import restore, snapshot, verify
from .runtime import ROOT, Runtime, engine_path
from .store import Store
from .transport import ports

DEFAULT = ROOT / ".data" / "ledger.sqlite3"
BUSY = "This ledger is already open in a different recorder, or cannot be locked."
LOCK_TAG = b"DGT1"
LOCK_SIZE = len(LOCK_TAG) + 32 + 36  # Startup fingerprint and random Store.run UUID.


@contextmanager
def server_lock(path, *, reuse=False):
    """Reserve byte zero. Duplicate launchers may read the session after it."""
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(path.suffix + ".lock")
    if lock.is_symlink():
        raise ValueError("Use a local recorder lock file without links.")
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "r+b", buffering=0) as f:
        if os.fstat(fd).st_nlink != 1:
            raise ValueError("Use a local recorder lock file without links.")
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if not reuse:
                raise ValueError(BUSY) from exc
            yield f, False
            return
        previous = f.read(LOCK_SIZE + 2)
        if previous and not (
            previous.startswith(b"\0" + LOCK_TAG) and len(previous) == LOCK_SIZE + 1
        ):
            raise ValueError("Unrecognized recorder lock file. Choose another database path.")
        # Discard only our own stale marker (for example after a power cut).
        # An idle lock file is empty and never points to an earlier session.
        if previous:
            f.truncate(0)
        try:
            yield f, True
        finally:
            f.truncate(0)


def running(port, session):
    try:
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=0.5)) as client:
            client.request("GET", "/api/health")
            res = client.getresponse()
            return (
                res.status == 200
                and res.getheader("X-DGT-Session") == session
                and res.read(80) == b"dgt-ledger"
            )
    except (OSError, http.client.HTTPException):
        return False


def open_when_ready(port, current_session):
    deadline = time.monotonic() + 5
    url = f"http://127.0.0.1:{port}/"
    while time.monotonic() < deadline:
        session = current_session()
        if session and running(port, session):
            try:
                if webbrowser.open(url):
                    return True
            except Exception as exc:  # noqa: BLE001 - third-party browser handler boundary
                print(f"Browser handler failed ({type(exc).__name__}).", file=sys.stderr)
            print(f"Browser unavailable. Open {url} manually.", file=sys.stderr)
            return False
        time.sleep(0.1)
    print("Could not verify the selected recorder. Check its window.", file=sys.stderr)
    return False


def reopen(lock, fingerprint, port):
    def current_session():
        # Concurrent clicks can overlap the replacement of the last run's UUID.
        lock.seek(1)
        marker = lock.read(LOCK_SIZE + 1)
        if not marker:
            return None
        if len(marker) != LOCK_SIZE or not marker.startswith(fingerprint):
            raise ValueError(BUSY)
        return marker[-36:].decode("ascii")

    if not open_when_ready(port, current_session):
        raise SystemExit(1)


def serve(args):
    import uvicorn

    from .web import create_app

    engine = engine_path(args.engine)
    config = json.dumps([args.port, args.device, engine]).encode()
    fingerprint = LOCK_TAG + hashlib.sha256(config).digest()
    with server_lock(args.db, reuse=args.open) as (lock, owner):
        if not owner:
            return reopen(lock, fingerprint, args.port)
        # Hold the actual listening socket before touching the ledger or USB port.
        # A health response on a busy port might belong to a different archive.
        try:
            listener = socket.create_server(("127.0.0.1", args.port))
        except OSError as exc:
            raise ValueError(
                f"Local port {args.port} unavailable. Close the other app or choose another --port."
            ) from exc
        with listener, closing(Store(args.db)) as store:
            runtime = Runtime(store, device=args.device, engine=engine)
            server = uvicorn.Server(
                uvicorn.Config(
                    create_app(runtime),
                    host="127.0.0.1",
                    port=args.port,
                    workers=1,
                    proxy_headers=False,
                    access_log=False,
                    server_header=False,
                    timeout_graceful_shutdown=10,
                )
            )
            lock.seek(1)
            lock.write(fingerprint + store.run.encode("ascii"))
            if args.open:
                threading.Thread(
                    target=open_when_ready, args=(args.port, lambda: store.run), daemon=True
                ).start()
            print(
                f"PlyKeep   http://127.0.0.1:{args.port}/\nArchive      {store.path}\n"
                "Keep this window open while recording. Use Ctrl+C to stop.",
                flush=True,
            )
            with suppress(KeyboardInterrupt):
                server.run(sockets=[listener])
            if not server.started:
                raise ValueError("The recorder failed to start. Check the messages above.")


def cli():
    parser = argparse.ArgumentParser(
        prog="dgtledger", description="Record and review games privately."
    )
    parser.add_argument("--db", type=Path, default=DEFAULT, help="Path to the local SQLite ledger")
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("ports", help="List ports without opening them")
    server = commands.add_parser("serve", help="Run the private dashboard and recorder")
    server.add_argument("--open", action="store_true", help="Open the local dashboard in a browser")
    server.add_argument("--port", type=int, default=8765)
    server.add_argument("--device", help="Fixed USB serial port for unattended recording")
    server.add_argument("--engine", help="Trusted local UCI executable")
    commands.add_parser("verify", help="Check the ledger and count stored records")
    commands.add_parser("backup").add_argument("destination", type=Path)
    commands.add_parser(
        "bundle", help="Verify and save the ledger and its original recorder snapshots together"
    ).add_argument("destination", type=Path, help="New private ZIP file in an existing folder")
    recovery = commands.add_parser(
        "recover", help="Check a full backup ZIP and restore its contents into a new folder"
    )
    recovery.add_argument("source", type=Path, help="Original private PlyKeep backup ZIP")
    recovery.add_argument("destination", type=Path, help="New local folder, never overwritten")
    recovery.add_argument("--sha256", help="Optional full SHA-256 saved when making the backup")
    commands.add_parser("restore").add_argument(
        "destination", type=Path, help="New database, never overwritten"
    )
    commands.add_parser(
        "pull", help="Copy a trusted recorder via an existing SSH tunnel"
    ).add_argument("--port", type=int, default=8766)
    timeline = commands.add_parser(
        "timeline", help="Write a private NDJSON transcript of events and serial bytes"
    )
    timeline.add_argument("destination", type=Path)
    timeline.add_argument("--run")
    commands.add_parser("runs", help="Show recording sessions")
    args = parser.parse_args()
    if hasattr(args, "port") and not 1 <= args.port <= 65535:
        parser.error("Choose a port in the range 1–65535.")
    if args.cmd == "serve":
        return serve(args)
    if args.cmd == "ports":
        data = ports()
    elif args.cmd == "verify":
        data = verify(args.db)
    elif args.cmd == "bundle":
        from .collection import bundle

        data = bundle(args.db, args.destination)
    elif args.cmd == "recover":
        from .collection import recover

        data = recover(args.source, args.destination, sha256=args.sha256)
    elif args.cmd in ("restore", "backup"):
        return print((restore if args.cmd == "restore" else snapshot)(args.db, args.destination))
    elif args.cmd == "pull":
        from .transfer import pull

        with closing(Store(args.db)) as store:
            data = pull(store, port=args.port)
    elif args.cmd == "runs":
        from .timeline import run_info

        data = run_info(args.db)
    elif args.cmd == "timeline":
        from .timeline import iter_timeline

        with args.destination.open("x", encoding="utf-8") as out:
            for row in iter_timeline(args.db, args.run):
                print(json.dumps(row, ensure_ascii=False), file=out)
        return print(args.destination)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    # A successful export must not report failure while printing a filename that
    # cannot be represented by the Windows ANSI code page used for pipes.
    if (
        os.name == "nt"
        and hasattr(sys.stdout, "reconfigure")
        and not sys.stdout.isatty()
        and not os.environ.get("PYTHONIOENCODING")
    ):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        cli()
    except (OSError, ValueError, sqlite3.Error, http.client.HTTPException) as exc:
        sys.exit(f"PlyKeep: {exc}")
