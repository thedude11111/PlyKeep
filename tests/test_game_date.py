"""Play across a simulated local midnight, with no machine clock or zone changes."""

import hashlib
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone

import chess
import pytest

from dgtledger import transfer
from dgtledger.backup import snapshot
from dgtledger.batch import export_games
from dgtledger.drafts import choices_for
from dgtledger.library import corrected_copy
from dgtledger.notation import parse_pgn
from dgtledger.reconcile import cells_for
from dgtledger.recorder import Recorder, board_for
from dgtledger.search import rows_for
from dgtledger.store import Store, new_game, utc


@pytest.fixture
def clock(monkeypatch):
    class Clock(datetime):
        local = timezone(timedelta(hours=2))
        instant = datetime(2026, 12, 25, 23, 59, 59, 800_000, tzinfo=local)

        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return cls.instant.astimezone(cls.local).replace(tzinfo=None)
            return cls.instant.astimezone(tz)

        def astimezone(self, tz=None):
            return super().astimezone(tz or self.local)

    monkeypatch.setattr("dgtledger.store.datetime", Clock)
    return Clock


def dump(line="", rotated=False):
    b = chess.Board()
    for token in line.split():
        b.push_san(token)
    cells = cells_for(b)
    if rotated:
        cells = cells[::-1]
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(s) for s in cells)


def connect(store):
    r = Recorder(store)
    r.status("connected", "Test", now=0)
    return r


@pytest.mark.parametrize("restart", [False, True])
def test_first_move_settles_or_reconnects_after_midnight(tmp_path, clock, restart):
    path = tmp_path / "board.db"
    with closing(Store(path)) as store:
        r = connect(store)
        r.feed(dump(), now=1)
        r.feed(dump("e4"), now=2)
        first = utc()
        assert store.active() is None
        clock.instant += timedelta(milliseconds=500)
        if not restart:
            r.tick(now=2.5)
    with closing(Store(path)) as store:
        if restart:
            r = connect(store)
            r.feed(dump("e4"), now=2)
            r.tick(now=2.5)
        game = store.active()
        assert game["date"] == "2026.12.25"
        assert game["started"] == game["times"][0]["at"] == first
        assert ("Check opening after reconnect" in game["flags"]) == restart


def test_recovered_draft_keeps_date_after_pull_to_another_zone(tmp_path, clock, monkeypatch):
    # A late game in UTC-08 starts on a different UTC calendar day.
    clock.local = timezone(timedelta(hours=-8))
    clock.instant = clock.instant.replace(tzinfo=clock.local)
    first = utc()
    assert first.startswith("2026-12-26")
    path = tmp_path / "recorder.db"
    with closing(Store(path)) as store:
        r = connect(store)
        r.feed(dump(rotated=True), now=1)
        r.feed(dump("e4 e5", True), now=2)
        clock.instant += timedelta(seconds=3)
        r.tick(now=5)
        assert r.draft
    with closing(Store(path)) as store:
        r = connect(store)
        r.feed(dump("e4 e5", True), now=1)
        r.tick(now=3)
        gid = r.finish(None, "*", 0, draft_key=r.draft_key())
        assert store.get(gid)["date"] == "2026.12.25"

    def local_snapshot(_port, target):
        return hashlib.sha256(snapshot(path, target).read_bytes()).hexdigest()

    monkeypatch.setattr(transfer, "_download", local_snapshot)
    clock.local = timezone(timedelta(hours=2))
    with closing(Store(tmp_path / "pc" / "games.db")) as pc:
        (gid,) = transfer.pull(pc)["ids"]
        g = pc.get(gid)
        assert g["started"] == g["draft"]["started"] == first
        assert g["date"] == "2026.12.25"
        (choice,) = choices_for(board_for(g), g["draft"])
        assert choice["san"] == ["e4", "e5"]
        copied = corrected_copy(pc, gid, g["revision"], choice["line"], "*")
        assert [row["id"] for row in rows_for(pc, query="2026-12-25")] == [copied, gid]
        text, included, omitted = export_games(pc, "2026.12.25")
        assert (included, omitted) == (1, 1)
        (score,) = parse_pgn(text)
        assert score["date"] == "2026.12.25" and score["moves"] == ["e2e4", "e7e5"]
        assert export_games(pc, "2026.12.26") == ("", 0, 0)


@pytest.mark.parametrize("full_dump", [False, True])
def test_manual_opening_keeps_earliest_evidence_but_no_sensor_times(tmp_path, clock, full_dump):
    with closing(Store(tmp_path / "manual.db")) as store:
        r = connect(store)
        r.feed(dump(), now=1)
        first = utc()
        # Interleaved field updates lift both pawns before placing either.
        fields = bytes.fromhex("8e00053400 8e00050c00 8e00052401 8e00051c07")
        r.feed(dump("e4 e5") if full_dump else fields, now=2)
        r.tick(now=4)
        assert bool(r.draft) == full_dump
        clock.instant += timedelta(minutes=4)
        r.repair(None, 0, r.physical, 0, ["e4", "e5"])
        g = store.active()
        assert g["started"] == first and g["date"] == "2026.12.25"
        assert g["flags"] == ["Opening supplied by the players"]
        assert g["times"] == [{"at": None, "clock": None}] * 2
        events = [e for e in store.events(g["id"]) if e["kind"] == "move"]
        assert len(events) == 2 and all(e["detail"]["observed"] is None for e in events)
        r.feed(dump("e4 e5 Nf3"), now=6)
        r.tick(now=7)
        assert store.active()["times"][2]["at"] == utc()


def test_later_repair_keeps_real_move_time_and_explicit_date(tmp_path, clock):
    with closing(Store(tmp_path / "ongoing.db")) as store:
        r = connect(store)
        r.feed(dump(), now=1)
        r.feed(dump("d4"), now=2)
        r.tick(now=3)
        first = utc()
        clock.instant += timedelta(minutes=1)
        r.feed(dump("d4 Nf6 c4"), now=4)
        r.tick(now=6)
        r.repair(r.game_id, r.game["revision"], r.physical, 0, ["Nf6", "c4"])
        game = store.active()
        assert game["date"] == "2026.12.25" and game["started"] == first
        assert [v["at"] for v in game["times"]] == [first, None, None]
        assert "Opening supplied by the players" not in game["flags"]
    assert new_game(date="1999.01.01", started=first)["date"] == "1999.01.01"
    assert new_game(date="????.??.??")["date"] == "????.??.??"
    assert datetime.fromisoformat(new_game()["started"]).tzinfo == UTC
