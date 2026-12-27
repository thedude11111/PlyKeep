import sqlite3

import chess
import pytest

from dgtledger.reconcile import cells_for
from dgtledger.recorder import START, Recorder, board_for
from dgtledger.store import Store


def dump(cells):
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells)


def field(square, symbol="."):
    return bytes(
        [0x8E, 0, 5, chess.square_mirror(chess.parse_square(square)), ".PRNBKQprnbkq".index(symbol)]
    )


@pytest.fixture
def rec(tmp_path):
    store = Store(tmp_path / "unit.db")
    r = Recorder(store)
    r.status("connected", "test", now=0)
    try:
        yield r
    finally:
        store.close()


def move(r, uci, at):
    b = r.board.copy()
    b.push_uci(uci)
    r.feed(dump(cells_for(b)), now=at)
    r.tick(now=at + 0.51)


def test_quarantine_and_refresh(rec):
    r = rec
    r.feed(dump(START) + field("b1"), now=0.03)
    r.feed(field("b2"), now=0.85)
    assert r.raw is None and r.state()["phase"] == "syncing"
    r.feed(dump(START), now=1)
    assert r.armed and not r.game and r.store.counts()["chunks"] == 3
    r.feed(field("e2") + field("e4", "P"), now=1.4)
    r.tick(now=1.7)
    assert r.dump_request.is_set() and not r.game
    r.feed(dump(START), now=1.73)
    r.tick(now=2)
    assert r.game is None


def test_live_handshake_rejects_stale_positions_until_first_poll(rec):
    r = rec
    r.sent(b"\x4d")
    r.sent(b"\x44")
    packet = dump(START)
    assert not r.feed(packet[:48], now=0.48)
    assert not r.feed(
        packet[48:] + field("e2") + field("e4", "P") + field("e7") + field("e5", "p"), now=0.54
    )
    assert not r.feed(packet + packet[:5], now=0.61)
    assert r.raw is None and not r.armed
    r.sent(b"\x42")
    assert not r.feed(packet[5:], now=0.68)
    assert not r.armed and not r.game
    assert not r.feed(packet[:15], now=0.74)
    assert r.feed(packet[15:], now=0.79)
    r.tick(now=2.5)
    assert r.armed and not r.game and not r.store.listing()
    assert r.store.counts()["chunks"] == 6


def test_dump_watchdog_rejects_malformed_tail(rec):
    assert rec.feed(dump(START), now=1)
    assert not rec.feed(field("g1"), now=2)
    assert not rec.feed(dump(START) + b"\x8e\x00\x05\x69\x00", now=3)
    assert rec.raw is None
    assert rec.feed(b"\x93\x00\x05\x04\x02" + dump(START), now=4)
    assert rec.firmware == "4.02"


def test_burst_sliding_and_direct_capture(rec):
    r = rec
    r.feed(dump(START), now=1)
    data = field("e2") + field("e3", "P") + field("e3") + field("e4", "P")
    data += field("d5", "p") + field("d7") + field("e4") + field("d5", "P")
    for index in range(0, len(data), 3):
        r.feed(data[index : index + 3], now=1.5 + index / 1000)
    r.tick(now=2.1)
    assert r.game["moves"] == ["e2e4", "d7d5", "e4d5"]
    assert r.store.active()["moves"] == r.game["moves"]
    assert r.board.fen() == board_for(r.store.active()).fen()


def test_rotated_repetition_is_not_reset(rec):
    r = rec
    r.feed(dump(START[::-1]), now=1)
    b = chess.Board()
    for n, u in enumerate(["g1f3", "g8f6", "f3g1", "f6g8"], 2):
        b.push_uci(u)
        r.feed(dump(cells_for(b)[::-1]), now=n)
        r.tick(now=n + 0.5)
    r.tick(now=9)
    assert r.game["rotated"] and len(r.game["moves"]) == 4 and r.game["live"]


def test_bad_stream_and_restart(rec):
    r = rec
    r.feed(dump(START), now=1)
    move(r, "d2d4", 2)
    prior = r.game_id
    r.feed(b"\x8e\x00\x05\x68\x00", now=3)
    assert r.raw is None and r.bad_frames == 1
    r.feed(field("e7"), now=3.2)
    assert r.raw is None
    r.status("disconnected", "unplug", now=4)
    r.store.close()
    s = Store(r.store.path)
    try:
        reopened = Recorder(s)
        reopened.status("connected", "reconnect", now=0)
        reopened.feed(dump(cells_for(r.board)), now=1)
        move(reopened, "d7d5", 2)
        assert reopened.game_id == prior and reopened.game["flags"]
        assert reopened.game["moves"] == ["d2d4", "d7d5"]
    finally:
        s.close()


def test_manual_correction_only_to_exact_sensor_position(rec):
    r = rec
    r.feed(dump(START), now=1)
    move(r, "e2e4", 2)
    board = r.board.copy()
    board.push_san("c5")
    board.push_san("Nf3")
    cells = cells_for(board)
    r.feed(dump(cells), now=3)
    r.tick(now=4.5)
    assert r.issue["kind"] == "unresolved"
    rev = r.game["revision"]
    with pytest.raises(ValueError):
        r.repair(r.game_id, rev, cells, 0, ["c5"])
    assert r.board.peek().uci() == "e2e4"
    r.repair(r.game_id, rev, cells, 0, ["c5", "Nf3"])
    assert r.board.fen() == board.fen()
    r.feed(dump(cells_for(board.root())), now=5)
    r.tick(now=5.9)
    assert r.game
    r.tick(now=7)
    assert not r.game and r.armed and len(r.store.listing()) == 1


