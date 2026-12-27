"""Check setup hints using sensor-order strings, without a USB device."""

import chess
import pytest

from dgtledger.setup_board import setup_hint

START = "rnbqkbnrpppppppp" + "." * 32 + "PPPPPPPPRNBQKBNR"


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("previous", [False, True])
def test_piece_names_and_orientation_before_new_game(reverse, previous):
    layout = ".nbqkbnrpppppppp" + "." * 32 + "PPPPPPPPRBNQKBNR"
    raw = layout[::-1] if reverse else layout
    cells = raw[::-1] if previous else raw
    assert setup_hint(cells, previous) == {
        "cells": layout,
        "rotated": reverse,
        "differences": [
            {"square": "a8", "expected": "Black rook", "actual": "empty"},
            {"square": "b1", "expected": "White knight", "actual": "White bishop"},
            {"square": "c1", "expected": "White bishop", "actual": "White knight"},
        ],
    }


def test_rotated_extra_queen_is_on_the_correct_square():
    # The sensor's a8 is White's h1. Its first square on rank six is h3.
    raw = "RNBKQBNRPPPPPPPPQ" + "." * 31 + "pppppppprnbkqbnr"
    assert setup_hint(raw)["differences"] == [
        {"square": "h3", "expected": "empty", "actual": "White queen"}
    ]


def test_show_all_six_or_no_partial_advice():
    layout = "......" + START[6:]
    assert [d["square"] for d in setup_hint(layout)["differences"]] == [
        "a8",
        "b8",
        "c8",
        "d8",
        "e8",
        "f8",
    ]
    assert setup_hint("." * 7 + START[7:]) is None


@pytest.mark.parametrize(
    "layout", [None, "." * 64, START, START[::-1], START[:16] + "." * 32 + START[:16][::-1]]
)
def test_no_hint_without_a_near_match(layout):
    assert setup_hint(layout) is None


def test_no_hint_after_any_first_move():
    board = chess.Board()
    for move in list(board.legal_moves):
        board.push(move)
        layout = "".join(str(board).split())
        assert setup_hint(layout) is setup_hint(layout[::-1]) is None
        board.pop()


@pytest.mark.parametrize("opening", ["e4 d5 exd5", "Nf3 Nc6 Ng5 Nb8 Nxf7"])
def test_no_hint_during_an_opening_capture(opening):
    board = chess.Board()
    for move in opening.split():
        board.push_san(move)
    layout = "".join(str(board).split())
    assert setup_hint(layout) is setup_hint(layout[::-1]) is None


@pytest.mark.parametrize("bad", ["", START + ".", "?" + START[1:]])
def test_malformed_sensor_input_is_rejected(bad):
    with pytest.raises(ValueError, match="64"):
        setup_hint(bad)
