"""Result signals during the opening, before a confirmed score exists."""

from contextlib import closing

import chess
import pytest

from dgtledger.drafts import choices_for
from dgtledger.recorder import START, Recorder
from dgtledger.store import Store

CODES = ".PRNBKQprnbkq"


def dump(cells, rotated):
    wire = cells[::-1] if rotated else cells
    return b"\x86\x00\x43" + bytes(CODES.index(piece) for piece in wire)


def fields(rotated, *edits):
    packet = bytearray()
    for edit in edits:
        index = chess.square_mirror(chess.parse_square(edit[:2]))
        packet.extend([0x8E, 0, 5, 63 - index if rotated else index, CODES.index(edit[2])])
    return packet


@pytest.fixture(params=[False, True], ids=["normal", "rotated"])
def rec(request, tmp_path):
    with closing(Store(tmp_path / "opening.db")) as store:
        r = Recorder(store)
        r.status("connected", "Synthetic board", now=0)
        r.feed(dump(START, request.param), now=1)
        assert r.armed and r.rotated == request.param
        yield r


@pytest.mark.parametrize(
    "white,black,result",
    [
        ("d4", "d5", "1/2-1/2"),
        ("e5", "e4", "1/2-1/2"),
        ("e4", "d5", "1-0"),
        ("d4", "e5", "0-1"),
    ],
)
def test_kings_lifted_before_first_move_settles(rec, white, black, result):
    rotated = rec.rotated
    rec.feed(fields(rotated, "g1.", "f3N"), now=2)
    rec.feed(fields(rotated, "e1.", "e8.", white + "K", black + "k"), now=2.2)
    rec.feed(dump(rec.physical, rotated), now=7.1)
    rec.tick(now=7.3)
    assert rec.state()["phase"] == "result" and not rec.store.listing()
    rec.feed(dump(rec.physical, rotated), now=7.4)
    rec.tick(now=7.5)
    saved = rec.store.get(rec.last_game_id)
    assert saved["moves"] == ["g1f3"] and saved["rotated"] == rotated
    assert saved["result"] == result and saved["termination"] == "king gesture"
    assert not saved["flags"] and not saved.get("draft")


def test_first_reading_contains_two_plies_and_signal_only_reports_a_draft_result(rec):
    board = chess.Board()
    board.push_san("e4")
    board.push_san("e5")
    rec.feed(dump("".join(str(board).split()), rec.rotated), now=2)
    rec.tick(now=3.5)
    assert rec.draft and not rec.game
    rec.feed(fields(rec.rotated, "e8.", "e1.", "d4k", "d5K"), now=4)
    rec.feed(dump(rec.physical, rec.rotated), now=9.1)
    rec.tick(now=9.2)
    saved = rec.store.get(rec.last_game_id)
    assert saved["result"] == "*" and saved["flags"] and not saved["moves"]
    assert saved["draft"]["reported_result"] == "1/2-1/2"
    (choice,) = choices_for(chess.Board(), saved["draft"])
    assert choice["line"] == ["e2e4", "e7e5"]


@pytest.mark.parametrize("opening", [False, True], ids=["setup", "unsettled-move"])
def test_packing_up_during_opening_signal_does_not_award_a_result(rec, opening):
    rotated = rec.rotated
    if opening:
        rec.feed(fields(rotated, "g1.", "f3N"), now=2)
    rec.feed(fields(rotated, "e1.", "e8.", "e4K", "d5k"), now=2.1)
    assert rec.gesture.pending == opening
    rec.feed(fields(rotated, "e4.", "d5.", "e1K", "e8k"), now=6.9)
    if opening:
        rec.feed(fields(rotated, "f3.", "g1N"), now=7)
    rec.feed(dump(START, rotated), now=7.4)
    rec.tick(now=9)
    assert rec.state()["phase"] == "ready" and not rec.store.listing()
