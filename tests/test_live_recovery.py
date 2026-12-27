"""Anonymous recovery cases use disposable journals and controlled worker barriers."""

import http.client
import json
import ssl
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager

import pytest

from dgtledger import live, phone
from dgtledger.runtime import Runtime
from dgtledger.store import Store


def _score(seq=1, moves=("e2e4",), stream="a"):
    return {
        "stream": stream * 32,
        "seq": seq,
        "phase": "recording",
        "moves": list(moves),
        "result": "*",
    }


@pytest.fixture
def desktop(tmp_path):
    with closing(Store(tmp_path / "desktop.sqlite3")) as store:
        yield Runtime(store)


@pytest.mark.parametrize("boundary", ["clear", "usb"])
def test_clear_invalidates_an_update_already_replaying(desktop, monkeypatch, boundary):
    board = desktop.phone_live
    entered, release = threading.Event(), threading.Event()
    replay = live._replay

    def pause(moves):
        entered.set()
        assert release.wait(5), "Test did not release the synthetic replay"
        return replay(moves)

    monkeypatch.setattr(live, "_replay", pause)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(board.update, _score())
        try:
            assert entered.wait(5), "Synthetic update did not reach replay"
            if boundary == "usb":
                # A local board can connect and disconnect before phone replay
                # completes. No physical port or reader is opened by this fixture.
                monkeypatch.setattr(desktop, "fixed_device", "synthetic-usb")
                monkeypatch.setattr(desktop, "_reader", lambda *args: None)
                desktop.connect("synthetic-usb")
                desktop.disconnect()
            else:
                board.clear()
            assert board.snapshot() is None
        finally:
            release.set()
        with pytest.raises(live.Occupied):
            pending.result(timeout=5)

    assert board.snapshot() is None and not desktop.blocked
    # A receiver restart or a later phone update can still populate the view.
    assert board.update(_score(2, ["d2d4"])) == 2
    assert board.snapshot()["san"] == ["d4"]
    assert not desktop.store.listing()


@contextmanager
def _receiver(desktop, identity):
    inbox = phone._Inbox(identity, desktop, threading.Lock())
    server, thread, port = phone._serve(inbox, "127.0.0.1", 0)
    context = ssl.create_default_context(cadata=identity._certificate.decode("ascii"))
    context.check_hostname = False  # The anonymous fixture binds only to loopback.
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN

    def send(score, expected=200):
        with closing(
            http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=5)
        ) as client:
            client.request(
                "POST",
                "/v1/live",
                json.dumps(score).encode("utf-8"),
                {
                    "Authorization": f"Bearer {identity.token}",
                    "Content-Type": "application/json",
                },
            )
            with client.getresponse() as response:
                assert response.status == expected
                return json.loads(response.read())

    try:
        yield send
    finally:
        inbox.stopping.set()
        server.should_exit = True
        thread.join(8)
        assert not thread.is_alive()


def test_receiver_restart_preserves_pairing_and_accepts_fresh_takebacks(desktop):
    pytest.importorskip("cryptography")
    identity = phone.Identity.create()
    board = desktop.phone_live
    with _receiver(desktop, identity) as send:
        assert send(_score(20, ["e2e4", "e7e5"])) == {"seq": 20}
        assert board.snapshot()["san"] == ["e4", "e5"]
    assert board.snapshot() is None and not desktop.blocked

    # Resuming the same anonymous pairing needs neither a new token nor an
    # ordering history persisted from the previous temporary display.
    with _receiver(desktop, identity) as send:
        assert send(_score(1, ["d2d4", "d7d5"])) == {"seq": 1}
        assert send(_score(2, ["d2d4"])) == {"seq": 2}
        assert board.snapshot()["san"] == ["d4"]
        assert send(_score(1, ["d2d4", "d7d5"]), expected=409) == {}
        assert board.snapshot()["san"] == ["d4"]
    assert board.snapshot() is None and not desktop.blocked
    assert not desktop.store.listing()
