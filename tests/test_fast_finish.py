"""Rapid endings on a synthetic board, with all recordings isolated per test."""

import json
from contextlib import closing
from itertools import permutations

import chess
import pytest

from dgtledger import transfer
from dgtledger.backup import snapshot
from dgtledger.drafts import choices_for
from dgtledger.library import corrected_copy
from dgtledger.notation import export_pgn
from dgtledger.recorder import Recorder, board_for
from dgtledger.store import Store


def position(score):
    board = chess.Board()
    for san in score.split():
        board.push_san(san)
    return board


def cells(board):
    return "".join(str(board).split())


def dump(layout, rotated):
    if rotated:
        layout = layout[::-1]
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(c) for c in layout)


def edits(before, after, rotated):
    data = bytearray()
    changes = [(i, b) for i, (a, b) in enumerate(zip(before, after, strict=True)) if a != b]
    for i, symbol in sorted(changes, key=lambda pair: pair[1] != "."):
        data.extend([0x8E, 0, 5, 63 - i if rotated else i, ".PRNBKQprnbkq".index(symbol)])
    return bytes(data)


def sample(rec, score, at, rotated=False, pause=0.6):
    rec.feed(dump(cells(position(score)), rotated), now=at)
    rec.tick(now=at + pause)


def finish(rec, at, method):
    if method == "signal":
        lifted = rec.physical.replace("K", ".").replace("k", ".")
        held = lifted[:27] + "K" + lifted[28:35] + "k" + lifted[36:]
        rec.feed(
            edits(rec.physical, lifted, rec.rotated) + edits(lifted, held, rec.rotated),
            now=at,
        )
        rec.feed(dump(held, rec.rotated), now=at + 4)
        rec.dump_request.clear()
        rec.tick(now=at + 5.01)
        assert rec.gesture.pending and rec.dump_request.is_set()
        rec.feed(dump(held, rec.rotated), now=at + 5.05)
        rec.tick(now=at + 5.1)
    else:
        sample(rec, "", at, not rec.rotated, 2)
    assert rec.last_game_id and not rec.game
    return rec.store.get(rec.last_game_id)


def check_proposal(saved, score):
    assert saved["flags"] and not saved["live"] and saved["result"] == "*"
    options = choices_for(board_for(saved), saved["draft"])
    assert [move.uci() for move in position(score).move_stack] in [o["line"] for o in options]


@pytest.fixture
def rec(tmp_path):
    with closing(Store(tmp_path / "rapid.db")) as store:
        r = Recorder(store)
        r.status("connected", "Test", now=0)
        yield r


@pytest.mark.parametrize("rotated", [False, True])
@pytest.mark.parametrize("via_fields", [False, True])
@pytest.mark.parametrize(
    "score,pause",
    [
        ("e4 e5 Nf3", 0.44),
        ("f3 e5 g4 Qh4#", 0.05),
        ("h4 e5 f4 Qf6 fxe5 Qf3 a3 Qg3#", 0.46),  # Qg3# could still slide to h3.
        ("Nf3 e5 g3 e4 Bg2 b6 O-O", 0.2),
    ],
)
def test_unconfirmed_last_move_survives_reset_for_review(rec, score, pause, via_fields, rotated):
    sample(rec, "", 1, rotated)
    moves = score.split()
    for n in range(1, len(moves)):
        sample(rec, " ".join(moves[:n]), n + 1, rotated)
    target = cells(position(score))
    payload = edits(rec.physical, target, rotated) if via_fields else dump(target, rotated)
    rec.feed(payload, now=12)
    rec.tick(now=12 + pause)
    assert rec.candidate
    prefix = rec.store.get(rec.game_id)
    observed = rec.candidate[2]
    saved = finish(rec, 12 + pause + 0.01, "reset")
    check_proposal(saved, score)
    assert "Check the last move before reset" in saved["flags"]
    assert saved["moves"] == prefix["moves"] and saved["times"] == prefix["times"]
    assert saved["rotated"] == rotated and saved["draft"]["cells"] == target
    (pending,) = [e for e in rec.store.events(saved["id"]) if e["kind"] == "pending_at_reset"]
    assert pending["detail"]["uci"] == position(score).peek().uci()
    assert pending["detail"]["observed"] == observed
    assert not pending["detail"]["returned"]
    assert rec.armed and not rec.draft and not rec.store.setting("draft")
    sample(rec, "d4", 16, not rotated)
    assert rec.game_id != saved["id"] and rec.game["moves"] == ["d2d4"]
    assert rec.store.get(saved["id"]) == saved


