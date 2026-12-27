"""Split physical corrections in disposable recorder journals, without a USB board."""

from contextlib import closing

import chess
import pytest

from dgtledger.recorder import Recorder
from dgtledger.store import Store


def layout(score):
    board = chess.Board()
    for san in score.split():
        board.push_san(san)
    return "".join(str(board).split())


def dump(cells, rotated=False):
    wire = cells[::-1] if rotated else cells
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(piece) for piece in wire)


def field(square, piece=".", rotated=False):
    index = chess.square_mirror(chess.parse_square(square))
    return bytes([0x8E, 0, 5, 63 - index if rotated else index, ".PRNBKQprnbkq".index(piece)])


@pytest.fixture
def rec(tmp_path):
    with closing(Store(tmp_path / "record-edges.db")) as store:
        recorder = Recorder(store)
        recorder.status("connected", "Synthetic board", now=0)
        yield recorder


@pytest.mark.parametrize("rotated", [False, True])
@pytest.mark.parametrize("correction_kind", ["field", "dump"])
def test_split_correction_cannot_finish_an_unsettled_mate(rec, rotated, correction_kind):
    for at, score in enumerate(("", "f3", "f3 e5", "f3 e5 g4"), 1):
        rec.feed(dump(layout(score), rotated), now=at)
        rec.tick(now=at + 0.6)
    prefix = rec.store.active()
    rec.feed(dump(layout("f3 e5 g4 Qh4#"), rotated), now=5)
    corrected = layout("f3 e5 g4 Qf6")
    packet = (
        field("h4", rotated=rotated) if correction_kind == "field" else dump(corrected, rotated)
    )
    rec.feed(packet[:-1], now=5.4)
    rec.tick(now=5.6)

    assert rec.game_id == prefix["id"] and not rec.last_game_id
    assert rec.game["moves"] == prefix["moves"] and rec.decoder.incomplete
    rec.feed(packet[-1:], now=5.7)
    if correction_kind == "field":
        rec.feed(field("f6", "q", rotated), now=5.71)
    rec.tick(now=6.3)
    assert rec.game["moves"] == [*prefix["moves"], "d8f6"]
    assert rec.game["result"] == "*" and rec.game["live"]
    assert not rec.game["flags"]
    assert not any(event["kind"] == "finished" for event in rec.store.events())


@pytest.mark.parametrize("rotated", [False, True])
def test_split_slide_records_only_the_completed_pawn_move(rec, rotated):
    rec.feed(dump(layout(""), rotated), now=1)
    rec.feed(dump(layout("e3"), rotated), now=2)
    lift = field("e3", rotated=rotated)
    rec.feed(lift[:-1], now=2.4)
    rec.tick(now=2.6)

    assert rec.game is None and rec.candidate[0] == "e2e3"
    rec.feed(lift[-1:] + field("e4", "P", rotated), now=2.7)
    rec.tick(now=3.3)
    assert rec.game["moves"] == ["e2e4"] and not rec.game["flags"]
    assert [event["detail"]["uci"] for event in rec.store.events() if event["kind"] == "move"] == [
        "e2e4"
    ]
