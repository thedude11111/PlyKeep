"""Offline phone imports using disposable ledgers, without opening a USB device or GUI."""

import os
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import chess
import pytest

from dgtledger import backup, transfer
from dgtledger.__main__ import server_lock
from dgtledger.reconcile import cells_for
from dgtledger.recorder import Recorder
from dgtledger.sensor_trace import sensor_trace
from dgtledger.store import Store, new_game
from dgtledger.trace_source import trace_source
from tools import import_phone


@pytest.fixture
def phone(tmp_path):
    original = tmp_path / "mobile" / "ledger.db"
    target = tmp_path / "Échecs 01 à deux & شطرنج.sqlite3"
    with closing(Store(original)) as store:
        rec = Recorder(store)
        rec.status("connected", "Fixture", now=0)
        board = chess.Board()
        for i, san in enumerate((None, "e4", "c5")):
            if san:
                board.push_san(san)
            payload = bytes(".PRNBKQprnbkq".index(p) for p in cells_for(board))
            rec.feed(b"\x86\0\x43" + payload, now=1 + 2 * i)
            rec.tick(now=2 + 2 * i)
        rec.finish(rec.game_id, "*", rec.game["revision"])
        with store.transaction():
            store.insert(new_game(moves=["d2d4"]), live=True)
        backup.snapshot(original, target)
    return target


@pytest.fixture
def desktop(tmp_path):
    folder = tmp_path / "Club d'échecs !"
    folder.mkdir()
    return folder


def test_import_repeat_and_edited_game(phone, desktop, capsys, monkeypatch):
    raw = phone.read_bytes()
    monkeypatch.setattr(import_phone, "browse", lambda: str(phone))
    assert import_phone.main(desktop, []) == 0
    output = capsys.readouterr().out
    assert "trusted backup only" in output
    assert "open game is archived" in output
    repeat = import_phone.import_file(desktop, phone)
    assert repeat["skipped"] == 1 and repeat["active"] == 1 and not repeat["ids"]
    path = desktop / ".data" / "ledger.sqlite3"
    with closing(Store(path)) as local:
        assert len(local.listing()) == 1
        archive, game_id = trace_source(local, 1)
        assert archive.read_bytes() == raw
        assert sensor_trace(archive, game_id) == sensor_trace(phone, 1)
        with local.transaction():
            saved = local.get(1)
            saved["notes"] = "Local comment"
            local.save(saved)
    result = import_phone.import_file(desktop, phone)
    assert result["differences"] == [{"id": 1, "categories": ["notes and bookmarks"]}]
    with closing(Store(path)) as local:
        assert local.get(1)["notes"] == "Local comment"
    assert list(archive.parent.iterdir()) == [archive]
    assert phone.read_bytes() == raw


def test_cancel_and_wrong_file_leave_new_install_eligible_for_recovery(
    desktop, monkeypatch, tmp_path
):
    monkeypatch.setattr(import_phone, "browse", lambda: "")
    assert import_phone.main(desktop, []) == 0
    bad = tmp_path / "foreign.sqlite3"
    bad.write_bytes(b"not a ledger" * 100)
    assert import_phone.main(desktop, [str(bad)]) == 1
    for value in ("relative.db", bad.as_uri(), "SELECT 1", str(tmp_path / "wrong.zip")):
        with pytest.raises(ValueError):
            import_phone.import_file(desktop, Path(value))
    assert list(desktop.iterdir()) == []


def test_desktop_lock_active_game_and_source_overlap(phone, desktop):
    path = desktop / ".data" / "ledger.sqlite3"
    with server_lock(path), pytest.raises(ValueError, match="already open"):
        import_phone.import_file(desktop, phone)
    with closing(Store(path)) as local, local.transaction():
        local.insert(new_game(moves=["g1f3"]), live=True)
    with pytest.raises(ValueError, match="open desktop game"):
        import_phone.import_file(desktop, phone)
    with pytest.raises(ValueError, match="outside"):
        import_phone.import_file(desktop, path)
    with closing(Store(path)) as local:
        assert local.active()["moves"] == ["g1f3"]
        assert len(local.listing()) == 1
    assert not (path.parent / "archives").exists()


def test_sidecar_appearing_during_validation_blocks_publication(phone, desktop, monkeypatch):
    receive = transfer.receive

    def interrupted(store, stream, *, before_merge, **kwargs):
        def check():
            Path(str(phone) + "-wal").touch()
            before_merge()

        return receive(store, stream, before_merge=check, **kwargs)

    monkeypatch.setattr(transfer, "receive", interrupted)
    with pytest.raises(ValueError, match="sidecars"):
        import_phone.import_file(desktop, phone)
    assert not (desktop / ".data").exists()


def test_hard_link_is_never_the_source(phone, desktop):
    other = phone.with_name("linked.db")
    try:
        os.link(phone, other)
    except OSError:
        pytest.skip("Hard links unavailable on this temporary volume")
    with pytest.raises(ValueError, match="without links"):
        import_phone.import_file(desktop, other)
    assert not (desktop / ".data").exists()


def test_new_install_cannot_replace_a_ledger_created_during_import(phone, desktop, monkeypatch):
    publish = import_phone.collection._publish_folder

    def launch_before_publish(staging, target):
        with closing(Store(target / "ledger.sqlite3")) as other, other.transaction():
            other.insert(new_game(moves=["a2a4"]))
        publish(staging, target)

    monkeypatch.setattr(import_phone.collection, "_publish_folder", launch_before_publish)
    with pytest.raises(OSError):
        import_phone.import_file(desktop, phone)
    with closing(Store(desktop / ".data" / "ledger.sqlite3")) as local:
        assert local.get(1)["moves"] == ["a2a4"]
        assert len(local.listing()) == 1


def test_isolated_cli_in_a_disposable_copy(phone, desktop):
    root = Path(__file__).resolve().parents[1]
    (desktop / "tools").mkdir()
    script = desktop / "tools" / "import_phone.py"
    shutil.copyfile(root / "tools" / script.name, script)
    (desktop / "dgtledger").mkdir()
    for module in (root / "dgtledger").glob("*.py"):
        shutil.copyfile(module, desktop / "dgtledger" / module.name)
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", script, str(phone)],
        cwd=desktop.parent,
        check=True,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )
    assert "Verified archive saved" in result.stdout
    with closing(Store(desktop / ".data" / "ledger.sqlite3")) as store:
        assert store.get(1)["moves"] == ["e2e4", "c7c5"]
