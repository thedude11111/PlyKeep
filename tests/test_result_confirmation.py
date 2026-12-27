"""The recorder must see the final king position after the hold, including split reads."""

from contextlib import closing

import chess
import pytest

from dgtledger.notation import export_pgn
from dgtledger.recorder import START, Recorder
from dgtledger.store import Store


def dump(cells):
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(piece) for piece in cells)


def field(square, piece="."):
    index = chess.square_mirror(chess.parse_square(square))
    return bytes([0x8E, 0, 5, index, ".PRNBKQprnbkq".index(piece)])


@pytest.fixture
def held(tmp_path):
    with closing(Store(tmp_path / "signal.db")) as store:
        r = Recorder(store)
        r.status("connected", "Synthetic board", now=0)
        r.feed(dump(START), now=1)
        r.feed(field("g1") + field("f3", "N"), now=2)
        r.tick(now=2.6)
        r.feed(field("e1") + field("e8") + field("e4", "K") + field("d5", "k"), now=3)
        r.feed(dump(r.physical), now=6)
        r.dump_request.clear()
        assert r.state()["phase"] == "result"
        yield r


def test_recent_reading_and_duplicate_field_cannot_confirm_a_silent_board(held):
    r = held
    r.tick(now=8)
    assert r.game and r.dump_request.is_set()
    r.feed(field("d5", "k"), now=8.02)
    r.tick(now=8.05)
    assert r.game and r.gesture.pending
    r.feed(dump(r.physical), now=8.10)
    r.tick(now=8.15)
    r.tick(now=9)
    assert not r.game
    with closing(Store(r.store.path)) as check:
        saved = check.get(r.last_game_id)
        assert saved["result"] == "1-0" and saved["termination"] == "king gesture"
        assert export_pgn(saved).strip().endswith("1. Nf3 1-0")
        assert len([e for e in check.events() if e["kind"] == "finished"]) == 1


def test_old_dump_finishing_after_the_hold_needs_a_fresh_reading(held):
    r = held
    held_position = dump(r.physical)
    # The reported king squares were already in the first read. Delivering
    # just the final byte after the hold cannot prove they were still there.
    r.feed(held_position[:-1], now=7.9)
    r.feed(held_position[-1:], now=8.01)
    r.tick(now=8.02)
    assert r.game and r.gesture.pending and r.dump_request.is_set()
    r.feed(field("e4"), now=8.05)
    assert r.game and not r.gesture.pending


def test_new_dump_in_same_read_as_earlier_frame_tail_can_confirm(held):
    r = held
    packet = dump(r.physical)
    r.feed(packet[:14], now=7.8)
    r.feed(packet[14:] + packet[:4], now=8.1)
    r.feed(packet[4:20], now=8.2)
    r.feed(packet[20:], now=8.3)
    r.tick(now=8.35)
    assert not r.game and r.store.get(r.last_game_id)["result"] == "1-0"


@pytest.mark.parametrize("after_refresh", [False, True])
@pytest.mark.parametrize("changed", ["king", "rook", "dump"])
def test_split_correction_blocks_result_even_after_a_matching_dump(held, changed, after_refresh):
    r = held
    correction = {
        "king": field("e4"),
        "rook": field("h1"),
        "dump": dump(r.physical.replace("K", ".")),
    }[changed]
    # The timer can run between serial reads. A correction may also trail the
    # confirming dump in the very same read.
    prefix = dump(r.physical) if after_refresh else b""
    r.feed(prefix + correction[:-1], now=8.01 if after_refresh else 7.99)
    r.tick(now=8.02)
    assert r.game and r.gesture.pending
    r.feed(correction[-1:], now=8.03)
    assert not r.gesture.pending
    r.feed(dump(r.physical), now=11)
    r.tick(now=11.1)
    assert r.game and r.game["result"] == "*" and r.game["moves"] == ["g1f3"]


def test_reconnect_during_hold_cannot_confirm_the_old_signal(held):
    r = held
    signal = r.physical
    r.status("disconnected", "USB interrupted", now=7.99)
    r.status("connected", "Reconnected", now=8.2)
    for t in (9, 12, 15):
        r.feed(dump(signal), now=t)
        r.tick(now=t + 0.1)
    assert not r.gesture.pending and r.game["result"] == "*"
    assert "Gap in sensor data" in r.game["flags"]
