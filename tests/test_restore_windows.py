"""Exercise Windows prompts with a private, temporary copy of a generated backup."""

import io
import os
import sys
from contextlib import closing

import pytest

from dgtledger import backup, collection
from dgtledger.library import import_pgn
from dgtledger.store import Store

if os.name != "nt":
    pytest.skip("Only the Windows kits include the recovery shortcut", allow_module_level=True)

from tools.restore_windows import main


@pytest.fixture
def game_zip(tmp_path):
    path = tmp_path / "Zoë & DGT ! (01) # مكتبة.zip"
    with closing(Store(tmp_path / "original" / "games.db")) as store:
        import_pgn(store, "1. e4 e5 2. Nf3 Nc6 *")
        receipt = collection.bundle(store, path)
    return path, receipt["sha256"]


def test_pasted_path_and_saved_digest(game_zip, tmp_path, monkeypatch, capsys):
    source, digest = game_zip
    original = source.read_bytes()
    monkeypatch.setattr(sys, "stdin", io.StringIO(f'  "{source}"  \n{digest.upper()} \n'))
    assert main(tmp_path) == 0
    assert "Games 1" in capsys.readouterr().out
    restored = tmp_path / ".data" / "ledger.sqlite3"
    assert backup.verify(restored)["games"] == 1
    assert source.read_bytes() == original

    # Even a second valid backup must never replace the existing collection.
    saved = restored.read_bytes()
    again = io.StringIO(f"{source}\n{digest}\n")
    monkeypatch.setattr(sys, "stdin", again)
    assert main(tmp_path) == 1
    assert "already contains .data" in capsys.readouterr().out
    assert again.tell() == 0 and restored.read_bytes() == saved


def test_missing_or_wrong_receipt_never_restores(game_zip, tmp_path, monkeypatch):
    source, digest = game_zip
    original = source.read_bytes()
    for wrong in ("", digest[:12], "f" * 64):
        monkeypatch.setattr(sys, "stdin", io.StringIO(f"'{source}'\n{wrong}\n"))
        assert main(tmp_path) == 1
        assert not (tmp_path / ".data").exists()
        assert source.read_bytes() == original