@pytest.mark.parametrize("method", ["reset", "signal"])
@pytest.mark.parametrize("prior_draft", [False, True])
def test_quick_final_snapshot_keeps_a_missing_pair_or_extends_an_existing_draft(
    rec, method, prior_draft
):
    sample(rec, "", 1)
    sample(rec, "e4", 2)
    if prior_draft:
        sample(rec, "e4 e5 Nf3", 3)
        assert rec.draft
    score = "e4 e5 Nf3 Nc6" if prior_draft else "e4 e5 Nf3"
    sample(rec, score, 4, pause=0.1)
    saved = finish(rec, 4.2, method)
    check_proposal(saved, score)
    assert saved["moves"] == ["e2e4"]
    assert saved["draft"]["reported_result"] == ("1/2-1/2" if method == "signal" else "*")


@pytest.mark.parametrize("method,pause", [("reset", 0.46), ("signal", 0.05)])
def test_settled_or_gesture_confirmed_moves_stay_final(rec, method, pause):
    sample(rec, "", 1)
    sample(rec, "e4", 2)
    sample(rec, "e4 e5", 3, pause=pause)
    saved = finish(rec, 3.5, method)
    assert saved["moves"] == ["e2e4", "e7e5"]
    assert not saved.get("draft") and not saved["flags"]
    assert saved["result"] == ("1/2-1/2" if method == "signal" else "*")


def test_cancelled_adjustment_does_not_leak_into_the_last_position(rec):
    sample(rec, "", 1)
    sample(rec, "e4", 2)
    sample(rec, "e4 e5 Nf3", 3, pause=0.05)
    sample(rec, "e4", 3.1)
    sample(rec, "e4 c5", 4)
    saved = finish(rec, 5, "reset")
    assert saved["moves"] == ["e2e4", "c7c5"]
    assert not saved.get("draft") and not saved["flags"]


def test_first_unsettled_piece_returned_to_start_does_not_make_a_game(rec):
    sample(rec, "", 1)
    sample(rec, "e4", 2, pause=0.1)
    sample(rec, "", 2.15, pause=2)
    assert rec.armed and not rec.store.listing() and not rec.draft


@pytest.mark.parametrize("pause", [0.1, 0.8, 3.0])
def test_returning_the_last_piece_first_only_keeps_immediate_proposals(rec, pause):
    sample(rec, "", 1)
    sample(rec, "f3", 2)
    sample(rec, "f3 e5", 3)
    sample(rec, "f3 e5 g4", 4)
    sample(rec, "f3 e5 g4 Qh4#", 5, pause=0.05)
    # Put the queen back before replacing the pawns.
    sample(rec, "f3 e5 g4", 5.1, pause=pause)
    sample(rec, "f3 e5", 5.11 + pause)
    sample(rec, "f3", 6.1 + pause)
    saved = finish(rec, 7.2 + pause, "reset")
    assert saved["moves"] == ["f2f3", "e7e5", "g2g4"]
    if pause < 1:
        check_proposal(saved, "f3 e5 g4 Qh4#")
        event = next(e for e in rec.store.events(saved["id"]) if e["kind"] == "pending_at_reset")
        assert event["detail"]["returned"]
    else:
        assert not saved.get("draft")


