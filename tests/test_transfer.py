"""Local-only bridge tests. No USB device, SSH session or production database."""

import hashlib
import http.server
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace

import pytest

from dgtledger import backup, transfer
from dgtledger.store import Store, new_game, utc


@pytest.fixture
def pair(tmp_path):
    with (
        closing(Store(tmp_path / "Pi" / "bridge.db")) as server,
        closing(Store(tmp_path / "é # laptop" / "games.db")) as desk,
    ):
        game = new_game(
            white="Zoë",
            black="نور",
            moves=["e2e4", "d7d5", "e4d5"],
            ended=utc(),
            times=[
                {"at": utc(), "clock": {"left": 3, "right": 8}},
                {"at": utc(), "clock": None},
                {"at": None, "clock": None},
            ],
            flags=["Gap in sensor data"],
            rotated=True,
        )
        with server.transaction():
            server.insert(game)
            server.put_analysis(1, {"engine": "Remote"})
            server.insert(new_game(moves=["a2a4"]), live=True)
            server.chunk(b"\x86\x00\x43", 2, 5.0)
            server.event("move", 1, uci="e4d5")
            server.set_setting("players", {"white": "Bridge player"})
        yield SimpleNamespace(pi=server, desk=desk, folder=desk.path.parent / "archives", game=game)


