"""Add the optional local Stockfish 19 engine without changing Python packages."""

import argparse
import ctypes
import hashlib
import http.client
import os
import stat
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

NAME = "stockfish-windows-x86-64-universal"
URL = f"https://github.com/official-stockfish/Stockfish/releases/download/sf_19/{NAME}.zip"
# https://github.com/official-stockfish/Stockfish/releases/expanded_assets/sf_19
ZIP_SHA256 = "3c8bf1f9ea66a09350a40df4f632288285ac206d99f33ab5842c408fc30b48a7"
# Measured inside that exact verified upstream ZIP.
ZIP_BYTES = 81_431_614
EXPECTED = {
    NAME + ".exe": "45bc8e4969147db9c2eb533810637994619bff0eacc81ccfd9854394901bcbd0",
    "Copying.txt": "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986",
}


def verify(directory):
    for name, digest in EXPECTED.items():
        path = directory / name
        if path.is_file():
            with path.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() == digest:
                    continue
        raise ValueError(f"Unexpected or missing {path}. No existing files will be replaced.")


def local_zip(text):
    text = text.strip()
    if len(text) >= 2 and text[0] in "\"'" and text[0] == text[-1]:
        text = text[1:-1]
    archive = Path(text).absolute()
    # Accept local drives and removable media. Reject UNC and mapped network paths.
    if not archive.drive.endswith(":") or ctypes.windll.kernel32.GetDriveTypeW(
        archive.anchor
    ) not in {2, 3, 5, 6}:
        raise ValueError("Copy the Stockfish ZIP to a local drive first.")
    if not archive.is_file():
        raise ValueError("Check the path to the original Stockfish ZIP on this PC.")
    return archive


def download(archive):
    print("Downloading the official Stockfish 19 Windows x64 release...", flush=True)
    with urllib.request.urlopen(URL, timeout=120) as response, archive.open("xb") as f:
        while chunk := response.read(1024 * 1024):
            if f.tell() + len(chunk) > ZIP_BYTES:
                raise ValueError("Unexpected Stockfish download size. No engine installed.")
            f.write(chunk)


def install(root, archive, fetch):
    engine = root / ".local" / "engine"
    target = engine / "stockfish"
    for folder in (engine.parent, engine, target):
        if (
            os.path.lexists(folder)
            and folder.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"Use a local folder without links for {folder}.")
    if os.path.lexists(target):
        verify(target)
        print("Stockfish 19 and its license are already verified.")
        return
    if archive is None and not fetch:
        print(f"Paste the local path to {NAME}.zip")
        print("or type DOWNLOAD for the official Stockfish 19 release from GitHub (about 81 MB).")
        choice = input("ZIP path or DOWNLOAD (press Enter to cancel): ").strip()
        if not choice:
            print("Cancelled. No engine installed.")
            return
        if choice != "DOWNLOAD":
            archive = choice
    source = local_zip(archive) if archive is not None else None
    engine.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix="install-", dir=engine) as tmp:
        stage = Path(tmp)
        if source is None:
            source = stage / "stockfish.zip"
            download(source)
        with source.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != ZIP_SHA256:
                raise ValueError("Stockfish ZIP failed SHA-256 verification. No engine installed.")
            f.seek(0)
            with zipfile.ZipFile(f) as package:
                package.extractall(stage)  # Keep the license, authors and source code.
        verify(stage / "stockfish")
        (stage / "stockfish").rename(target)  # Windows refuses to replace an existing folder.
    print("Installed verified Stockfish 19 for post-game analysis.")
    print("If PlyKeep is running, restart it after play to enable analysis.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--archive", help="Local path to the official ZIP")
    source.add_argument("--download", action="store_true", help="Download the official release")
    args = parser.parse_args()
    arch = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE")
    if os.name != "nt" or arch != "AMD64":
        raise SystemExit("The optional Stockfish package requires x64 Windows.")
    try:
        install(Path(__file__).resolve().parents[1], args.archive, args.download)
    except (EOFError, KeyboardInterrupt):
        sys.exit("Cancelled.")
    except (OSError, ValueError, http.client.HTTPException, zipfile.BadZipFile) as exc:
        sys.exit(f"Stockfish setup stopped. {exc}")


if __name__ == "__main__":
    main()
