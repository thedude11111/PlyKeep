"""A full SQLite ledger must stop publishing live USB state."""

import sqlite3
from contextlib import closing

import pytest

from dgtledger.recorder import START
from dgtledger.runtime import Runtime
from dgtledger.store import Store


def dump(cells):
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(piece) for piece in cells)


def test_quota_stop_hides_last_position_and_usb_open_message(tmp_path):
    path = tmp_path / "quota.db"
    with closing(Store(path)) as store:
        rt = Runtime(store)
        rt.rec.status("connected", "USB port open", now=0)
        rt.rec.feed(dump(START), now=1)
        e4 = dump(START[:36] + "P" + START[37:52] + "." + START[53:])
        rt.rec.feed(e4, now=2)
        rt.rec.tick(now=3)
        assert rt.status()["phase"] == "recording"

        # Cap only this connection. Fill the chunks table with repeated USB polls.
        pages = store.db.execute("PRAGMA page_count").fetchone()[0]
        page_size = store.db.execute("PRAGMA page_size").fetchone()[0]
        store.db.execute(f"PRAGMA max_page_count={pages}")
        with pytest.raises(sqlite3.OperationalError) as error:
            for n in range(page_size // len(e4) + 1):
                rt.rec.feed(e4, now=4 + n)
        assert error.value.sqlite_errorcode == sqlite3.SQLITE_FULL
        assert store.counts()["chunks"] == 2 + n
        assert store.active()["moves"] == ["e2e4"]

        # A status request can arrive before or after the worker catches the error.
        before = rt.status()
        rt._fail(error.value)
        for state in (before, rt.status()):
            assert state["phase"] == "failed" and state["link"] == "stopped"
            assert state["blocked"] and state["cells"] is state["game_id"] is None
            assert state["message"] == state["error"] == rt.rec.source_error
            assert "disk space" in state["error"]

    with closing(Store(path)) as store:
        resumed = Runtime(store)
        assert store.active()["moves"] == ["e2e4"]
        assert "Gap in sensor data" in store.active()["flags"]
        assert resumed.status()["phase"] == "offline"
