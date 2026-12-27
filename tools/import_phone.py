"""Import a trusted Android backup into this Windows installation of PlyKeep."""

import argparse
import ctypes
import hashlib
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

if __name__ == "__main__":
    # The isolated Python launcher excludes the script directory and user site.
    sys.path.insert(0, str(Path(__file__).absolute().parent.parent))

from dgtledger import backup, collection, transfer
from dgtledger.__main__ import server_lock
from dgtledger.store import Store
from dgtledger.trace_source import _unlinked


def browse():
    """The embedded Python kit has no Tk. Keep all user data out of the command."""
    if os.name != "nt":
        raise ValueError("Supply the full path to your phone backup.")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$pick = [System.Windows.Forms.OpenFileDialog]::new()
try {
    $pick.Title = 'Import phone games - trusted backup only'
    $pick.Filter = 'PlyKeep backup (*.sqlite3, *.sqlite, *.db)|*.sqlite3;*.sqlite;*.db'
    $pick.DereferenceLinks = $false
    if ($pick.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        [Console]::Write($pick.FileName)
    }
} finally { $pick.Dispose() }
"""
    result = subprocess.run(
        [powershell, "-NoProfile", "-NoLogo", "-STA", "-NonInteractive", "-Command", script],
        capture_output=True,
        check=False,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise ValueError("Windows could not open the backup picker. Pass the file path instead.")
    return result.stdout.decode("utf-8-sig")


def _local(path):
    if (
        not path.is_absolute()
        or path.anchor.startswith("//")
        or any(":" in part for part in path.parts[1:])
    ):
        raise ValueError("Use the full local path to the phone backup.")
    if os.name == "nt" and (
        len(path.drive) != 2
        or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in {2, 3, 5, 6}
    ):
        raise ValueError("Use a local drive for the phone backup and desktop ledger.")


def _snapshot(path):
    info = _unlinked(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Choose a regular phone backup file without links.")
    if not 512 <= info.st_size <= transfer._MAX_BYTES:
        raise ValueError("Choose a complete phone backup up to 2 GiB.")
    if any(os.path.lexists(item) for item in backup._paths(path) if item != path):
        raise ValueError("Choose an exported backup with no SQLite sidecars.")
    return info


def import_file(root: Path, source: Path) -> dict:
    """Archive the exact export, then merge finished games under the desktop lock."""
    _local(root)
    _local(source)
    if source.suffix.lower() not in {".sqlite3", ".sqlite", ".db"}:
        raise ValueError("Select the Android SQLite export. Import PGN separately in Games.")
    collection._directory(root)
    collection._directory(source.parent)
    target = root.resolve() / ".data"
    source = source.parent.resolve() / source.name  # Reject links before following the final name.
    if source.is_relative_to(target):
        raise ValueError("Choose the phone export outside this PC's .data folder.")
    before = _snapshot(source)

    def unchanged():
        after = _snapshot(source)
        if (
            not os.path.samestat(before, after)
            or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
        ):
            raise ValueError("The phone file changed during import. Copy it again.")

    def merge(folder):
        path = folder / "ledger.sqlite3"
        for item in (*backup._paths(path), folder / "ledger.sqlite3.lock"):
            if os.path.lexists(item):
                info = _unlinked(item)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("The desktop ledger requires regular files without links.")
        with server_lock(path), closing(Store(path)) as store:
            if store.active() or store.setting("opening") or store.setting("draft"):
                raise ValueError("Finish the open desktop game before importing phone games.")
            with source.open("rb") as stream:
                if not os.path.samestat(before, os.fstat(stream.fileno())):
                    raise ValueError("The selected file changed before import.")
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                stream.seek(0)
                return transfer.receive(
                    store, stream, size=before.st_size, digest=digest, before_merge=unchanged
                )

    if os.path.lexists(target):
        collection._directory(target)
        return merge(target)

    # A failed first import must leave the new kit eligible for full ZIP recovery.
    with tempfile.TemporaryDirectory(prefix=".phone-", dir=target.parent) as directory:
        staging = Path(directory) / "library"
        receipt = merge(staging)
        collection._publish_folder(staging, target)
        collection._sync_directory(target.parent)
        return receipt


def main(root: Path, argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", nargs="?", help="Full local path to the Android SQLite export")
    args = parser.parse_args(argv)
    print("Import phone games - trusted backup only")
    print("Close PlyKeep on this PC first. Select your own Android export.", flush=True)
    try:
        name = args.backup if args.backup is not None else browse()
        if not name:
            print("Import cancelled.")
            return 0
        print("Checking the backup and importing finished games...", flush=True)
        receipt = import_file(root, Path(name))
    except KeyboardInterrupt:
        print("\nImport interrupted. Keep your phone backup and check Games before retrying.")
        return 1
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"Import stopped. {exc}")
        print("Keep the phone backup. Stop the desktop recorder before retrying.")
        return 1

    print(f"Verified archive saved in .data\\archives\\{receipt['archive']}")
    print(f"Games added    {receipt['imported']}    Skipped    {receipt['skipped']}")
    if receipt["conflicts"]:
        print(f"Different copies    {receipt['conflicts']}. Your desktop edits are unchanged.")
        for item in receipt["differences"][:12]:
            print(f"  Game #{item['id']}    {', '.join(item['categories'])}")
    if receipt["active"]:
        print("An open game is archived. Finish it on the phone and export again to add it.")
    if receipt.get("capacity_warning"):
        print(receipt["capacity_warning"])
    print("Open PlyKeep and choose Games. Keep your phone backup.")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(__file__).absolute().parent.parent))