@pytest.mark.parametrize("score", ["d4 c5 c4 d5", "f3 e5 g4 Qh4#", "e4 e5 Nf3 Nc6"])
@pytest.mark.parametrize("pause", [0.1, 0.4, 0.8])
def test_every_order_of_returning_four_pieces_retains_the_line_or_flags_extra_moves(
    rec, score, pause
):
    # 24 consecutive games per case. This checks order, not power loss.
    rec.store.db.execute("PRAGMA synchronous=NORMAL")
    board = position(score)
    played = [m.uci() for m in board.move_stack]
    sample(rec, "", 1)
    for n, order in enumerate(permutations(board.move_stack)):
        t = 2 + 12 * n
        for index in range(1, 5):
            sample(
                rec, " ".join(score.split()[:index]), t + index, pause=0.1 if index == 4 else 0.6
            )
        layout = cells(board)
        for i, move in enumerate(order):
            after = list(layout)
            origin = chess.square_mirror(move.from_square)
            target = chess.square_mirror(move.to_square)
            after[origin], after[target] = layout[target], "."
            after = "".join(after)
            now = t + 4.15 + i * pause
            rec.feed(edits(layout, after, False), now=now)
            if pause > 0.25:
                rec.feed(dump(after, False), now=now + 0.25)
            rec.tick(now=now + pause - 0.01)
            layout = after
        sample(rec, "", t + 4.15 + 4 * pause, pause=2)
        assert rec.last_game_id == n + 1 and rec.armed
        saved = rec.store.get(rec.last_game_id)
        if saved["moves"] == played:
            continue
        if saved["moves"] == played[:-1]:
            check_proposal(saved, score)
            continue
        # Returning one or both knights can be genuine legal replies.
        assert saved["moves"] in (played + ["f3g1"], played + ["f3g1", "c6b8"])
        assert "Check moves made while resetting the pieces" in saved["flags"]


def test_unconfirmed_field_only_pair_cannot_create_a_multi_move_suggestion(rec):
    sample(rec, "", 1)
    sample(rec, "e4", 2)
    # Interleave two pickups. No complete position after e5 was witnessed.
    rec.feed(bytes.fromhex("8e00050c00 8e00053e00 8e00051c07 8e00052d03"), now=3)
    assert rec.physical == cells(position("e4 e5 Nf3"))
    saved = finish(rec, 3.1, "reset")
    assert saved["moves"] == ["e2e4"] and not saved.get("draft")


def test_reviewed_mate_from_a_transfer_preserves_the_sensor_record(rec, tmp_path):
    for n, score in enumerate(["", "f3", "f3 e5", "f3 e5 g4"], 1):
        sample(rec, score, n)
    sample(rec, "f3 e5 g4 Qh4#", 5, pause=0.1)
    original = finish(rec, 5.2, "reset")
    rows, active = transfer._inspect(snapshot(rec.store.path, tmp_path / "transfer.db"))
    assert not active
    saved = json.loads(rows[0])
    assert saved["draft"] == original["draft"] and saved["result"] == "*"
    (choice,) = choices_for(board_for(saved), saved["draft"])
    copy = corrected_copy(
        rec.store, original["id"], saved["revision"], choice["line"], choice["outcome"]
    )
    assert export_pgn(rec.store.get(copy)).rstrip().endswith("1. f3 e5 2. g4 Qh4# 0-1")
    assert rec.store.get(original["id"]) == original


def test_automatic_fivefold_finish_is_not_a_packing_warning(rec):
    sample(rec, "", 1)
    board = chess.Board()
    for n, move in enumerate(["Nf3", "Nf6", "Ng1", "Ng8"] * 4, 2):
        board.push_san(move)
        rec.feed(dump(cells(board), False), now=n)
        rec.tick(now=n + 0.6)
    saved = rec.store.get(rec.last_game_id)
    assert saved["result"] == "1/2-1/2" and not saved["flags"]
    assert saved["termination"] == "fivefold_repetition" and len(saved["moves"]) == 16
