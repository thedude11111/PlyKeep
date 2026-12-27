"""Local-only Pi diagnostics. Fake system tools and a disposable loopback service."""

import json
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from time import monotonic
from types import SimpleNamespace

import pytest

from deploy import check_pi as check
from dgtledger.runtime import Runtime
from dgtledger.store import Store

PRIVATE = "PRIVATE_SIMULATED_VALUE"
UNIT = "ActiveState=active\nSubState=running\nUnitFileState=enabled\n"
ABI = "cpython-313-aarch64-linux-gnu"


@pytest.fixture
def pi(monkeypatch):
    tools = SimpleNamespace(
        distro="trixie", abi=ABI, unit=UNIT, ss="", commands=[], requests=[], state={}
    )
    monkeypatch.setattr(check.platform, "system", lambda: "Linux")
    monkeypatch.setattr(check.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(
        check.platform,
        "freedesktop_os_release",
        lambda: {"VERSION_CODENAME": tools.distro},
        raising=False,
    )
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")

    def run(args, **opts):
        assert opts["timeout"] <= 5 and opts["stderr"] == check.subprocess.DEVNULL
        tools.commands.append(args)
        if args[0] == str(check.VENV):
            assert args[1:4] == ("-I", "-B", "-c")
            out = tools.abi
        elif args[0] == "/usr/bin/systemctl":
            assert "show" in args and "dgt-ledger.service" in args
            out = tools.unit
        else:
            assert args == ("/usr/bin/ss", "-Hltn", f"sport = :{check.PORT}")
            out = tools.ss
        if isinstance(out, Exception):
            raise out
        return SimpleNamespace(stdout=out)

    monkeypatch.setattr(check.subprocess, "run", run)

    class Service(BaseHTTPRequestHandler):
        def do_GET(self):
            tools.requests.append(self.path)
            status, body, kind = tools.replies[self.path]
            if body is None:
                body = json.dumps(tools.state).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-DGT-Session", PRIVATE)
            if status == 302:
                self.send_header("Location", "/redirect")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    tools.replies = {
        "/api/health": (200, b"dgt-ledger", "text/plain; charset=utf-8"),
        "/api/state": (200, None, "application/json"),
    }
    with HTTPServer(("127.0.0.1", 0), Service) as server:
        monkeypatch.setattr(check, "PORT", server.server_port)
        tools.ss = f"LISTEN 0 2048 127.0.0.1:{check.PORT} 0.0.0.0:*"
        worker = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        try:
            yield tools
        finally:
            server.shutdown()
            worker.join(2)
            assert not worker.is_alive()


def test_check_against_actual_recorder_without_starting_reader(pi, tmp_path, capsys):
    with closing(Store(tmp_path / "fixture.db")) as store:
        rt = Runtime(store, device=PRIVATE)
        rt.device = PRIVATE
        r = rt.rec
        start = bytes.fromhex("86 00 43 08 09 0a 0c 0b 0a 09 08") + b"\x07" * 8 + bytes(32)
        start += b"\x01" * 8 + bytes.fromhex("02 03 04 06 05 04 03 02")

        def expect(code, message):
            pi.state = dict(
                rt.status(),
                free_mb=500,
                ledger_bytes=65536,
                session=PRIVATE,
                players={"white": PRIVATE},
            )
            before = store.counts()
            assert check.main() == code
            out = capsys.readouterr().out
            assert message in out
            assert PRIVATE not in out and "e4" not in out and "USER" not in out
            assert store.counts() == before and rt.reader is None

        now = monotonic()
        r.status("connected", PRIVATE, now=now - 3)
        expect(1, "No recent")
        r.feed(start[:-1] + b"\0", now=now - 2)
        expect(1, "Set up")
        # Replacing the h1 rook in a field report completes the starting
        # position, but the most recent full reading still lacks that rook.
        r.feed(bytes.fromhex("8e 00 05 3f 02"), now=now - 1.8)
        expect(1, "unconfirmed")
        r.feed(start, now=now - 1.5)
        expect(0, "Ready to play")
        old = dict(pi.state, dump_age=4.9)
        assert check._board(old, 0.02)[0] == 0
        assert check._board(old, 0.07)[0] == 1  # Age could be 4.94 s before transit.
        # Older services do not report whether the current layout was confirmed.
        del pi.state["confirmed_layout"]
        assert check.main() == 2
        out = capsys.readouterr().out
        assert "No valid layout confirmation" in out and "Ready to play" not in out
        r.feed(bytes.fromhex("8e 00 05 34 00 8e 00 05 24 01"), now=now - 1)
        expect(1, "unconfirmed")
        r.tick(now=now)
        assert r.game_id and r.game["moves"] == ["e2e4"]
        expect(1, "unconfirmed")
        moved = bytearray(start)
        moved[3 + 0x34], moved[3 + 0x24] = 0, 1
        r.feed(bytes(moved))
        expect(0, "Recording now")
        r.status("disconnected", PRIVATE)
        expect(1, "USB offline")
        assert pi.requests == ["/api/health", "/api/state"] * 9


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("distro", "bookworm"),
        ("abi", "cpython-313-x86_64-linux-gnu"),
        ("unit", "ActiveState=active\nSubState=exited"),
        ("unit", FileNotFoundError(PRIVATE)),
        ("ss", ""),
        ("ss", "LISTEN 0 64 [::]:8765 [::]:*"),
        ("ss", check.subprocess.TimeoutExpired(PRIVATE, 4)),
    ],
)
def test_incomplete_install_never_contacts_endpoint(pi, capsys, field, value):
    setattr(pi, field, value)
    assert check.main() == 2
    assert not pi.requests and PRIVATE not in capsys.readouterr().out