def test_continued_game_after_takeback(rec):
    r = rec
    r.feed(dump(START), now=1)
    move(r, "e2e4", 2)
    prev = r.physical
    move(r, "g8f6", 3)
    r.feed(dump(prev), now=4)
    r.tick(now=4.6)
    assert r.issue["kind"] == "takeback" and r.issue["plies"] == 1
    r.repair(r.game_id, r.game["revision"], prev, 1)
    move(r, "e7e5", 5)
    assert r.game["moves"] == ["e2e4", "e7e5"]
    assert any(
        x["kind"] == "correction" and x["detail"]["previous"] == ["g8f6"] for x in r.store.events()
    )


def test_no_spurious_recording_after_checkmate(rec):
    r = rec
    r.feed(dump(START), now=1)
    for n, u in enumerate(["f2f3", "e7e5", "g2g4", "d8h4"], 2):
        move(r, u, n)
    assert r.game is None and r.store.get(r.last_game_id)["result"] == "0-1"
    r.feed(dump(cells_for(r.board)), now=7)
    assert not r.armed
    r.feed(dump(START), now=8)
    assert r.armed and not r.game
    move(r, "d2d4", 9)
    assert r.game["moves"] == ["d2d4"] and r.game_id != r.last_game_id


def test_gesture_preserves_fast_final_move(rec):
    r = rec
    r.feed(dump(START), now=1)
    move(r, "d2d4", 2)
    r.feed(
        field("g8")
        + field("f6", "n")
        + field("d4")
        + field("e1")
        + field("e8")
        + field("e4", "K")
        + field("d5", "k"),
        now=3,
    )
    r.tick(now=7.95)
    assert r.game and r.gesture.pending
    r.tick(now=8)
    assert r.game and r.dump_request.is_set()
    r.feed(dump(r.physical), now=8.01)
    r.tick(now=8.05)
    game = r.store.get(r.last_game_id)
    assert game["result"] == "1-0" and game["moves"] == ["d2d4", "g8f6"]


def test_castling_rook_first(rec):
    r = rec
    r.feed(dump(START), now=1)
    for n, u in enumerate(["g1f3", "e7e5", "g2g3", "e5e4", "f1g2", "b7b6"], 2):
        move(r, u, n)
    r.feed(field("h1") + field("f1", "R"), now=9)
    r.tick(now=10)
    assert r.issue["kind"] == "castle_pending"
    r.feed(field("e1") + field("g1", "K"), now=11)
    r.tick(now=12)
    assert r.game["moves"][-1] == "e1g1" and not r.issue


def test_no_overwriting_unknown_databases(tmp_path):
    path = tmp_path / "foreign.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE unrelated(a)")
    db.close()
    with pytest.raises(ValueError):
        Store(path)


def test_unsettled_opening_recovers_after_restart(rec):
    r = rec
    r.feed(dump(START[::-1]), now=1)
    b = chess.Board()
    b.push_san("e4")
    r.feed(dump(cells_for(b)[::-1]), now=2)
    assert r.game is None
    r = Recorder(r.store)
    r.status("connected", "replug", now=3)
    r.feed(dump(cells_for(b)[::-1]), now=4)
    r.tick(now=4.5)
    assert r.game["moves"] == ["e2e4"] and r.game["flags"] and r.rotated
    assert r.store.setting("opening") is None


def test_interrupted_first_move_and_rapid_response(rec):
    r = rec
    r.feed(dump(START), now=1)
    r.feed(field("e2") + field("e4", "P"), now=1.3)
    r.status("disconnected", "test", now=1.4)
    r.status("connected", "test", now=1.5)
    b = chess.Board()
    b.push_san("e4")
    b.push_san("e5")
    r.feed(dump(cells_for(b)), now=2.4)
    r.tick(now=3)
    assert r.game["moves"] == ["e2e4", "e7e5"] and r.game["flags"]


def test_slow_slide_superseded_with_audit(rec):
    r = rec
    r.feed(dump(START), now=1)
    move(r, "e2e3", 2)
    r.feed(field("e3") + field("e4", "P"), now=3)
    move(r, "e7e5", 4)
    assert r.game["moves"] == ["e2e4", "e7e5"]
    assert r.game["flags"] and r.board.peek().uci() == "e7e5"
    assert any(e["kind"] == "adjustment" for e in r.store.events())


def test_unresolved_reset_keeps_warning(rec):
    r = rec
    r.feed(dump(START), now=1)
    move(r, "e2e4", 2)
    r.feed(field("e4") + field("e5", "P"), now=6)
    r.tick(now=8)
    r.feed(dump(START), now=9)
    r.tick(now=11)
    assert r.store.get(r.last_game_id)["flags"]


def test_storage_failure_halts_and_cannot_leak_into_disk(rec):
    r = rec
    r.feed(dump(START), now=1)
    move(r, "e2e4", 2)
    r.feed(field("e7") + field("e5", "p"), now=3)
    r.store.db.execute(
        "CREATE TRIGGER fail_save BEFORE UPDATE ON games BEGIN SELECT RAISE(ABORT,'disk'); END"
    )
    with pytest.raises(sqlite3.Error):
        r.tick(now=3.6)
    assert r.state()["phase"] == "failed" and r.game is None
    with pytest.raises(RuntimeError):
        r.status("disconnected", "test", now=4)
    assert r.store.active()["moves"] == ["e2e4"]


def test_opening_with_interleaved_sensor_fields(rec):
    r = rec
    r.feed(dump(START), now=1)
    r.feed(field("e2") + field("e7") + field("e4", "P") + field("e5", "p"), now=2)
    r.tick(now=4)
    assert r.issue and not r.game
    r.repair(None, 0, r.physical, 0, ["e4", "e5"])
    assert r.store.active()["moves"] == ["e2e4", "e7e5"]
