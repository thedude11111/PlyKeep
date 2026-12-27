"""Synthetic USB reads in disposable SQLite files. Never open a physical board."""

import json
from contextlib import closing

import chess
import pytest

from dgtledger import backup
from dgtledger import sensor_trace as replay
from dgtledger.reconcile import cells_for
from dgtledger.recorder import START, Recorder
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store, new_game


def cells(line):
    board = chess.Board()
    for san in line.split():
        board.push_san(san)
    return cells_for(board)


def dump(line="", rotated=False):
    layout = cells(line)
    if rotated:
        layout = layout[::-1]
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(x) for x in layout)


def field(square, symbol=".", rotated=False):
    i = chess.square_mirror(chess.parse_square(square))
    return b"\x8e\x00\x05" + bytes([63 - i if rotated else i, ".PRNBKQprnbkq".index(symbol)])


@pytest.fixture
def rec(tmp_path):
    with closing(Store(tmp_path / "é #1.sqlite3")) as store:
        r = Recorder(store)
        r.status("connected", "Private port ID", now=0)
        yield r


def play(r, line, t, rotated=False):
    r.feed(dump(line, rotated), now=t)
    r.tick(now=t + 1.5)


def finish(r):
    return r.finish(r.game_id, "*", r.game["revision"] if r.game else 0, draft_key=r.draft_key())


def tags(report):
    return [step["kind"] for step in report["steps"]]


def moves(report):
    return [step["text"] for step in report["steps"] if step["kind"] == "move"]


@pytest.mark.parametrize("flipped", [True, False])
def test_opening_fragmentation_lifts_placements_and_immutable_snapshot(rec, tmp_path, flipped):
    # START, the first lift and part of a placement arrived in one read.
    first = dump("", flipped) + field("e2", ".", flipped) + field("e4", "P", flipped)
    for byte in first[:64]:
        rec.feed(bytes([byte]), now=1)
    rec.feed(first[64:-3], now=2)
    rec.feed(first[-3:], now=3)
    rec.tick(now=4)
    rec.feed(field("d7", ".", flipped) + field("d5", "p", flipped), now=5)
    rec.tick(now=6)
    rec.feed(field("e4", ".", flipped) + field("d5", "P", flipped), now=7)
    rec.tick(now=8)
    game = finish(rec)
    with rec.store.transaction():
        rec.store.event("note", game, previous="private")
    before = rec.store.counts()
    result = sensor_trace(rec.store.path, game)
    assert rec.store.counts() == before
    assert result == json.loads(json.dumps(result))
    snapshot = backup.snapshot(rec.store.path, tmp_path / "frozen.sqlite3")
    original = snapshot.read_bytes()
    assert sensor_trace(snapshot, game) == result
    assert snapshot.read_bytes() == original
    assert result["rotated"] == flipped
    assert result["readings"] == 7 and result["gaps"] == 0
    assert tags(result) == [
        "dump",
        "lift",
        "place",
        "move",
        "lift",
        "place",
        "move",
        "lift",
        "replace",
        "move",
        "finished",
    ]
    assert result["steps"][0]["cells"] == START
    assert result["steps"][1]["cells"] == START[:52] + "." + START[53:]
    assert result["steps"][1]["squares"] == ["e2"]
    assert result["steps"][1]["text"] == "White pawn lifted from e2"
    assert result["steps"][2]["cells"] == cells("e4")
    assert result["steps"][8]["squares"] == ["d5"]
    assert result["steps"][8]["cells"] == cells("e4 d5 exd5")
    assert [s["ply"] for s in result["steps"] if s["ply"]] == [1, 2, 3]
    assert "private" not in json.dumps(result).lower()


def test_reset_landmark_separates_unsettled_position_from_confirmed_moves(rec):
    rec.feed(dump(), now=1)
    play(rec, "e4", 2)
    play(rec, "e4 e5", 4)
    rec.feed(dump("e4 e5 Nf3"), now=6)
    rec.feed(dump(), now=6.1)
    rec.tick(now=8)
    report = sensor_trace(rec.store.path, rec.last_game_id)
    steps = report["steps"]
    index = tags(report).index("pending_at_reset")
    assert steps[index]["cells"] == START
    assert cells("e4 e5 Nf3") in [s["cells"] for s in steps[:index]]
    assert len(moves(report)) == 2


