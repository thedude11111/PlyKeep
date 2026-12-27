"""Private, temporary ledgers and loopback-only TLS. No phone or firewall changes."""

import hashlib
import http.client
import json
import os
import secrets
import ssl
import threading
import time
from contextlib import closing
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from dgtledger import backup, phone
from dgtledger.runtime import Runtime
from dgtledger.store import Store, new_game
from dgtledger.web import create_app


@pytest.fixture
def desktop(tmp_path):
    with closing(Store(tmp_path / "desk" / "ledger.db")) as store:
        yield Runtime(store)


@pytest.fixture
def archive(tmp_path):
    with closing(Store(tmp_path / "mobile" / "ledger.db")) as store:
        with store.transaction():
            store.insert(new_game(moves=["e2e4", "d7d6"]))
            store.chunk(b"\x86" + bytes(256 * 1024), 1, 12)
        return backup.snapshot(store.path, tmp_path / "one.db").read_bytes()


@pytest.fixture
def receiver(desktop):
    pytest.importorskip("cryptography")
    pytest.importorskip("segno")
    inbox = phone._Inbox(phone.Identity.create(), desktop, threading.Lock())
    server, thread, port = phone._serve(inbox, "127.0.0.1", 0)
    context = ssl.create_default_context(cadata=inbox.identity._certificate.decode("ascii"))
    context.check_hostname = False  # connect only to the isolated local fixture by address
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN

    def call(
        uri, *, body=b"", token="", method="POST", headers=None, expected=200, wrong_digest=False
    ):
        h = {"Authorization": f"Bearer {token}"}
        if body:
            h["X-SHA256"] = "0" * 64 if wrong_digest else hashlib.sha256(body).hexdigest()
            h["Content-Type"] = "application/octet-stream"
        h.update(headers or {})
        with closing(
            http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=8)
        ) as client:
            client.request(method, uri, body, h)
            with client.getresponse() as result:
                assert result.status == expected
                assert result.getheader("Cache-Control") == "no-store"
                return json.loads(result.read())

    try:
        yield SimpleNamespace(inbox=inbox, runtime=desktop, call=call, port=port)
    finally:
        inbox.stopping.set()
        server.should_exit = True
        thread.join(8)
        assert not thread.is_alive()


def test_invite_then_import_over_real_tls(receiver, archive):
    r = receiver
    qr = r.inbox.invite("192.168.0.4")
    assert qr.startswith("data:image/png;base64,")
    code = r.inbox.code
    r.call("/v1/pair", token=secrets.token_hex(32), expected=401)
    assert r.inbox.state()["inviting"]
    auth = r.call("/v1/pair", token=code)["token"]
    assert not r.inbox.state()["inviting"]
    r.call("/v1/pair", token=code, expected=401)
    r.call("/v1/archive", token=code, body=archive, expected=401)
    assert not r.runtime.store.listing()
    response = r.call("/v1/archive", token=auth, body=archive)
    assert response == {
        "sha256": hashlib.sha256(archive).hexdigest(),
        "imported": 1,
        "skipped": 0,
        "conflicts": 0,
        "active": 0,
    }
    receipt = r.inbox.state()["receipt"]
    assert receipt["ids"] == [1]
    assert r.runtime.store.setting("phone_receipt") == receipt
    assert (r.runtime.store.path.parent / "archives" / receipt["archive"]).read_bytes() == archive
    assert r.runtime.store.get(1)["moves"] == ["e2e4", "d7d6"]
    assert r.call("/v1/archive", token=auth, body=archive)["skipped"] == 1
    events = json.dumps(r.runtime.store.events())
    assert auth not in events and code not in events
    assert len(r.runtime.store.listing()) == 1


def test_endpoint_is_upload_only_and_defers_for_active_desktop(receiver, archive):
    r = receiver
    token = r.inbox.identity.token
    for uri in ("/", "/api/snapshot", "/api/games", "/api/phone", "/v1/archive?data=1"):
        assert r.call(uri, token=token, expected=404) == {}
    r.call("/v1/archive", token=token, method="GET", expected=404)
    r.call("/v1/archive", token=token, headers={"Origin": "https://localhost"}, expected=404)
    r.call("/v1/archive", token=token, body=b"small", expected=400)
    r.call("/v1/archive", token=token, body=archive, wrong_digest=True, expected=422)
    r.call("/v1/archive", token=token, body=b"?" * 2048, expected=422)
    with r.inbox.pull_lock:
        r.call("/v1/archive", token=token, body=archive, expected=409)
    r.runtime.device = "simulated board"
    r.call("/v1/archive", token=token, body=archive, expected=409)
    r.runtime.device = None
    assert not r.runtime.store.listing()
    assert not list((r.runtime.store.path.parent / "archives").glob("*.sqlite3"))


