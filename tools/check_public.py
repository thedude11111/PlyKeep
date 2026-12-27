"""Offline privacy preflight: python -B tools/check_public.py CHECKOUT_OR_PACKAGE.

Read-only, standard-library checks for accidental local data in a public checkout,
ZIP/APK/wheel/IMY or tar package, including nested packages. No extraction, network,
imports from the target, Git history scan or automatic changes. A checkout's root
.git entry is ignored; packaged Git metadata is a finding.

Findings are review candidates, not proof of private data: synthetic games and
upstream examples can need manual review. No arbitrary name, UUID, IP or email
blacklist is used. Names, matched bytes and exception messages never enter reports.
Locations use zero-based member indices (archive order; sorted directory children),
so even filenames cannot leak personal data through the report.

Not exhaustive: does not decode images/QRs, encrypted or unsupported packages,
arbitrary encodings, binary formats, obfuscated secrets or personal prose. Home-path
checks target Windows/macOS user directories and Linux personal document/config
directories, avoiding generic upstream /home build/container paths. Public CA
certificates, source tests, licence notices and ordinary identifiers are allowed.
Heuristic home-path and game-name/content checks exclude the existing dependency
layouts (wheels/, runtime/vendor/, Chaquopy's non-app runtime packages and the
hash-pinned chess/Stockfish companion sources). upstream_files counts this scope explicitly;
database headers, private key and pairing content, unsafe paths and resource
limits are still checked everywhere. A single link from examples to the source
directory in the verified Stockfish archive is counted and never followed.
This is not a dependency privacy audit.
Use --include-upstream for an unscoped manual review, expecting upstream examples
and build paths to be reported as candidates too.
Bounds/unreadable inputs fail closed with complete=false. Use alongside check_apk,
release manifest/signature checks and a human review; passing is not publication
approval. Never run this against a private installation just to prepare a report.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import lzma
import re
import stat
import tarfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath

if __package__:
    from .third_party_sources import CHESS, ENGINE, SOURCES
else:
    from third_party_sources import CHESS, ENGINE, SOURCES

ZIP_SUFFIXES = (".zip", ".apk", ".whl", ".imy", ".jar")
TAR_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")
PRIVATE_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".pgn", ".key", ".jks", ".keystore"}
PRIVATE_NAMES = {
    "pairing.json",
    "identity.json",
    "id_rsa",
    "id_ed25519",
    ".env",
    "local.properties",
}
PRIVATE_DIRS = {
    ".data",
    ".git",
    ".ssh",
    ".venv",
    ".local",
    ".gradle",
    "__pycache__",
    ".ruff_cache",
    ".pytest_cache",
}
HOME_PATH = re.compile(
    rb"(?:[A-Za-z]:[\\/]+Users[\\/]+[^\s\\/\x00\"'<>]+[\\/]"
    rb"|/"
    rb"Users/[^\s/\x00\"'<>]+/"
    rb"|/home/[^\s/\x00\"'<>]+/(?:Documents|Desktop|Downloads|\.ssh|\.config)/)",
    re.IGNORECASE,
)
PRIVATE_KEY = re.compile(rb"(?m)^-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----\r?\n")
PAIR_CODE = re.compile(rb"dgt-ledger/1\|[^|\s]{1,64}\|8767\|[a-f0-9]{64}\|[a-f0-9]{64}")


class LimitReached(Exception):
    pass


def inspect_public(
    target: Path,
    *,
    max_file_bytes: int = 128 * 1024 * 1024,
    max_total_bytes: int = 1024 * 1024 * 1024,
    max_members: int = 100_000,
    max_depth: int = 6,
    include_upstream: bool = False,
) -> dict:
    """Inspect one public input without following links or revealing input values.

    Total bytes include both containers and their expanded members. Limits are
    deliberately finite; exceeding one requires review, never a silent skip.
    """
    report = {
        "ok": False,
        "complete": True,
        "files": 0,
        "upstream_files": 0,
        "archives": 0,
        "verified_links": 0,
        "scope": "all content"
        if include_upstream
        else "PlyKeep content; reduced upstream heuristics",
        "findings": [],
    }
    total = 0
    members = 0

    def flag(location, reason, *, incomplete=False):
        report["findings"].append({"location": location, "reason": reason})
        if incomplete:
            report["complete"] = False

    def count(location):
        nonlocal members
        members += 1
        if members > max_members:
            flag(location, "member count limit exceeded", incomplete=True)
            raise LimitReached

    def read(stream, size, location):
        nonlocal total
        if size > max_file_bytes or total + size > max_total_bytes:
            flag(location, "expanded byte limit exceeded", incomplete=True)
            raise LimitReached
        data = stream.read(min(max_file_bytes, max_total_bytes - total) + 1)
        total += len(data)
        if len(data) > max_file_bytes or total > max_total_bytes:
            flag(location, "expanded byte limit exceeded", incomplete=True)
            raise LimitReached
        return data

    def upstream(name):
        """Only the public kit's explicit dependency boundaries, never personal values."""
        path = name.replace("\\", "/").casefold()
        parts = PurePosixPath(path).parts
        return (
            "wheels" in parts
            or "runtime/vendor/" in path
            or (
                "assets/chaquopy/" in path
                and PurePosixPath(path).name.startswith(("stdlib-", "bootstrap", "requirements-"))
            )
        )

    def check_name(name, location, *, first_party=True):
        normalized = name.replace("\\", "/")
        path = PurePosixPath(normalized.casefold())
        if normalized.startswith("/") or ".." in path.parts or re.match(r"^[a-zA-Z]:", normalized):
            flag(location, "absolute or traversing member path")
        if (
            (path.suffix in PRIVATE_SUFFIXES and (first_party or path.suffix != ".pgn"))
            or path.name in PRIVATE_NAMES
            or path.name.startswith(".env.")
            or path.name.endswith(".phone.identity")
            or re.search(r"\.(?:db|sqlite|sqlite3)-(?:wal|shm|journal)$", path.name)
            or PRIVATE_DIRS.intersection(path.parts)
        ):
            flag(location, "local game, database, identity, key or working data name")
        if first_party and HOME_PATH.search(normalized.encode("utf-8", errors="replace")):
            flag(location, "machine user path in member name")

    def payload(name, data, location, depth, *, first_party=True):
        report["files"] += 1
        source = PurePosixPath(name.replace("\\", "/")).name
        verified = False
        if source in (CHESS, ENGINE):
            _, digest, size = SOURCES[source]
            verified = len(data) == size and hashlib.sha256(data).hexdigest() == digest
            if verified:
                first_party = include_upstream
            else:
                first_party = True
                flag(location, "dependency source does not match published checksum")
        if not first_party:
            report["upstream_files"] += 1
        if data.startswith(b"SQLite format 3\x00"):
            flag(location, "SQLite database content")
        if (
            first_party
            and data.lstrip().startswith(b"[Event ")
            and all(
                re.search(rb"(?m)^\[" + tag + rb'\s+"', data)
                for tag in (b"White", b"Black", b"Result")
            )
        ):
            flag(location, "PGN game content")
        if PRIVATE_KEY.search(data):
            flag(location, "private key content")
        # Also find UTF-16 ASCII paths without interpreting arbitrary binary data.
        if first_party and (HOME_PATH.search(data) or HOME_PATH.search(data.replace(b"\x00", b""))):
            flag(location, "machine user path in content")
        if PAIR_CODE.search(data):
            flag(location, "saved pairing code content")
        if data.lstrip().startswith(b"{"):
            try:
                obj = json.loads(data)
            except (ValueError, UnicodeError, RecursionError):
                obj = None
            if isinstance(obj, dict) and {"certificate", "key", "password", "token"} <= obj.keys():
                flag(location, "saved receiver identity record")
            if (
                isinstance(obj, dict)
                and {"uid", "white", "black", "moves", "started"} <= obj.keys()
            ):
                flag(location, "saved game record with player and game identifiers")
        lower = name.casefold()
        kind = None
        if lower.endswith(ZIP_SUFFIXES) or data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            kind = "zip"
        elif (
            lower.endswith(TAR_SUFFIXES)
            or data[257:262] == b"ustar"
            or data.startswith((b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00"))
        ):
            kind = "tar"
        elif lower.endswith((".7z", ".rar", ".gz", ".bz2", ".xz")) or data.startswith(
            (b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")
        ):
            flag(location, "unsupported package format", incomplete=True)
        if kind is None:
            return
        if depth >= max_depth:
            flag(location, "nested package depth limit exceeded", incomplete=True)
            return
        report["archives"] += 1
        try:
            if kind == "zip":
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    for index, info in enumerate(archive.infolist()):
                        child = f"{location}/{index}"
                        count(child)
                        own = first_party and (include_upstream or not upstream(info.filename))
                        check_name(info.filename, child, first_party=own)
                        mode = info.external_attr >> 16
                        if stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}:
                            flag(child, "link or special member not inspected", incomplete=True)
                        elif info.flag_bits & 1:
                            flag(child, "encrypted member not inspected", incomplete=True)
                        elif not info.is_dir():
                            with archive.open(info) as stream:
                                payload(
                                    info.filename,
                                    read(stream, info.file_size, child),
                                    child,
                                    depth + 1,
                                    first_party=own,
                                )
            else:
                # Streaming iteration avoids retaining an unbounded tar member list.
                with tarfile.open(fileobj=io.BytesIO(data), mode="r|*") as archive:
                    for index, info in enumerate(archive):
                        child = f"{location}/{index}"
                        count(child)
                        own = first_party and (include_upstream or not upstream(info.name))
                        check_name(info.name, child, first_party=own)
                        if info.isfile():
                            with archive.extractfile(info) as stream:
                                payload(
                                    info.name,
                                    read(stream, info.size, child),
                                    child,
                                    depth + 1,
                                    first_party=own,
                                )
                        elif (
                            verified
                            and source == ENGINE
                            and info.issym()
                            and info.name == ENGINE.removesuffix(".tar.gz") + "/examples/src"
                            and info.linkname == "../src"
                        ):
                            # No extraction. The target directory's members are inspected separately.
                            report["verified_links"] += 1
                        elif not info.isdir():
                            flag(child, "link or special member not inspected", incomplete=True)
        except (
            OSError,
            ValueError,
            RuntimeError,
            EOFError,
            zipfile.BadZipFile,
            tarfile.TarError,
            zlib.error,
            lzma.LZMAError,
        ):
            flag(location, "unreadable package", incomplete=True)

    def walk(path, location, *, root=False, tree_depth=0, first_party=True):
        count(location)
        if tree_depth > 64:
            flag(location, "directory depth limit exceeded", incomplete=True)
            return
        try:
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                flag(location, "link or reparse point not inspected", incomplete=True)
            elif stat.S_ISDIR(info.st_mode):
                for index, child in enumerate(sorted(path.iterdir(), key=lambda p: p.name)):
                    if root and child.name == ".git":
                        continue
                    child_location = f"{location}/{index}"
                    own = first_party and (
                        include_upstream or not upstream(child.relative_to(target).as_posix())
                    )
                    check_name(child.name, child_location, first_party=own)
                    walk(child, child_location, tree_depth=tree_depth + 1, first_party=own)
            elif stat.S_ISREG(info.st_mode):
                with path.open("rb") as stream:
                    payload(
                        path.name,
                        read(stream, info.st_size, location),
                        location,
                        0,
                        first_party=first_party,
                    )
            else:
                flag(location, "special file not inspected", incomplete=True)
        except (OSError, ValueError):
            flag(location, "unreadable checkout member", incomplete=True)

    try:
        if not target.is_dir():
            check_name(target.name, "root")
        walk(target, "root", root=True)
    except LimitReached:
        pass
    report["ok"] = report["complete"] and not report["findings"]
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument(
        "--include-upstream",
        action="store_true",
        help="Also review dependency examples and embedded compiler paths.",
    )
    args = parser.parse_args(argv)
    report = inspect_public(args.target, include_upstream=args.include_upstream)
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