def test_seen_reply_precedes_backdated_commit_and_wall_clock_goes_backwards(rec, monkeypatch):
    stamps = iter(f"2026-12-26T00:00:{n:02d}+00:00" for n in range(59, 0, -1))
    monkeypatch.setattr("dgtledger.store.utc", lambda: next(stamps))
    rec.feed(dump(), now=1)
    rec.feed(dump("e4"), now=4)
    rec.feed(dump("e4 e5"), now=4.02)
    rec.tick(now=6)
    report = sensor_trace(rec.store.path, finish(rec))
    assert tags(report) == ["dump", "dump", "dump", "move", "move", "finished"]
    a, b, c, first, *_ = report["steps"]
    assert a["at"] > b["at"] > c["at"] > first["at"]
    assert first["cells"] == cells("e4 e5") and first["ply"] == 1
    assert b["squares"] == ["e4", "e2"]


def test_handshake_reconnect_partial_reader_and_untrusted_pre_poll_frames(rec):
    for opening, t in [(True, 0), (False, 6)]:
        rec.sent(b"\x4d")
        if not opening:
            rec.status("connected", "private data", now=t)
        rec.sent(b"\x44")
        rec.feed(dump("d4") + dump("f4")[:42], now=t + 0.8)
        rec.sent(b"\x42")
        rec.feed(dump("f4")[42:] + dump("" if opening else "e4"), now=t + 1)
        play(rec, "e4" if opening else "e4 e5", t + 2)
        if opening:
            rec.feed(field("e7")[:1], now=t + 4)
            rec.status("disconnected", "private data", now=t + 5)
    result = sensor_trace(rec.store.path, finish(rec))
    assert result["gaps"] == 1
    assert moves(result) == ["Recorded e4", "Recorded e5"]
    assert "connection" in tags(result) and "invalid" in tags(result)
    assert "private" not in json.dumps(result).lower()
    for step in result["steps"]:
        assert step["cells"] in (START, cells("e4"), cells("e4 e5"), None)
        if step["kind"] in ("gap", "invalid", "connection"):
            assert step["cells"] is None


def test_resync_same_read_invalid_then_fresh_and_ignore_unseeded_fields(rec):
    play(rec, "", 1)
    play(rec, "e4", 3)
    rec.feed(b"\x8e\x00\x05\x65\x07" + field("g2") + dump("e4 e5"), now=5)
    rec.tick(now=6)
    rec.feed(field("g1") + field("f3", "N"), now=7)
    rec.tick(now=8)
    report = sensor_trace(rec.store.path, finish(rec))
    assert report["gaps"] == 1
    assert [s["cells"] for s in report["steps"] if s["kind"] == "dump"] == [
        START,
        cells("e4"),
        cells("e4 e5"),
    ]
    assert report["steps"][-1]["cells"] == cells("e4 e5 Nf3")
    assert tags(report).count("invalid") == 1
    assert "g2" not in [s for step in report["steps"] for s in step["squares"]]


def test_interrupted_opening_keeps_fresh_dump_and_partial_reply_in_damaged_read(rec):
    rec.feed(dump() + field("e2") + field("e4", "P"), now=1)
    # The opening has not settled yet. A bad square, fresh position and
    # beginning of the next lift all arrive before a game ID is allocated.
    lift = field("e7")
    rec.feed(b"\x8e\x00\x05\x63\x07" + dump("e4") + lift[:3], now=1.1)
    rec.tick(now=2)
    rec.feed(lift[3:] + field("e5", "p") + field("g1") + field("f3", "N"), now=3)
    rec.tick(now=4)
    game = finish(rec)
    report = sensor_trace(rec.store.path, game)
    assert rec.store.get(game)["moves"] == ["e2e4", "e7e5", "g1f3"]
    assert moves(report) == ["Recorded e4", "Recorded e5", "Recorded Nf3"]
    assert report["gaps"] == 1
    assert tags(report).count("invalid") == 1
    assert [s["cells"] for s in report["steps"] if s["kind"] == "place"] == [
        cells("e4"),
        cells("e4 e5"),
        cells("e4 e5 Nf3"),
    ]
    assert report["steps"][-1]["cells"] == cells("e4 e5 Nf3")


@pytest.mark.parametrize("trailing_bytes", [False, True])
def test_draft_saved_offline_after_restart_does_not_reuse_last_reading(tmp_path, trailing_bytes):
    path = tmp_path / "unplugged.db"
    with closing(Store(path)) as store:
        r = Recorder(store)
        r.status("connected", "first", now=0)
        r.feed(dump() + dump("d4 d5"), now=1)
        r.tick(now=3)
        assert r.draft and not r.game
        r.feed(field("c2")[:4], now=4)
    # Without a live game, the next run emits no explicit restart event.
    # The offline save can share the last read's boundary, but not its run.
    with closing(Store(path)) as store:
        r = Recorder(store)
        if trailing_bytes:
            # A stopped recorder journals these bytes without accepting them.
            r.feed(field("c2")[4:] + dump("h4"), now=1)
            assert r.raw is None
        game = finish(r)
        assert not store.get(game)["moves"]
        report = sensor_trace(path, game)
    assert report["readings"] == 2
    assert report["gaps"] == 1
    assert tags(report)[-3:] == ["gap", "draft", "finished"]
    assert report["steps"][-4]["cells"] == cells("d4 d5")
    assert all(s["cells"] is None for s in report["steps"][-3:])