def _score(seq=1, moves=("e2e4",), phase="recording", stream="a"):
    return {"stream": stream * 32, "seq": seq, "phase": phase, "moves": list(moves), "result": "*"}


def test_live_is_paired_upload_only_and_separate_from_archives(receiver, archive):
    r = receiver
    r.inbox.invite("192.168.0.6")
    code = r.inbox.code
    url = "/v1/live"
    headers = {"Content-Type": "application/json"}
    body = json.dumps(_score()).encode()
    r.call(url, token=code, body=body, headers=headers, expected=401)
    auth = r.call("/v1/pair", token=code)["token"]
    r.call(url, token=auth, method="GET", expected=404)
    r.call(url + "?x", token=auth, body=body, headers=headers, expected=404)
    r.call(url, token=auth, headers={**headers, "Origin": "null"}, body=body, expected=404)
    r.call(url, token=auth, body=body, expected=400)
    for invalid in (b"{", b"\xff", b"{}" * 13_000, b'{"seq":1,' + body[1:]):
        r.call(url, token=auth, body=invalid, headers=headers, expected=400)
    initial = r.runtime.store.counts()
    assert r.runtime.status()["phone_live"] is None
    with r.inbox.pull_lock:
        assert r.call(url, token=auth, body=body, headers=headers) == {"seq": 1}
    state = r.runtime.status()
    assert state["blocked"] and not state["device"] and state["game_id"] is None
    view = state["phone_live"]
    assert set(view) == {"moves", "san", "phase", "cells", "result", "stale"}
    assert view["san"] == ["e4"] and view["cells"][36] == "P" and view["cells"][52] == "."
    assert r.runtime.store.counts() == initial
    assert not r.inbox.state()["receipt"] and not r.runtime.store.listing()
    r.call(url, token=auth, body=body, headers=headers, expected=409)
    r.call(
        url,
        token=auth,
        body=json.dumps(_score(2, ["e2e6"])).encode(),
        headers=headers,
        expected=400,
    )
    assert r.runtime.status()["phone_live"] == view
    # A real archive can beat the final live update to the PC.
    assert r.call("/v1/archive", token=auth, body=archive)["imported"] == 1
    assert r.runtime.status()["phone_live"] == view
    finished = {**_score(4, ["e2e4", "d7d6"], "saved"), "result": "1-0"}
    assert r.call(url, token=auth, body=json.dumps(finished).encode(), headers=headers) == {
        "seq": 4
    }
    assert not r.runtime.blocked and len(r.runtime.store.listing()) == 1
    assert auth not in json.dumps(r.runtime.status())
    r.runtime.device = "desktop USB"
    r.call(url, token=auth, body=json.dumps(_score(5)).encode(), headers=headers, expected=409)


def test_loss_reconnect_corrections_and_lease(desktop):
    clock = [1.0]
    live = desktop.phone_live
    live.clock = lambda: clock[0]
    live.update(_score(1, [], "ready"))
    assert not desktop.blocked
    assert live.update(_score(2)) == 2
    assert desktop.blocked and not live.snapshot()["stale"]
    clock[0] += 14
    with pytest.raises(phone.live.Occupied):
        live.update(_score(1, stream="b"))
    clock[0] += 1
    assert live.snapshot()["stale"] and desktop.blocked
    live.update(_score(7, ["e2e4", "e7e5", "g1f3"]))
    assert not live.snapshot()["stale"]
    assert live.snapshot()["san"] == ["e4", "e5", "Nf3"]
    live.update(_score(8, ["e2e4", "c7c5"]))
    assert live.snapshot()["san"] == ["e4", "c5"]
    with pytest.raises(phone.live.Occupied):
        live.update(_score(6))
    live.update(_score(9, [], "stopped"))
    assert live.snapshot() is None and not desktop.blocked
    with pytest.raises(phone.live.Occupied):
        live.update(_score(8))
    live.update(_score(10))
    clock[0] += 15
    live.update(_score(1, ["d2d4"], stream="b"))
    with pytest.raises(phone.live.Occupied):
        live.update(_score(11, [], "stopped"))
    assert live.snapshot()["san"] == ["d4"]
    clock[0] += 60
    assert live.snapshot() is None and not desktop.blocked
    assert not desktop.store.listing()


