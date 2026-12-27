"""USB lifecycle failures use simulated workers and disposable journals only."""

from contextlib import closing
from threading import Thread

import pytest

from dgtledger.recorder import START
from dgtledger.runtime import Runtime
from dgtledger.store import Store


def dump(cells):
    return b"\x86\x00\x43" + bytes(".PRNBKQprnbkq".index(piece) for piece in cells)


def test_failed_reader_start_can_disconnect_and_retry_without_losing_game(tmp_path, monkeypatch):
    path = tmp_path / "reader.db"
    with closing(Store(path)) as store:
        runtime = Runtime(store, device="SIMULATED")
        runtime.rec.status("connected", "Simulated board", now=0)
        runtime.rec.feed(dump(START), now=1)
        e4 = START[:36] + "P" + START[37:52] + "." + START[53:]
        runtime.rec.feed(dump(e4), now=2)
        runtime.rec.tick(now=2.6)
        runtime.rec.status("disconnected", "Simulated unplug", now=3)
        saved = store.get(1)
        before = store.db.total_changes

        def unavailable(_thread):
            raise RuntimeError("simulated thread limit")

        with monkeypatch.context() as patch:
            patch.setattr(Thread, "start", unavailable)
            with pytest.raises(ValueError, match="USB reader"):
                runtime.connect("SIMULATED")
        assert runtime.reader is None and runtime.device is None
        assert runtime.serial_stop.is_set()
        assert not runtime.status()["device"]
        assert store.get(1) == saved and store.db.total_changes == before
        runtime.disconnect()

        entered = []

        def simulated_reader(port, on_data, on_status, stop, **kwargs):
            entered.append((port, stop.is_set()))
            on_status("connected", "Simulated reconnect")
            on_status("stopped", "Simulated stop")

        monkeypatch.setattr("dgtledger.runtime.run_serial", simulated_reader)
        runtime.connect("SIMULATED")
        runtime.reader.join(timeout=2)
        assert not runtime.reader.is_alive()
        assert entered == [("SIMULATED", False)]
        runtime.close()
        assert store.get(1)["moves"] == ["e2e4"]

    with closing(Store(path)) as store:
        assert store.active()["moves"] == ["e2e4"]