def test_run_change_during_game_preserves_boundaries_and_pauses_until_new_dump(tmp_path):
    path = tmp_path / "restart.db"
    with closing(Store(path)) as store:
        r = Recorder(store)
        r.status("connected", "first", now=0)
        play(r, "", 10)
        play(r, "d4", 12)
        r.feed(field("e7")[:4], now=14)
    with closing(Store(path)) as store:
        r = Recorder(store)
        r.status("connected", "second", now=0)
        r.feed(dump("b4"), now=0.1)
        r.feed(field("b2"), now=1)
        play(r, "d4 d5", 2)
        report = sensor_trace(path, finish(r))
    assert tags(report) == ["dump", "dump", "move", "gap", "connection", "dump", "move", "finished"]
    assert report["steps"][5]["squares"] == []
    assert report["steps"][5]["cells"] == cells("d4 d5")


@pytest.mark.parametrize("flipped", [False, True])
def test_manually_supplied_score_uses_only_supporting_reading_and_later_changes(rec, flipped):
    rec.feed(dump("c4"), now=1)
    rec.feed(dump("d4 d5", flipped), now=2)
    rec.resume(rec.physical, ["d4", "d5"])
    play(rec, "d4 d5 c4", 4, flipped)
    result = sensor_trace(rec.store.path, finish(rec))
    assert result["steps"][0]["cells"] == cells("d4 d5")
    assert tags(result) == ["dump", "resumed", "dump", "move", "finished"]
    assert moves(result) == ["Recorded c4"]
    assert result["steps"][3]["ply"] == 3


def test_unassigned_opening_draft_and_correction_dont_invent_readings(rec):
    play(rec, "", 1)
    play(rec, "e4 e5", 3)
    assert rec.draft and not rec.game
    report = sensor_trace(rec.store.path, finish(rec))
    assert "draft" in tags(report) and not moves(report)
    assert report["readings"] == 2
    play(rec, "", 6)
    play(rec, "d4 Nf6", 8)
    rec.repair(None, 0, rec.physical, 0, ["d4", "Nf6"])
    second = sensor_trace(rec.store.path, finish(rec))
    assert "correction" in tags(second)
    assert moves(second) == ["Entered d4", "Entered Nf6"]
    assert {s["cells"] for s in second["steps"]} == {START, cells("d4 Nf6")}


def test_reset_shared_boundary_does_not_leak_previous_game_or_following_game(rec):
    play(rec, "", 1)
    play(rec, "e4", 3)
    last = dump() + dump("c4") + dump()
    rec.feed(last, now=6)
    rec.tick(now=9)
    assert rec.last_game_id == 1
    play(rec, "d4", 11)
    second = finish(rec)
    play(rec, "", 14)
    play(rec, "g4", 16)
    finish(rec)
    trace = sensor_trace(rec.store.path, second)
    assert moves(trace) == ["Recorded d4"]
    assert {s["cells"] for s in trace["steps"]} == {START, cells("d4")}


def test_suppresses_idle_frames_but_preserves_takebacks(rec):
    play(rec, "", 1)
    play(rec, "Nf3", 3)
    for n in range(300):
        rec.sent(b"\x42")
        rec.feed(dump("Nf3"), now=5 + n * 3)
    play(rec, "Nf3 c5", 910)
    play(rec, "Nf3", 912)
    rec.repair(rec.game_id, rec.game["revision"], rec.physical, 1, [])
    result = sensor_trace(rec.store.path, finish(rec))
    assert result["readings"] == 4
    assert tags(result)[-2:] == ["correction", "finished"]
    assert moves(result) == ["Recorded Nf3", "Recorded c5"]
    assert rec.store.get(1)["moves"] == ["g1f3"]


def test_field_completing_setup_can_share_the_opening_read(rec):
    incomplete = bytearray(dump())
    incomplete[3 + 57] = 0
    rec.feed(incomplete, now=1)
    rec.feed(field("b1", "N") + field("e2") + field("e4", "P"), now=2)
    rec.tick(now=3)
    result = sensor_trace(rec.store.path, finish(rec))
    assert tags(result) == ["dump", "lift", "place", "move", "finished"]
    assert result["steps"][0]["cells"] == START


