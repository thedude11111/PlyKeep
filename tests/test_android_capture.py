"""Replay the exact Chaquopy entry points against temporary phone and desktop stores."""

import array
import hashlib
import json
from contextlib import closing

import chess
import pytest

from android.app.src.main.python import mobile
from dgtledger import backup, transfer
from dgtledger.notation import parse_pgn
from dgtledger.reconcile import cells_for
from dgtledger.recorder import START
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store
from dgtledger.trace_source import trace_source


def packet(cells):
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells)


def ask(phone, op, **kwargs):
    return json.loads(phone.command(json.dumps(dict(op=op, **kwargs))))


def state(phone):
    return json.loads(phone.state())


class Bench:
    def __init__(self, monkeypatch, tmp_path):
        self.now = 7.0
        self.db = tmp_path / "phone.sqlite3"
        self.raw = bytearray()
        monkeypatch.setattr(mobile.time, "monotonic", lambda: self.now)
        self.phone = mobile.Ledger(self.db)

    def wire(self, data):
        self.raw.extend(data)
        self.phone.receive(array.array("b", data))

    def handshake(self):
        p = self.phone
        p.connect()
        p.sent(0x4D)
        self.now += 0.14
        assert p.step() == 0
        self.now += 0.02
        assert p.step() == 0x44
        p.sent(0x44)
        self.wire(b"\x93\0\x05\x04\x02" + packet(START))
        self.now += 0.60
        self.wire(packet(START)[:17])
        assert p.step() == 0
        assert state(p)["phase"] == "syncing"
        self.now += 0.07
        assert p.step() == 0x42
        p.sent(0x42)
        self.wire(packet(START)[17:])
        assert state(p)["cells"] is None

    def move(self, uci, *, reverse=False):
        board = self.phone.rec.board.copy()
        board.push_uci(uci)
        self.now += 0.3
        pos = cells_for(board)
        self.wire(packet(pos[::-1] if reverse else pos))
        self.now += 0.55
        command = self.phone.step()
        if command:
            assert command == 0x42
            self.phone.sent(command)


@pytest.fixture
def bench(monkeypatch, tmp_path):
    b = Bench(monkeypatch, tmp_path)
    try:
        yield b
    finally:
        b.phone.close()


def test_power_observations_survive_reopen_and_follow_game(bench, tmp_path):
    p = bench.phone
    bench.handshake()
    p.power("start", 0, 92, False)
    bench.wire(packet(START))
    bench.move("e2e4")
    p.power("sample", 301, 89, False)
    p.power("sample", 425, 90, True)
    p.disconnect("Cable disconnected")
    p.power("lost", 433, 90, False)
    observation = state(p)["session"]
    assert observation["state"] == "disconnected"
    assert observation["seconds"] == 433 and observation["external"]
    assert (observation["start"], observation["last"]) == (92, 90)
    path = tmp_path / "complete.sqlite3"
    mobile.snapshot(bench.db, path)
    with closing(mobile.sqlite3.connect(path)) as db:
        rows = db.execute(
            "SELECT game_id, detail FROM events WHERE kind='phone_power' ORDER BY id"
        ).fetchall()
        assert [r[0] for r in rows] == [None, 1, 1, 1]
        assert [json.loads(r[1])["percent"] for r in rows] == [92, 89, 90, 90]
    p.close()
    bench.phone = mobile.Ledger(bench.db)
    assert state(bench.phone)["session"] == observation
    assert state(bench.phone)["line"] == ["e4"]


def test_power_sample_marks_an_unexpected_restart_without_adding_idle_time(bench):
    p = bench.phone
    p.power("start", 0, -1, False)
    p.power("sample", 300, 75, False)
    p.close()
    bench.now += 100_000
    bench.phone = p = mobile.Ledger(bench.db)
    session = state(p)["session"]
    assert session["state"] == "interrupted" and session["seconds"] == 300
    assert session["start"] is None and session["last"] == 75
    p.power("start", 0, 74, False)
    p.power("stop", 99, 73, False)
    session = state(p)["session"]
    assert session["state"] == "closed" and session["seconds"] == 99
    assert session["start"] == 74 and session["last"] == 73 and not session["external"]


def test_phone_to_desktop(bench, tmp_path):
    phone = bench.phone
    assert ask(phone, "game", id=0)["value"]["positions"][-1]["san"] == "Qxf7#"
    assert not ask(phone, "games")["value"]
    assert ask(phone, "players", white="Zoë", black="طارق", event="Club") == {"value": True}
    assert "error" in ask(phone, "players", white="\na\nb")
    bench.handshake()
    bench.wire(packet(START[::-1]))
    assert state(phone)["phase"] == "ready"
    assert state(phone)["rotated"]
    assert state(phone)["firmware"] == "4.02"
    moves = ["e2e4", "e7e5", "f1c4", "b8c6", "d1h5", "g8f6", "h5f7"]
    for i, uci in enumerate(moves):
        bench.move(uci, reverse=True)
        if not i:
            assert state(phone)["line"] == ["e4"]
            assert "error" in ask(phone, "players", white="Changed")
            assert "error" in ask(phone, "pgn", id=1)
            assert not mobile.snapshot(bench.db, tmp_path / "in-progress.db", True)
    saved = ask(phone, "game", id=1)["value"]
    assert saved["white"] == "Zoë" and saved["black"] == "طارق"
    assert saved["result"] == "1-0" and saved["moves"] == moves
    assert state(phone)["closed"] == saved["uid"]
    assert state(phone)["phase"] == "saved" and state(phone)["saved_result"] == "1-0"
    assert parse_pgn(ask(phone, "pgn", id=1)["value"])[0]["moves"] == moves
    archive = tmp_path / "committed.db"
    assert mobile.snapshot(bench.db, archive, True) == saved["uid"]
    assert backup.verify(archive)["games"] == 1
    with closing(Store(tmp_path / "pc" / "ledger.db")) as pc, archive.open("rb") as stream:
        result = transfer.receive(
            pc,
            stream,
            size=archive.stat().st_size,
            digest=hashlib.sha256(archive.read_bytes()).hexdigest(),
        )
        assert result["imported"] == 1
        assert pc.get(1)["moves"] == moves
        archived = pc.path.parent / "archives" / result["archive"]
        assert archived.read_bytes() == archive.read_bytes()
        with closing(mobile.sqlite3.connect(archived)) as db:
            assert (
                b"".join(r[0] for r in db.execute("SELECT raw FROM chunks ORDER BY id"))
                == bench.raw
            )
        assert trace_source(pc, 1) == (archived, 1)
        assert sensor_trace(*trace_source(pc, 1)) == sensor_trace(bench.db, 1)


