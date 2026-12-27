"""Recovery consistency checks using disposable, locally generated game backups."""

import hashlib
import os
import zipfile
from contextlib import closing

import pytest

from dgtledger import collection
from dgtledger.store import Store, new_game


def _backups(tmp_path):
    paths = []
    for index, move in enumerate(("e2e4", "d2d4")):
        path = tmp_path / f"practice-{index}.zip"
        with closing(Store(tmp_path / f"practice-{index}" / "ledger.sqlite3")) as store:
            with store.transaction():
                store.insert(new_game(moves=[move]))
            collection.bundle(store, path)
        paths.append(path)
    # Timestamp-preserving copies can also preserve size. ZIP comments let this
    # fixture give two genuine application backups exactly the same byte count.
    size = max(path.stat().st_size for path in paths) + 128
    for path in paths:
        with zipfile.ZipFile(path, "a") as saved:
            saved.comment = b" " * (size - path.stat().st_size)
    return paths


@pytest.mark.parametrize("when", ["before extraction", "after extraction"])
def test_timestamp_preserving_copy_during_recovery_is_rejected(tmp_path, monkeypatch, when):
    first, second = _backups(tmp_path)
    original, replacement = first.read_bytes(), second.read_bytes()
    assert len(original) == len(replacement) and original != replacement
    selected = tmp_path / "selected.zip"
    selected.write_bytes(original)
    before = selected.stat()
    digest = hashlib.sha256(original).hexdigest()

    def copy_over_selected():
        # Model a copy that overwrites the existing file and restores its mtime,
        # rather than replacing the directory entry with a different inode.
        with selected.open("r+b") as stream:
            stream.write(replacement)
            stream.truncate()
        os.utime(selected, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert os.path.samestat(before, selected.stat())
        assert selected.stat().st_mtime_ns == before.st_mtime_ns

    with monkeypatch.context() as changes:
        if when == "before extraction":
            file_digest = hashlib.file_digest
            copied = False

            def replace_after_digest(stream, algorithm):
                nonlocal copied
                result = file_digest(stream, algorithm)
                if not copied and stream.name == str(selected):
                    copied = True
                    copy_over_selected()
                return result

            changes.setattr(hashlib, "file_digest", replace_after_digest)
        else:
            validate = collection._validate_restore

            def replace_after_validation(root):
                result = validate(root)
                copy_over_selected()
                return result

            changes.setattr(collection, "_validate_restore", replace_after_validation)

        with pytest.raises(ValueError, match="changed during recovery"):
            collection.recover(selected, tmp_path / "rejected", sha256=digest)

    assert not (tmp_path / "rejected").exists()
    assert not list(tmp_path.glob(".recover-*"))
    assert first.read_bytes() == original and second.read_bytes() == replacement
    assert selected.read_bytes() == replacement

    # A fresh attempt with the replacement's own checksum remains usable.
    target = tmp_path / "recovered"
    receipt = collection.recover(
        selected, target, sha256=hashlib.sha256(replacement).hexdigest()
    )
    assert receipt["games"] == 1
    with closing(Store(target / "ledger.sqlite3")) as restored:
        assert restored.get(1)["moves"] == ["d2d4"]