def test_conflicting_listener_blocks_endpoint(pi):
    pi.ss += f"\nLISTEN 0 64 0.0.0.0:{check.PORT} 0.0.0.0:*"
    assert check.main() == 2 and not pi.requests


def test_never_run_probes_as_root(pi, monkeypatch):
    monkeypatch.setattr(check.os, "geteuid", lambda: 0)
    assert check.main() == 2 and not pi.commands and not pi.requests


@pytest.mark.parametrize(
    ("path", "reply"),
    [
        ("/api/health", (200, PRIVATE.encode(), "text/plain")),
        ("/api/state", (302, b"", "text/plain")),
        ("/api/state", (200, b"{", "application/json")),
        ("/api/state", (200, b"." * (check.MAX_BODY + 1), "application/json")),
        ("/api/state", (200, b'{"session":"changed","fixed":true}', "application/json")),
    ],
)
def test_wrong_service_or_inconsistent_response(pi, capsys, path, reply):
    pi.replies[path] = reply
    assert check.main() == 2
    assert pi.requests[-1] == path
    assert PRIVATE not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("warnings", "code", "message"),
    [
        ({"free_mb": 100}, 1, "Storage low"),
        ({"ledger_bytes": 520 * 1048576}, 1, "Storage low"),
        ({"dump_age": 5.1}, 1, "No recent"),
        ({"dump_age": -4}, 1, "No recent"),
        ({"dump_age": float("nan")}, 1, "No recent"),
        ({"draft": 1}, 1, "unresolved"),
        ({"draft": False}, 2, "consistent dashboard"),
        ({"counts": {"chunks": 0}}, 2, "consistent dashboard"),
        ({"confirmed_layout": False}, 1, "next full reading"),
        ({"confirmed_layout": 1}, 2, "No valid layout confirmation"),
        ({"confirmed_layout": None}, 2, "No valid layout confirmation"),
        ({"cells": "." * 64}, 1, "unconfirmed"),
        (
            {
                "device": False,
                "message": "Cannot open the port. Check permissions and close other board apps.",
            },
            1,
            "USB port unavailable",
        ),
        ({"error": PRIVATE, "confirmed_layout": False}, 2, "Recorder stopped"),
        ({"fixed": False}, 2, "consistent dashboard"),
        ({"blocked": True}, 1, "unconfirmed"),
        ({}, 1, "automatic startup"),
    ],
)
def test_hardware_status_is_separate_from_service_health(pi, capsys, warnings, code, message):
    cells = "rnbqkbnrpppppppp" + "." * 32 + "PPPPPPPPRNBQKBNR"
    pi.state = {
        "phase": "ready",
        "fixed": True,
        "session": PRIVATE,
        "device": True,
        "blocked": False,
        "error": None,
        "game_id": None,
        "cells": cells,
        "expected": cells,
        "confirmed_layout": True,
        "link": "connected",
        "issue": None,
        "draft": 0,
        "draft_key": None,
        "dump_age": 0.1,
        "ledger_bytes": 65536,
        "free_mb": 500,
        "counts": {"chunks": 1},
    }
    if not warnings:
        pi.unit = UNIT.replace("enabled", "disabled")
    pi.state.update(warnings)
    assert check.main() == code
    out = capsys.readouterr().out
    assert message in out and PRIVATE not in out and cells not in out
