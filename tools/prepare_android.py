"""Prepare pinned offline mobile sources, artwork, Stockfish and serial driver for Gradle."""

from __future__ import annotations

import argparse
import io
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

if __package__:
    from . import pi_pack
else:
    import pi_pack

ROOT = pi_pack.ROOT
OUT = ROOT / "android" / "generated"
DRIVER = "usb-serial-for-android-3.12.0.aar"
USB = "61221d698f71d2e4ac182e7b55ffeee17a01426ebb92e6e3c407b7c6df90f279"
CHESS = "cf5670ae4937af696ed0a32a43bc48f319f5769694a13c9b8655807a51d4a145"
# Member SHA-256 values independently verified against the official npm tarball:
# https://registry.npmjs.org/stockfish/-/stockfish-19.0.2.tgz
# sha512-07S8KS41u7LbhlI3cgdl//zeJtBk9/ul3Q2FId9gWXNRXCoNn3D+iURp8DxYDEZtXhrx8lk6MeZR/jg46/eKIA==
STOCKFISH = {
    "stockfish-19-lite-single.js": (
        "2ecba87750dc4dbd47085c1975610980f0cedba87ebab2e47a91f43ba5c3404c",
        28360,
    ),
    "stockfish-19-lite-single.wasm": (
        "ee4f115bdb2d32cadf96cada104a05b5ec257d7ad6f57582190b49bc71f096de",
        1845971,
    ),
}
STOCKFISH_LICENSE = "0b383d5a63da644f628d99c33976ea6487ed89aaa59f0b3257992deac1171e6b"
STOCKFISH_RELEASE = "https://github.com/nmrugg/stockfish.js/releases/download/v19.0.2/"
STOCKFISH_NOTICE = b"""Stockfish.js 19.0.2, Lite single-thread WebAssembly (unmodified).
Stockfish.js 19 (c) 2026, Chess.com, LLC. License: GPLv3.
Based on Stockfish (c) T. Romstad, M. Costalba, J. Kiiski, G. Linscott
and other contributors. https://github.com/official-stockfish/Stockfish
Nets by Chris Bao (sscg13):
https://tests.stockfishchess.org/nns?network_name=nn-61e7af4bb97d

Corresponding source, build scripts and credits for this exact release:
https://github.com/nmrugg/stockfish.js/tree/v19.0.2
https://github.com/nmrugg/stockfish.js/archive/refs/tags/v19.0.2.tar.gz
https://github.com/nmrugg/stockfish.js/blob/v19.0.2/AUTHORS
Upstream binaries: https://github.com/nmrugg/stockfish.js/releases/tag/v19.0.2
Official npm package: https://www.npmjs.com/package/stockfish/v/19.0.2
There is no warranty. The full upstream GNU GPL version 3 follows.

"""
CAPTURE = (
    "__init__",
    "analysis",
    "backup",
    "clock",
    "drafts",
    "gestures",
    "notation",
    "notes",
    "options",
    "protocol",
    "reconcile",
    "recorder",
    "setup_board",
    "store",
)


def pinned_file(path, url, digest, size, fetch):
    """Verify before writing; an existing corrupt cache is never silently replaced."""
    if path.is_file():
        if path.stat().st_size != size:
            raise ValueError(f"Unexpected Stockfish size: {path.name}")
        raw = path.read_bytes()
    elif fetch:
        with urllib.request.urlopen(url, timeout=60) as response:
            raw = response.read(size + 1)
    else:
        raise ValueError(f"Missing {path.name}. Use --fetch to get pinned Stockfish components.")
    if len(raw) != size or pi_pack.sha(raw) != digest:
        raise ValueError(f"Unexpected Stockfish digest: {path.name}")
    if not path.exists():
        with path.open("xb") as output:
            output.write(raw)
    return raw


def stockfish(fetch=False):
    """Fetch only two small official release members and the npm license, never npm scripts."""
    folder = OUT / "assets" / "stockfish"
    notices = OUT / "assets" / "notices"
    folder.mkdir(parents=True, exist_ok=True)
    notices.mkdir(parents=True, exist_ok=True)
    for name, (digest, size) in STOCKFISH.items():
        pinned_file(folder / name, STOCKFISH_RELEASE + name, digest, size, fetch)
    license_text = pinned_file(
        folder / "Copying.txt",
        "https://unpkg.com/stockfish@19.0.2/Copying.txt",
        STOCKFISH_LICENSE,
        35821,
        fetch,
    )
    (notices / "stockfish.txt").write_bytes(STOCKFISH_NOTICE + license_text)


def serial(fetch):
    path = OUT / DRIVER
    if path.is_file():
        raw = path.read_bytes()
    elif fetch:
        url = "https://jitpack.io/com/github/mik3y/usb-serial-for-android/3.12.0/" + DRIVER
        with urllib.request.urlopen(url, timeout=60) as response:
            raw = response.read(1024 * 1024)
    else:
        raise ValueError("Use --fetch to get the pinned Android serial driver.")
    if pi_pack.sha(raw) != USB:
        raise ValueError("Unexpected USB library digest. Check the dependency before building.")
    if not path.exists():
        with path.open("xb") as output:
            output.write(raw)


def prepare(fetch=False):
    pure = OUT / "python"
    pieces = OUT / "assets" / "pieces"
    notices = OUT / "assets" / "notices"
    for folder in (pure / "dgtledger", pieces, notices):
        folder.mkdir(parents=True, exist_ok=True)
    serial(fetch)
    stockfish(fetch)
    for src, dest in (
        ("LICENSE", "license.txt"),
        ("NOTICE", "plykeep.txt"),
        ("deploy/notices/android.txt", "android.txt"),
    ):
        shutil.copyfile(ROOT / src, notices / dest)
    wheel = pi_pack.get_wheel(
        "chess==1.11.2", CHESS, pi_pack.CHESS, ROOT / ".local" / "pi-wheels", fetch
    )
    expected = set()
    with zipfile.ZipFile(io.BytesIO(wheel)) as source:
        for name in source.namelist():
            if name.endswith("/LICENSE.txt"):
                (notices / "python-chess.txt").write_bytes(source.read(name))
            if name.startswith("chess/") and name.endswith(".py"):
                expected.add(name)
                source.extract(name, pure)
    for name in CAPTURE:
        dest = f"dgtledger/{name}.py"
        shutil.copyfile(ROOT / dest, pure / dest)
        expected.add(dest)
    if {
        path.relative_to(pure).as_posix() for path in pure.rglob("*") if path.is_file()
    } != expected:
        raise ValueError("Unexpected extra files in generated Android Python sources.")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(pure))
    import chess.svg

    if Path(chess.svg.__file__).resolve().parent != pure / "chess":
        raise ValueError("The board artwork must be rendered from the pinned wheel.")
    for symbol in "prnbkqPRNBKQ":
        code = ("w" if symbol.isupper() else "b") + symbol.upper()
        svg = chess.svg.piece(chess.Piece.from_symbol(symbol), size=120)
        (pieces / f"{code}.svg").write_text(svg, encoding="utf-8")
    print(
        "Verified chess, 12 local pieces, Stockfish, serial driver and recorder/analysis sources."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Download missing pinned components.")
    prepare(parser.parse_args().fetch)