def test_gap_before_allocating_game_and_no_stale_startup(rec):
    rec.feed(dump(), now=1)
    rec.feed(dump("e4"), now=2)
    assert not rec.game
    rec.status("disconnected", "lost while opening", now=2.1)
    rec.sent(b"\x4d")
    rec.status("connected", "again", now=4)
    rec.feed(dump("g4"), now=4.6)
    rec.sent(b"\x42")
    play(rec, "e4", 6)
    result = sensor_trace(rec.store.path, finish(rec))
    assert result["gaps"] == 1
    assert moves(result) == ["Recorded e4"]
    assert cells("g4") not in [s["cells"] for s in result["steps"]]


def test_a_piece_continued_keeps_the_original_observation_and_adjustment(rec):
    play(rec, "", 1)
    play(rec, "e3", 3)
    play(rec, "e4", 5)
    result = sensor_trace(rec.store.path, finish(rec))
    assert tags(result) == ["dump", "dump", "move", "dump", "adjustment", "move", "finished"]
    assert "e2e3" in result["steps"][4]["text"] and "e2e4" in result["steps"][4]["text"]
    assert moves(result) == ["Recorded e3", "Recorded e4"]
    assert rec.store.get(1)["moves"] == ["e2e4"]


def test_one_read_straddling_automatic_mate_and_next_game_fails_closed(rec):
    for i, line in enumerate(["", "f3", "f3 e5", "f3 e5 g4", "f3 e5 g4 Qf6"]):
        play(rec, line, 1 + 2 * i)
    # A queen continued to h4, immediately ending the game. The same read
    # already contains a different game. No sub-frame timestamps exist.
    rec.feed(dump("f3 e5 g4 Qh4#") + dump() + dump("e4"), now=11)
    rec.tick(now=12)
    assert finish(rec) == 2
    assert rec.store.get(1)["result"] == "0-1"
    assert rec.store.get(2)["moves"] == ["e2e4"]
    for game in (1, 2):
        with pytest.raises(ValueError, match="overlaps two games"):
            sensor_trace(rec.store.path, game)


def test_preparation_outside_bounded_prelude_is_a_gap_not_an_invented_start(rec, monkeypatch):
    monkeypatch.setattr(replay, "_PRELUDE_CHUNKS", 2)
    incomplete = bytearray(dump())
    incomplete[3 + 57] = 0
    rec.feed(incomplete, now=1)
    # Simulate an old log without periodic dumps, with ordinary clock traffic.
    rec.feed(b"\x8d\x00\x0a" + bytes(7), now=2)
    rec.feed(field("b1", "N"), now=3)
    play(rec, "e4", 4)
    result = sensor_trace(rec.store.path, finish(rec))
    assert tags(result) == ["gap", "dump", "move", "finished"]
    assert result["steps"][0]["cells"] is None and result["steps"][0]["at"]
    assert result["steps"][1]["cells"] == cells("e4")


def test_unknown_missing_live_source_and_old_journals_are_not_guessed(rec, monkeypatch):
    with pytest.raises(LookupError):
        sensor_trace(rec.store.path, 1)
    for bad in [False, 1.5, -1, 0, 2**63]:
        with pytest.raises(ValueError):
            sensor_trace(rec.store.path, bad)
    play(rec, "", 1)
    play(rec, "e4", 3)
    with pytest.raises(ValueError, match="finished"):
        sensor_trace(rec.store.path, 1)
    game = finish(rec)
    with rec.store.transaction():
        rec.store.insert(new_game("sample"))
        rec.store.insert(new_game("board"))
    with monkeypatch.context() as m:
        m.setattr(replay, "_boundary_column", lambda db: "NULL")
        with pytest.raises(ValueError, match="ordering"):
            sensor_trace(rec.store.path, game)
    with pytest.raises(ValueError, match="USB"):
        sensor_trace(rec.store.path, 2)
    with pytest.raises(ValueError, match="sensor history"):
        sensor_trace(rec.store.path, 3)


@pytest.mark.parametrize("bound", ["_MAX_CHUNKS", "_MAX_EVENTS", "_MAX_BYTES", "_MAX_STEPS"])
def test_visual_limits_are_fail_closed(rec, monkeypatch, bound):
    play(rec, "", 1)
    play(rec, "e4", 3)
    saved = finish(rec)
    monkeypatch.setattr(replay, bound, 1)
    with pytest.raises(ValueError, match="timeline"):
        sensor_trace(rec.store.path, saved)
