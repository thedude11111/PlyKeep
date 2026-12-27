"""Measure local Pi history without reading file contents or slowing board polling."""

import hashlib
import os
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dgtledger import backup, transfer
from dgtledger.runtime import Runtime
from dgtledger.store import Store
from dgtledger.web import create_app

ROUTE = "/api/archive-space"
NAME = "bridge-" + "a" * 64 + ".sqlite3"


@pytest.fixture
def desktop(tmp_path):
    with closing(Store(tmp_path / "desktop" / "games.db")) as store:
        runtime = Runtime(store)
        with TestClient(create_app(runtime), base_url="http://localhost") as client:
            yield client, runtime, store.path.parent / "archives"


def test_counts_published_snapshots_once_without_opening_them(desktop, tmp_path, monkeypatch):
    client, runtime, folder = desktop
    assert client.get(ROUTE).json() == {"archives": 0, "bytes": 0}
    assert not folder.exists()
    folder.mkdir()
    assert client.get(ROUTE).json() == {"archives": 0, "bytes": 0}
    with closing(Store(tmp_path / "pi.db")) as pi:

        def download(port, path):
            backup.snapshot(pi.path, path)
            return hashlib.sha256(path.read_bytes()).hexdigest()

        monkeypatch.setattr(transfer, "_download", download)
        first = transfer.pull(runtime.store)["archive"]
        assert transfer.pull(runtime.store)["archive"] == first
        with pi.transaction():
            pi.chunk(b"synthetic", None, 0)
        second = transfer.pull(runtime.store)["archive"]
        assert second != first

    expected = (folder / first).stat().st_size + (folder / second).stat().st_size
    (folder / ".pull-new").mkdir()
    (folder / ".pull-new" / NAME).write_bytes(b"pending")
    for other in ("private.sqlite3", NAME + "-wal", NAME.upper(), "bridge-abc.sqlite3"):
        (folder / other).write_bytes(b"unrelated")
    monkeypatch.setattr(Path, "open", lambda *_a, **_kw: pytest.fail("Opened a file"))
    response = client.get(ROUTE)
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"archives": 2, "bytes": expected}


def test_poll_and_fixed_recorder_never_scan_archives(desktop, monkeypatch):
    client, runtime, folder = desktop
    folder.mkdir()
    monkeypatch.setattr(Path, "iterdir", lambda _: pytest.fail("Unexpected directory scan"))
    assert client.get("/api/state").is_success
    monkeypatch.setattr(runtime, "fixed_device", "fixture")
    response = client.get(ROUTE)
    assert response.status_code == 400
    assert response.json()["detail"] == "Check saved recorder snapshots on the desktop recorder."


@pytest.mark.parametrize("kind", ["folder", "entry", "hardlink"])
def test_reject_linked_archives_before_traversal(desktop, tmp_path, monkeypatch, kind):
    client, _, folder = desktop
    private = tmp_path / "outside"
    private.mkdir()
    (private / NAME).write_bytes(b"outside")
    link = folder
    if kind != "folder":
        folder.mkdir()
        link = folder / NAME
    else:
        monkeypatch.setattr(Path, "iterdir", lambda _: pytest.fail("Traversed a linked folder"))
    if kind == "hardlink":
        link.hardlink_to(private / NAME)
    elif os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(private), str(link))
    else:
        link.symlink_to(private if kind == "folder" else private / NAME)
    response = client.get(ROUTE)
    assert response.status_code == 400
    if kind == "hardlink":
        assert response.json()["detail"] == (
            "Expected a single regular file for each recorder snapshot."
        )
    assert "outside" not in response.text and "bytes" not in response.json()


def test_unreadable_directory_gives_no_partial_count_or_private_paths(desktop, monkeypatch):
    client, _, folder = desktop
    folder.mkdir()
    (folder / NAME).write_bytes(b"one")

    def interrupted(path):
        yield path / NAME
        raise PermissionError("private pathname")

    monkeypatch.setattr(Path, "iterdir", interrupted)
    response = client.get(ROUTE)
    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Cannot measure recorder snapshots. Check the archives folder and retry."
    )
    assert "private pathname" not in response.text and "bytes" not in response.json()
