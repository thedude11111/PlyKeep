"""Collect the unmodified GPL dependency sources for a PlyKeep binary release."""

from __future__ import annotations

import argparse
import io
import subprocess
import tarfile
import urllib.request
import zipfile
from pathlib import Path

if __package__:
    from . import pi_pack
else:
    import pi_pack

CHESS = "chess-1.11.2.tar.gz"
ENGINE = "stockfish.js-19.0.2.tar.gz"
NET = "nn-61e7af4bb97d.nnue"
SOURCES = {
    CHESS: ("https://pypi.org/project/chess/1.11.2/", pi_pack.SOURCE, 6_131_385),
    ENGINE: (
        "https://codeload.github.com/nmrugg/stockfish.js/tar.gz/refs/tags/v19.0.2",
        "f0b23385f49b2352ea2625324736d0feaa74857dba8d7d5cfcceccb3723c8e3e",
        584_724,
    ),
    NET: (
        f"https://tests.stockfishchess.org/api/nn/{NET}",
        "61e7af4bb97d51eeeb25d322916f86513b5cd3a827ce189c98c6e31946f99e5b",
        1_166_381,
    ),
}


def verified(name: str, folder: Path, fetch: bool) -> bytes:
    url, digest, size = SOURCES[name]
    path = folder / name
    if path.exists():
        if not path.is_file() or path.stat().st_size != size:
            raise ValueError(f"Invalid size for {name}. Preserve the cache and try a fresh folder.")
        data = path.read_bytes()
    elif not fetch:
        raise ValueError(f"Missing {name}. Use --fetch to obtain the pinned sources.")
    elif name == CHESS:
        _, data = pi_pack.pypi("chess", "1.11.2", digest)
    else:
        req = urllib.request.Request(url, headers={"User-Agent": "PlyKeep-releases/1.0"})
        with urllib.request.urlopen(req, timeout=90) as response:
            data = response.read(size + 1)
    if len(data) != size or pi_pack.sha(data) != digest:
        raise ValueError(f"Source verification failed for {name}")
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
    return data


def bundle(folder: Path, fetch: bool, revision: str) -> bytes:
    files = {name: verified(name, folder, fetch) for name in SOURCES}
    for name, required in (
        (CHESS, ("LICENSE.txt", "setup.py", "chess/svg.py", "chess/pgn.py")),
        (ENGINE, ("AUTHORS", "Copying.txt", "package.json", "build.js", "src/evaluate.h")),
    ):
        with tarfile.open(fileobj=io.BytesIO(files[name]), mode="r:gz") as package:
            prefix = name.removesuffix(".tar.gz") + "/"
            for member in required:
                if not package.getmember(prefix + member).isfile():
                    raise ValueError(f"Missing source file in {name}: {member}")
            if name == ENGINE:
                header = package.extractfile(prefix + "src/evaluate.h").read()
                if f'EvalFileLiteName "{NET}"'.encode() not in header:
                    raise ValueError("Engine and network versions differ")

    origins = "".join(f"{name}\n{url}\n\n" for name, (url, _, _) in SOURCES.items())
    files["README.txt"] = f"""PlyKeep dependency sources for {revision}

Keep this archive with the matching PlyKeep source and binary packages.
The upstream distributions are unmodified. Their licences and copyright
notices are in the respective archives.

python-chess 1.11.2 by Niklas Fiekas and contributors
Extract {CHESS}. Build a wheel with Python 3.13 and
setuptools 84.2.1, or follow tools/pi_pack.py in the project source for
the normalized, hash-checked wheel. chess/svg.py includes the piece
designs by Colin M. L. Burnett. The Android preparation script renders
these definitions using chess.svg.piece.

Stockfish.js 19.0.2 Lite, single-thread WebAssembly
Extract {ENGINE}, place {NET} in the extracted
src/ directory and follow the upstream README with Emscripten 6.0.9,
Node.js and the listed build prerequisites. From the engine project
root run npm run build-single-lite, which calls
node build.js --single-threaded --lite -f
Use the upstream AUTHORS and Copying.txt. The included network is the
Lite evaluation network by Chris Bao identified in src/evaluate.h.
PlyKeep uses unmodified upstream binaries verified by tools/prepare_android.py.
The optional Windows Stockfish is a separate download with its own sources.

Project build instructions are in CONTRIBUTING.md and android/README.md
in the matching PlyKeep source ZIP. For other component notices, see
docs/credits.md in that ZIP. SHA256SUMS covers the files in this archive.

{origins}""".encode()
    files["SHA256SUMS"] = "".join(
        f"{pi_pack.sha(data)}  {name}\n" for name, data in sorted(files.items())
    ).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return buf.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=pi_pack.ROOT / ".local/gpl-sources")
    parser.add_argument("--fetch", action="store_true", help="Download missing pinned files")
    parser.add_argument("--out", type=Path, help="Create a new ZIP at this path")
    args = parser.parse_args()
    revision = pi_pack.git("rev-parse", "HEAD").decode().strip()
    out = args.out or pi_pack.ROOT / "dist" / f"plykeep-third-party-source-{revision[:12]}.zip"
    data = bundle(args.cache, args.fetch, revision)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("xb") as stream:
        stream.write(data)
    print(f"Commit {revision}\nSHA256 {pi_pack.sha(data)}\n{out}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Source collection failed. {exc}") from exc