@pytest.mark.parametrize(
    "invalid",
    [
        {"stream": "x"},
        {"seq": True},
        {"seq": -1},
        {"seq": 2**63},
        {"phase": "offline"},
        {"phase": "ready"},
        {"result": "0-1"},
        {"result": []},
        {"moves": "e2e4"},
        {"moves": [1]},
        {"moves": ["a2a5"]},
        {"moves": ["0000"]},
        {"moves": ["e2e4"] * 2049},
        {"moves": ["f2f3", "e7e5", "g2g4", "d8h4", "g1h3"]},
        {"extra": "private"},
    ],
)
def test_malformed_live_updates_cannot_replace_last_confirmed(desktop, invalid):
    live = desktop.phone_live
    live.update(_score())
    with pytest.raises(ValueError):
        live.update(_score(2) | invalid)
    assert live.snapshot()["san"] == ["e4"]
    assert live.update(_score(2, ["d2d4"])) == 2


def test_cancel_reissue_expire(receiver):
    r = receiver
    r.inbox.invite("10.0.0.4")
    first = r.inbox.code
    seen = r.inbox.state()["invite_id"]
    r.inbox.invite("10.0.0.4")
    assert seen and r.inbox.state()["invite_id"] != seen
    r.call("/v1/pair", token=first, expected=401)
    second = r.inbox.code
    r.inbox.cancel()
    assert not r.inbox.state()["invite_id"]
    r.call("/v1/pair", token=second, expected=401)
    r.inbox.invite("10.0.0.4")
    r.inbox.expiry = time.monotonic() - 1
    r.call("/v1/pair", token=r.inbox.code, expected=401)
    assert not r.inbox.state()["inviting"]


def test_restart_restore_and_revoke_on_windows(monkeypatch, desktop):
    if os.name != "nt":
        pytest.skip("Windows DPAPI only")
    pytest.importorskip("cryptography")
    pytest.importorskip("segno")
    host = "192.168.123.44"
    serve = phone._serve
    monkeypatch.setattr(phone, "addresses", lambda: [host])
    monkeypatch.setattr(phone, "_serve", lambda inbox, ip: serve(inbox, "127.0.0.1", 0))
    ui = phone.Receiver(desktop, threading.Lock())
    try:
        assert not ui.path.exists()
        ui.restore()
        assert not ui.current
        for bad in ("0.0.0.0", "::", "8.8.8.8", "localhost", "192.168.123.45", "127.0.0.1"):
            with pytest.raises(ValueError):
                ui.change("start", bad)
        assert not ui.path.exists()
        assert ui.change("start", host)["host"] == host
        pin = ui.current[0].identity.pin
        assert "qr" in ui.change("invite")
        assert "qr" not in ui.status()
        ui.stop()
        ui.restore()
        assert ui.current[0].identity.pin == pin
        assert not ui.status()["inviting"]
        desktop.phone_live.update(_score())
        assert desktop.blocked
        ui.change("pause")
        assert desktop.status()["phone_live"] is None and not desktop.blocked
        ui.restore()
        assert not ui.current
        ui.change("revoke")
        ui.change("start", host)
        assert ui.current[0].identity.pin != pin
        ui.change("pause")
    finally:
        ui.stop()


def test_no_dashboard_exposure_or_unrequested_listener(desktop, monkeypatch):
    monkeypatch.setattr(phone, "addresses", list)
    monkeypatch.setattr(phone, "_serve", lambda *args: pytest.fail("unexpected network bind"))
    with TestClient(create_app(desktop), base_url="http://127.0.0.1") as client:
        assert client.get("/api/phone").status_code == 200
        assert client.get("/api/phone", headers={"host": "192.168.0.5"}).status_code == 403
        assert client.post("/api/phone", json={"action": "start"}).status_code == 403
        result = client.post(
            "/api/phone", headers={"x-ledger": "1"}, json={"action": "start", "host": "0.0.0.0"}
        )
        assert result.status_code == 400
