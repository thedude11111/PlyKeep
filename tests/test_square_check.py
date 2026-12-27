"""The optional bench view can only count fresh, fully observed empty-board tests."""

from contextlib import closing

import pytest

from dgtledger.recorder import Recorder
from dgtledger.store import Store

EMPTY = b"\x86\x00\x43" + bytes(64)
START = (
    b"\x86\x00\x43"
    + bytes.fromhex("08 09 0a 0c 0b 0a 09 08")
    + b"\x07" * 8
    + bytes(32)
    + b"\x01" * 8
    + bytes.fromhex("02 03 04 06 05 04 03 02")
)


@pytest.fixture
def rec(tmp_path):
    with closing(Store(tmp_path / "bench.sqlite3")) as store:
        recorder = Recorder(store)
        assert recorder.state()["sweep"] is None
        recorder.status("connected", "Simulated", now=0)
        assert recorder.state()["sweep"] is None
        yield recorder


@pytest.mark.parametrize("rotated", [False, True])
def test_test_guide_only_sees_a_fresh_full_placement(rec, rotated):
    rec.feed(EMPTY, now=0.1)  # startup quarantine
    assert rec.state()["sweep"] is None
    rec.feed(EMPTY, now=1)
    baseline = rec.state()["sweep"]
    assert baseline["number"] == 1 and baseline["raw"] == "." * 64
    last = baseline["number"]
    for target in range(64):
        physical = 63 - target if rotated else target
        report = bytearray(EMPTY)
        report[3 + physical] = 1
        rec.feed(bytes([0x8E, 0, 5, physical, 1]), now=target + 2)
        assert rec.state()["sweep"]["raw"] is None
        rec.feed(report[:19], now=target + 2.1)
        assert rec.state()["sweep"]["number"] == last
        rec.feed(report[19:], now=target + 2.2)
        seen = rec.state()["sweep"]
        assert seen["connection"] == baseline["connection"]
        assert seen["number"] == last + 1
        assert seen["raw"] == "." * physical + "P" + "." * (63 - physical)
        last += 1
    rec.feed(bytes(report), now=70)
    assert rec.state()["sweep"]["number"] == last + 1
    assert rec.store.counts()["games"] == 0
    assert rec.store.setting("opening") is None and rec.game is None


def test_sweep_resets_after_corruption_or_lost_connection(rec):
    rec.feed(EMPTY, now=1)
    before = rec.state()["sweep"]
    rec.feed(b"\x8e\x00\x05\x40\x01" + EMPTY, now=2)
    after = rec.state()["sweep"]
    assert after["connection"] != before["connection"]
    rec.status("disconnected", "Cable", now=3)
    assert rec.state()["sweep"] is None
    rec.status("connected", "Simulated", now=4)
    rec.feed(EMPTY, now=5)
    assert rec.state()["sweep"]["connection"] != after["connection"]


def test_sweep_not_available_during_setup_of_an_opening(rec):
    rec.feed(START, now=1)
    assert rec.state()["phase"] == "ready"
    assert rec.state()["sweep"] is None
    rec.feed(bytes.fromhex("8e 00 05 34 00 8e 00 05 24 01"), now=2)
    assert rec.state()["sweep"] is None
    rec.tick(now=3)
    assert rec.state()["phase"] == "recording"
    assert rec.state()["sweep"] is None