def test_rush_readings_do_not_trigger_ready_or_timeout_extension(bench):
    bench.handshake()
    p = bench.phone
    bench.wire(packet(START))
    bench.now += 0.1
    bench.wire(b"\x8e\0\5\x34\0")
    assert state(p)["phase"] == "checking"
    bench.now += 0.27
    assert p.step() == 0x42
    p.sent(0x42)
    bench.wire(packet(START))
    assert state(p)["phase"] == "ready"
    bench.now += 3.1
    assert p.step() == 0x42
    p.sent(0x42)
    bench.now += 2.1
    assert state(p)["phase"] == "checking"
    bench.wire(b"\x93\0\5\x04\x02")
    bench.now += 4.9
    assert p.step() == -1
    p.disconnect("No fresh reading.")
    assert not state(p)["cells"] and p.step() == 0
    with pytest.raises(ValueError):
        p.sent(0x42)


def test_phone_private_snapshot_needs_no_hardlinks_and_never_replaces(bench, tmp_path, monkeypatch):
    def unavailable(*args):
        raise PermissionError("Android app storage")

    monkeypatch.setattr(backup.os, "link", unavailable)
    target = tmp_path / "private-copy.db"
    assert mobile.snapshot(bench.db, target) == ""
    assert backup.verify(target)["games"] == 0
    original = target.read_bytes()
    with pytest.raises(FileExistsError):
        mobile.snapshot(bench.db, target)
    assert target.read_bytes() == original


def test_disconnect_restart_stale_confirmation_and_later_finish(bench, tmp_path):
    bench.handshake()
    bench.wire(packet(START))
    bench.move("g1f3")
    initial = state(bench.phone)
    bench.phone.disconnect("Unplugged.")
    bench.phone.close()
    bench.phone = p = mobile.Ledger(bench.db)
    assert "Gap in sensor data" in state(p)["flags"]
    bench.handshake()
    bench.wire(packet(cells_for(p.rec.board)))
    bench.move("d7d5")
    s = state(p)
    assert s["line"] == ["Nf3", "d5"]
    assert "error" in ask(p, "finish", game_id=1, revision=initial["revision"], result="*")
    assert ask(p, "finish", game_id=1, revision=s["revision"], result="*")["value"] == 1
    assert state(p)["closed"]
    assert mobile.snapshot(bench.db, tmp_path / "saved.db", True)
    assert "DGTStatus" in ask(p, "pgn", id=1)["value"]
    assert "error" in ask(p, "game", id=81)
    assert "error" in ask(p, "erase")


@pytest.mark.parametrize("change", ["lift", "reconnect", "reset"])
def test_completed_game_acknowledgement_only_applies_to_its_own_position(bench, change):
    bench.handshake()
    bench.wire(packet(START))
    p = bench.phone
    for move in ("f2f3", "e7e5", "g2g4", "d8h4"):
        bench.move(move)
    mate = cells_for(p.rec.board)
    assert state(p)["phase"] == "saved" and state(p)["saved_result"] == "0-1"
    bench.now += 5.1
    assert "saved_result" not in state(p)
    bench.wire(packet(mate))
    assert state(p)["phase"] == "saved"
    if change == "lift":
        bench.wire(packet(mate.replace("q", ".")))
        assert state(p)["phase"] == "setup"
    elif change == "reconnect":
        p.disconnect()
        bench.handshake()
    else:
        bench.wire(packet(START))
        assert state(p)["phase"] == "ready"
        bench.move("e2e4")
        assert state(p)["phase"] == "recording"
        assert state(p)["game_id"] == 2
        return
    bench.wire(packet(mate))
    assert state(p)["phase"] == "setup"
    assert "saved_result" not in state(p)


def test_setup_resume_and_repair_require_current_evidence(bench):
    p = bench.phone
    bench.handshake()
    board = chess.Board()
    board.remove_piece_at(chess.E2)
    bench.wire(packet(cells_for(board)))
    assert state(p)["setup"]["differences"][0]["square"] == "e2"
    board.reset()
    board.push_san("e4")
    cells = cells_for(board)
    bench.wire(packet(cells))
    assert "error" in ask(p, "resume", cells=cells, moves="d4")
    assert ask(p, "resume", cells=cells, moves="e4")["value"] == 1
    board.push_san("e5")
    bench.wire(packet(cells_for(board)))
    assert "error" in ask(p, "repair", game_id=1, revision=0, cells=cells, moves="", rollback=0)
    bench.now += 5.2
    bad = ask(p, "repair", game_id=1, revision=0, cells=cells_for(board), moves="e5", rollback=0)
    assert "fresh" in bad["error"]
    bench.wire(packet(cells_for(board)))
    assert ask(p, "repair", game_id=1, revision=0, cells=cells_for(board), moves="e5", rollback=0)[
        "value"
    ]
    assert state(p)["line"] == ["e4", "e5"]