@pytest.fixture
def tunnel(pair, tmp_path):
    reply = SimpleNamespace(status=200, headers={}, requests=[])

    def refresh():
        target = tmp_path / f"snapshot-{len(list(tmp_path.glob('snapshot-*')))}.db"
        reply.data = backup.snapshot(pair.pi.path, target).read_bytes()
        reply.filename = f"bridge-{hashlib.sha256(reply.data).hexdigest()}.sqlite3"

    reply.refresh = refresh
    refresh()

    class Recorder(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            reply.requests.append(
                (self.path, self.headers.get("X-Ledger"), self.headers.get("Host"))
            )
            self.send_response(reply.status)
            headers = {
                "Content-Length": str(len(reply.data)),
                "Content-Type": "application/octet-stream",
                "X-SHA256": hashlib.sha256(reply.data).hexdigest(),
                **reply.headers,
            }
            for key, value in headers.items():
                if value is not None:
                    self.send_header(key, value)
            self.end_headers()
            try:
                self.wfile.write(reply.data)
            except OSError:
                pass  # Some rejected HTTP responses are closed before the client reads the body.

        def log_message(self, *args):
            pass

    with http.server.HTTPServer(("127.0.0.1", 0), Recorder) as srv:
        worker = threading.Thread(target=srv.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        try:
            reply.port = srv.server_port
            yield reply
        finally:
            srv.shutdown()
            worker.join(timeout=3)


def test_example_remains_in_snapshot_only(pair, tunnel):
    from dgtledger.library import example

    sample_id = example(pair.pi)
    tunnel.refresh()
    result = transfer.pull(pair.desk, tunnel.port)
    assert result["imported"] == result["active"] == result["skipped"] == 1
    assert pair.desk.counts()["games"] == 1
    with closing(sqlite3.connect(pair.folder / result["archive"])) as raw:
        item = raw.execute(
            "SELECT json_extract(data, '$.source') FROM games WHERE id=?", (sample_id,)
        ).fetchone()
    assert item == ("sample",)


def test_verified_archive_preserves_raw_and_merges_only_closed_games(pair, tunnel, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    with pair.desk.transaction():
        pair.desk.insert(new_game(moves=["e2e3"]), live=True)
    result = transfer.pull(pair.desk, tunnel.port)
    assert tunnel.requests == [("/api/snapshot", "1", f"127.0.0.1:{tunnel.port}")]
    assert result == {
        "archive": tunnel.filename,
        "imported": 1,
        "ids": [2],
        "conflicts": 0,
        "skipped": 0,
        "active": 1,
    }
    saved = pair.desk.get(2)
    assert saved == dict(pair.game, id=2, source="bridge", live=False, analysed=False)
    assert pair.desk.active()["moves"] == ["e2e3"]
    assert pair.desk.counts() == {"games": 2, "events": 2, "chunks": 0}
    assert pair.desk.setting("players") is None and pair.desk.analysis(2) is None
    assert pair.desk.events(2)[0]["detail"]["archive"] == tunnel.filename
    archive = pair.folder / tunnel.filename
    assert archive.read_bytes() == tunnel.data
    assert not (archive.stat().st_mode & 0o222)
    assert backup.verify(archive) == {"integrity_check": "ok", "games": 2, "events": 1, "chunks": 1}
    with closing(sqlite3.connect(archive.as_uri() + "?mode=ro", uri=True)) as raw:
        assert raw.execute("SELECT raw FROM chunks").fetchone() == (b"\x86\x00\x43",)
        assert raw.execute("SELECT live FROM games WHERE id=2").fetchone() == (1,)


def test_repeat_download_then_remote_closure_and_local_edits(pair, tunnel):
    transfer.pull(pair.desk, tunnel.port)
    prior = (pair.folder / tunnel.filename).stat().st_mtime_ns
    with pair.desk.transaction():
        pair.desk.put_analysis(1, {"engine": "Local"})
    repeated = transfer.pull(pair.desk, tunnel.port)
    assert repeated["skipped"] == 1 and repeated["ids"] == []
    assert (pair.folder / tunnel.filename).stat().st_mtime_ns == prior
    with pair.desk.transaction():
        local = pair.desk.get(1)
        local["notes"] = "Saved private note."
        pair.desk.save(local)
    with pair.pi.transaction():
        active = pair.pi.active()
        active.update(live=False, ended=utc())
        pair.pi.save(active)
    tunnel.refresh()
    updated = transfer.pull(pair.desk, tunnel.port)
    assert updated["ids"] == [2] and updated["conflicts"] == 1 and updated["active"] == 0
    assert updated["differences"] == [{"id": 1, "categories": ["notes and bookmarks"]}]
    assert pair.desk.get(1)["notes"] == "Saved private note."
    assert pair.desk.analysis(1) == {"engine": "Local"}
    assert len(list(pair.folder.iterdir())) == 2
    assert pair.desk.get(2)["uid"] == active["uid"]


def test_uid_collision_never_replaces_live_game(pair, tunnel):
    with pair.desk.transaction():
        pair.desk.insert(pair.game, live=True)
    result = transfer.pull(pair.desk, tunnel.port)
    assert result["conflicts"] == 1 and not result["ids"] and pair.desk.active()
    assert result["differences"] == [{"id": 1, "categories": ["live on this PC"]}]


def test_v1_event_boundary_is_optional(pair, tunnel):
    columns = {row[1] for row in pair.pi.db.execute("PRAGMA table_info(events)")}
    if "rx_boundary" not in columns:
        pair.pi.db.execute("ALTER TABLE events ADD COLUMN rx_boundary INTEGER")
    with pair.pi.transaction():
        pair.pi.db.execute("UPDATE events SET rx_boundary=1")
    tunnel.refresh()
    result = transfer.pull(pair.desk, tunnel.port)
    assert result["ids"] == [1]
    with closing(
        sqlite3.connect((pair.folder / result["archive"]).as_uri() + "?mode=ro", uri=True)
    ) as db:
        assert db.execute("SELECT rx_boundary FROM events").fetchone() == (1,)


def test_changed_bridge_game_does_not_replace_an_earlier_import(pair, tunnel):
    transfer.pull(pair.desk, tunnel.port)
    with pair.pi.transaction():
        remote = pair.pi.get(1)
        remote["result"] = "1-0"
        pair.pi.save(remote)
    tunnel.refresh()
    again = transfer.pull(pair.desk, tunnel.port)
    assert again["conflicts"] == 1 and again["ids"] == []
    assert again["differences"] == [{"id": 1, "categories": ["result"]}]
    assert pair.desk.get(1)["result"] == "*"
    assert len(list(pair.folder.iterdir())) == 2


def test_pull_links_to_desktop_rows_without_exposing_notes_or_replacing_copies(pair, tunnel):
    with pair.desk.transaction():
        pair.desk.insert(new_game(moves=["d2d4"]))
    with pair.pi.transaction():
        pair.pi.insert(new_game(moves=["b2b4"]))
        pair.pi.insert(new_game(moves=["b2b3"]))
    tunnel.refresh()
    assert transfer.pull(pair.desk, tunnel.port)["ids"] == [2, 3, 4]
    with pair.desk.transaction():
        game = pair.desk.get(2)
        game["white"] = "Local player"
        game["annotations"] = {"1": {"text": "Private thought", "starred": True}}
        pair.desk.save(game)
    with pair.pi.transaction():
        game = pair.pi.get(3)
        game.update(moves=["b2b4", "e7e5"], result="1-0")
        pair.pi.save(game)
        game = pair.pi.get(4)
        game["other"] = None  # Absent and null are distinct in the original comparison.
        pair.pi.save(game)
    tunnel.refresh()
    report = transfer.pull(pair.desk, tunnel.port)
    assert report["conflicts"] == 3 and report["active"] == 1
    assert report["differences"] == [
        {"id": 2, "categories": ["game details", "notes and bookmarks"]},
        {"id": 3, "categories": ["moves", "result"]},
        {"id": 4, "categories": ["other saved data"]},
    ]
    assert "Private thought" not in str(report) and "Local player" not in str(report)
    assert pair.desk.get(3)["moves"] == ["b2b4"]
    assert "differences" not in pair.desk.events()[0]["detail"]


def test_concurrent_repeat_delivery(pair, tunnel):
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(transfer.pull, pair.desk, tunnel.port) for _ in range(2)]
    results = [job.result() for job in jobs]
    assert sorted(r["imported"] for r in results) == [0, 1]
    assert sorted(r["skipped"] for r in results) == [0, 1]
    assert list(pair.folder.iterdir()) == [pair.folder / tunnel.filename]


def test_archive_remains_on_local_merge_failure(pair, tunnel):
    with pair.pi.transaction():
        pair.pi.insert(new_game(moves=["a2a3"]))
    tunnel.refresh()
    pair.desk.db.execute(
        """
        CREATE TRIGGER failed_write AFTER INSERT ON games WHEN NEW.id=2
        BEGIN SELECT RAISE(ABORT,'Fixture full'); END
    """
    )
    with pytest.raises(sqlite3.IntegrityError, match="Fixture full"):
        transfer.pull(pair.desk, tunnel.port)
    assert pair.desk.counts() == {"games": 0, "events": 0, "chunks": 0}
    assert (pair.folder / tunnel.filename).read_bytes() == tunnel.data


@pytest.mark.parametrize("status,message", [(507, "storage on the Pi"), (409, "another backup")])
def test_remote_snapshot_error_identifies_the_recovery_step(pair, tunnel, status, message):
    tunnel.status = status
    with pytest.raises(ValueError, match=message):
        transfer.pull(pair.desk, tunnel.port)
    assert not any(pair.folder.iterdir())
    assert not pair.desk.listing()


@pytest.mark.parametrize(
    "status,headers",
    [
        (302, {"Location": "http://127.0.0.1:1/elsewhere"}),
        (500, {}),
        (200, {"Content-Type": "text/html"}),
        (200, {"Content-Encoding": "gzip"}),
        (200, {"Transfer-Encoding": "chunked"}),
        (200, {"Content-Length": None}),
        (200, {"Content-Length": "100"}),
        (200, {"Content-Length": str(transfer._MAX_BYTES + 1)}),
        (200, {"Content-Length": "2048.0"}),
        (200, {"Content-Length": "1000000"}),
        (200, {"X-SHA256": None}),
        (200, {"X-SHA256": "f" * 64}),
    ],
)
def test_rejects_wrong_status_headers_and_truncated_body(pair, tunnel, status, headers):
    tunnel.status = status
    tunnel.headers = headers
    with pytest.raises(ValueError):
        transfer.pull(pair.desk, tunnel.port)
    assert len(tunnel.requests) == 1
    assert not any(pair.folder.iterdir())
    assert not pair.desk.listing()


@pytest.mark.parametrize(
    "change",
    [
        "PRAGMA user_version=2",
        "PRAGMA application_id=1",
        "ALTER TABLE events ADD COLUMN extra",
        "CREATE TRIGGER extra AFTER UPDATE ON games BEGIN SELECT 1; END",
        "UPDATE games SET live=2 WHERE id=1",
        "UPDATE games SET data='{' WHERE id=1",
        "UPDATE games SET uid='wrong uid' WHERE id=1",
        "UPDATE games SET data=json_set(data,'$.moves[0]','e2e7') WHERE id=1",
        "UPDATE games SET data=json_set(data,'$.times[0]',1) WHERE id=1",
    ],
)
def test_bad_database_or_game_rejected(pair, tunnel, change):
    with pair.pi.transaction():
        pair.pi.db.execute(change)
    tunnel.refresh()
    with pytest.raises(ValueError):
        transfer.pull(pair.desk, tunnel.port)
    assert not any(pair.folder.iterdir())
    assert not pair.desk.listing()


@pytest.mark.parametrize("damage", ["foreign", "wal", "truncated"])
def test_digest_alone_does_not_establish_a_usable_backup(pair, tunnel, damage):
    if damage == "foreign":
        tunnel.data = b"x" * 1024
    elif damage == "wal":
        tunnel.data = tunnel.data[:18] + b"\x02\x02" + tunnel.data[20:]
    else:
        tunnel.data = tunnel.data[:4096]
    with pytest.raises(ValueError):
        transfer.pull(pair.desk, tunnel.port)
    assert not any(pair.folder.iterdir())
    assert not pair.desk.listing()


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm", "-journal"])
def test_no_clobber_or_edits_on_collision(pair, tunnel, suffix):
    pair.folder.mkdir()
    path = pair.folder / (tunnel.filename + suffix)
    path.write_bytes(b"private local data")
    with pytest.raises(FileExistsError):
        transfer.pull(pair.desk, tunnel.port)
    assert path.read_bytes() == b"private local data"
    assert not pair.desk.listing()


@pytest.mark.parametrize("port", [None, -1, True, 0, 65536, "8766", "remote:80"])
def test_ports_only(pair, port):
    with pytest.raises(ValueError):
        transfer.pull(pair.desk, port)
    assert not pair.desk.listing()


@pytest.mark.parametrize("cap", ["_MAX_GAMES", "_MAX_PLIES", "_MAX_GAME_BYTES"])
def test_limits_precede_import(pair, tunnel, monkeypatch, cap):
    monkeypatch.setattr(transfer, cap, 1)
    with pytest.raises(ValueError):
        transfer.pull(pair.desk, tunnel.port)
    assert not any(pair.folder.iterdir())
    assert not pair.desk.listing()
