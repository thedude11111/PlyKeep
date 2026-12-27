"""Exercise the actual loopback server without opening a browser or serial port."""

import asyncio
import os
import socket
import subprocess
import sys
import uuid
from argparse import Namespace

import pytest
import uvicorn

from dgtledger import __main__ as launcher


def test_repeat_click_checks_session_and_startup_options(tmp_path, monkeypatch):
    with socket.create_server(("127.0.0.1", 0)) as spare:
        port = spare.getsockname()[1]
    args = {"db": tmp_path / "Club d'échecs.sqlite3", "port": port, "device": None, "engine": None}
    other = tmp_path / "other.sqlite3"
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(
        launcher.Runtime, "connect", lambda *a: pytest.fail("Unexpected device access")
    )

    def second_click():
        # The page title / health text alone cannot distinguish two databases.
        assert not launcher.running(port, str(uuid.uuid4()))
        launcher.serve(Namespace(**args, open=True))
        with pytest.raises(ValueError, match="already open"):
            launcher.serve(Namespace(**args, open=False))
        with pytest.raises(ValueError, match="already open"):
            launcher.serve(Namespace(**(args | {"device": "fixture-only"}), open=True))
        with pytest.raises(ValueError, match="unavailable"):
            launcher.serve(Namespace(**(args | {"db": other}), open=True))

    class OneRun(uvicorn.Server):
        async def main_loop(self):
            # Keep the event loop servicing the original recorder during the clicks.
            await asyncio.to_thread(second_click)

    monkeypatch.setattr(uvicorn, "Server", OneRun)
    launcher.serve(Namespace(**args, open=False))
    assert opened == [f"http://127.0.0.1:{port}/"]
    assert not other.exists()
    with launcher.server_lock(args["db"]) as (_, owned):
        assert owned


def test_port_conflict_does_not_start_the_recorder(tmp_path, monkeypatch, capsys):
    db = tmp_path / "test.db"
    monkeypatch.setattr(launcher, "running", lambda *a: pytest.fail("Probed an unrelated port"))
    monkeypatch.setattr(launcher.webbrowser, "open", lambda *a: pytest.fail("Opened a browser"))
    with socket.create_server(("127.0.0.1", 0)) as other:
        port = other.getsockname()[1]
        with pytest.raises(ValueError, match=f"port {port} unavailable"):
            launcher.serve(Namespace(db=db, port=port, device=None, engine=None, open=True))
    assert not db.exists()
    assert "http://" not in capsys.readouterr().out


@pytest.mark.parametrize("raises", [False, True])
def test_failed_desktop_handler_always_gives_manual_url(monkeypatch, capsys, raises):
    def unavailable(url):
        if raises:
            raise RuntimeError("handler failed")
        return False

    monkeypatch.setattr(launcher, "running", lambda *a: True)
    monkeypatch.setattr(launcher.webbrowser, "open", unavailable)
    assert not launcher.open_when_ready(12345, lambda: "fixture")
    assert "Open http://127.0.0.1:12345/ manually" in capsys.readouterr().err


def test_early_click_rechecks_session_after_a_restart(monkeypatch):
    sessions = iter([None, "previous", "current"])
    opened = []
    monkeypatch.setattr(launcher, "running", lambda port, session: session == "current")
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url) or True)
    assert launcher.open_when_ready(12345, lambda: next(sessions))
    assert opened == ["http://127.0.0.1:12345/"]


def test_unrelated_lock_file_is_preserved(tmp_path):
    lock = tmp_path / "test.db.lock"
    lock.write_bytes(b"unrelated contents")
    with (
        pytest.raises(ValueError, match="Unrecognized"),
        launcher.server_lock(tmp_path / "test.db"),
    ):
        pytest.fail("Should not have acquired the recorder lock")
    assert lock.read_bytes() == b"unrelated contents"


def test_recorder_never_writes_through_hard_link(tmp_path):
    unrelated = tmp_path / "another"
    unrelated.touch()
    try:
        (tmp_path / "test.db.lock").hardlink_to(unrelated)
    except OSError:
        pytest.skip("Hard links are unavailable on this volume.")
    with (
        pytest.raises(ValueError, match="without links"),
        launcher.server_lock(tmp_path / "test.db"),
    ):
        pytest.fail("Should not have acquired the shared lock")
    assert unrelated.read_bytes() == b""


@pytest.mark.skipif(os.name != "nt", reason="Windows redirected stream encoding")
def test_cli_reports_unicode_export_destination(tmp_path):
    db = tmp_path / "Partie.sqlite3"
    launcher.Store(db).close()
    destination = tmp_path / "試合 تجريبي.jsonl"
    env = {**os.environ, "PYTHONUTF8": "0"}
    env.pop("PYTHONIOENCODING", None)
    result = subprocess.run(
        [sys.executable, "-m", "dgtledger", "--db", str(db), "timeline", str(destination)],
        cwd=launcher.ROOT,
        env=env,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert destination.is_file()
    assert result.returncode == 0, result.stderr
    assert result.stdout.decode("utf-8").strip() == str(destination)
