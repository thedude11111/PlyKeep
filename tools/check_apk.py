"""Read-only, offline PlyKeep APK packaging checks (no SDK or device required).

Checks ELF LOAD alignment everywhere, and ZIP alignment for directly-loaded lib/*.so.
Chaquopy bootstrap-native and nested .imy libraries are extracted before loading, so
their ZIP offsets are immaterial. This does not prove runtime/USB compatibility,
validate Android's binary manifest, signatures, or rule out secrets in arbitrary code.

References:
https://developer.android.com/guide/practices/page-sizes
https://developer.android.com/tools/zipalign
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import struct
import zipfile
from pathlib import Path, PurePosixPath

PAGE = 16384
ABIS = {"arm64-v8a": 183, "x86_64": 62}
MODULES = (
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
REQUIRED = {
    "AndroidManifest.xml",
    "classes.dex",
    "resources.arsc",
    "assets/index.html",
    "assets/mobile.css",
    "assets/mobile.js",
    "assets/engine.js",
    "assets/review.js",
    "assets/stockfish/stockfish-19-lite-single.js",
    "assets/stockfish/stockfish-19-lite-single.wasm",
    "assets/notices/stockfish.txt",
    "assets/notices/python-chess.txt",
    "assets/notices/plykeep.txt",
    "assets/notices/license.txt",
    "assets/notices/android.txt",
    "assets/chaquopy/app.imy",
    "assets/chaquopy/bootstrap.imy",
    "assets/chaquopy/stdlib-common.imy",
    "assets/chaquopy/build.json",
    *{f"assets/pieces/{side}{piece}.svg" for side in "bw" for piece in "KQRBNP"},
}
APP_REQUIRED = {
    "mobile.pyc",
    "chess/__init__.pyc",
    "chess/pgn.pyc",
    *{f"dgtledger/{name}.pyc" for name in MODULES},
}


def elf_loads(data: bytes, abi: str) -> int:
    """Validate a little-endian 64-bit Android ELF, returning its LOAD count."""
    if len(data) < 64 or data[:6] != b"\x7fELF\x02\x01":
        raise ValueError("not a little-endian ELF64")
    if struct.unpack_from("<H", data, 18)[0] != ABIS[abi]:
        raise ValueError(f"ELF machine does not match {abi}")
    offset = struct.unpack_from("<Q", data, 32)[0]
    size, count = struct.unpack_from("<HH", data, 54)
    if size < 56 or not count or offset + size * count > len(data):
        raise ValueError("invalid/truncated ELF program header table")
    loads = 0
    for index in range(count):
        kind, _, fileoff, vaddr, _, filesz, memsz, align = struct.unpack_from(
            "<IIQQQQQQ", data, offset + index * size
        )
        if kind != 1:
            continue
        loads += 1
        if filesz > memsz or fileoff + filesz > len(data):
            raise ValueError("invalid/truncated ELF LOAD segment")
        if align < PAGE or align & (align - 1) or (vaddr - fileoff) % align:
            raise ValueError(f"ELF LOAD {index}: incompatible alignment {align}")
    if not loads:
        raise ValueError("ELF has no LOAD segment")
    return loads


def payload_offset(source, info: zipfile.ZipInfo) -> int:
    source.seek(info.header_offset)
    header = source.read(30)
    if len(header) != 30 or header[:4] != b"PK\x03\x04":
        raise ValueError("invalid ZIP local header")
    name, extra = struct.unpack_from("<HH", header, 26)
    return info.header_offset + 30 + name + extra


def private_asset(name: str, data: bytes) -> str | None:
    """Conservative filename/content checks; public CA certificates are allowed."""
    path = PurePosixPath(name.lower())
    if path.suffix in {
        ".db",
        ".sqlite",
        ".sqlite3",
        ".pgn",
        ".key",
        ".jks",
        ".keystore",
    } or re.search(r"\.(?:db|sqlite|sqlite3)-(?:wal|shm|journal)$", path.name):
        return "personal database/game/key file"
    if any(
        part in {".data", ".git", ".env", "tests", "testdata", "fixtures"} for part in path.parts
    ):
        return "project data/test asset"
    if path.name in {"pairing.json", "identity.json", "id_rsa", "id_ed25519"}:
        return "private identity/pairing file"
    if path.suffix == ".apk":
        return "nested APK/test package"
    if data.startswith(b"SQLite format 3\x00"):
        return "SQLite database content"
    if re.search(rb"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----", data):
        return "private key content"
    return None


def inspect_apk(path: Path, required_abis=("arm64-v8a", "x86_64")) -> dict:
    """Return a JSON-safe report; never extract or modify the archive."""
    errors = []
    native = []
    seen_abis = set()
    archives = 0

    def scan(archive, source, label="", inherited_abi=None, depth=0):
        nonlocal archives
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if len(names) != len(set(names)):
            errors.append(label + "duplicate ZIP entry names")
        for info in infos:
            if info.is_dir():
                continue
            name = info.filename
            display = label + name
            if not info.file_size and (
                name in REQUIRED or (label == "assets/chaquopy/app.imy!" and name in APP_REQUIRED)
            ):
                errors.append(display + ": empty essential asset")
            if name.startswith("/") or ".." in PurePosixPath(name).parts or "\\" in name:
                errors.append(display + ": unsafe archive path")
            data = archive.read(info)
            reason = private_asset(name, data)
            if reason:
                errors.append(display + ": " + reason)
            abi = next((value for value in ABIS if value in name), inherited_abi)
            if name.endswith(".so"):
                if abi not in ABIS:
                    errors.append(display + ": cannot identify supported native ABI")
                    continue
                seen_abis.add(abi)
                direct = not label and name.startswith(f"lib/{abi}/")
                entry = {"path": display, "abi": abi, "direct": direct}
                try:
                    entry["loads"] = elf_loads(data, abi)
                    if direct and info.compress_type == zipfile.ZIP_STORED:
                        entry["zip_offset"] = payload_offset(source, info)
                        if entry["zip_offset"] % PAGE:
                            raise ValueError("uncompressed native ZIP offset is not 16 KiB aligned")
                except ValueError as exc:
                    errors.append(display + ": " + str(exc))
                native.append(entry)
            if name.endswith((".imy", ".zip")):
                if depth >= 3:
                    errors.append(display + ": nested archive depth exceeds inspection limit")
                    continue
                try:
                    nested_source = io.BytesIO(data)
                    with zipfile.ZipFile(nested_source) as nested:
                        archives += 1
                        if name == "assets/chaquopy/app.imy":
                            for missing in sorted(APP_REQUIRED - set(nested.namelist())):
                                errors.append(display + ": missing " + missing)
                        scan(nested, nested_source, display + "!", abi, depth + 1)
                except zipfile.BadZipFile:
                    errors.append(display + ": invalid nested ZIP archive")

    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
        source.seek(0)
        try:
            with zipfile.ZipFile(source) as archive:
                names = set(archive.namelist())
                required = (
                    REQUIRED
                    | {f"lib/{abi}/libpython3.13.so" for abi in required_abis}
                    | {f"assets/chaquopy/stdlib-{abi}.imy" for abi in required_abis}
                )
                for missing in sorted(required - names):
                    errors.append("missing " + missing)
                scan(archive, source)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
            errors.append("unreadable APK: " + str(exc))
    for abi in required_abis:
        if abi not in seen_abis:
            errors.append("no native libraries checked for " + abi)
    return {
        "apk": str(path),
        "sha256": digest,
        "ok": not errors,
        "errors": errors,
        "native_libraries": native,
        "nested_archives": archives,
        "limitations": "Static packaging only; no signature, manifest semantics, runtime, "
        "USB or exhaustive secret detection verification.",
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("--phone-only", action="store_true", help="Require arm64 only.")
    args = parser.parse_args(argv)
    try:
        report = inspect_apk(args.apk, ("arm64-v8a",) if args.phone_only else tuple(ABIS))
    except OSError as exc:
        parser.exit(2, f"Cannot read APK: {exc}\n")
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
