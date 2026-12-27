"""Package committed PlyKeep files for offline ARM64 installation. See docs/offline-pi.md."""

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = "deploy/requirements-pi.lock"
CHESS = "chess-1.11.2-py3-none-any.whl"
SOURCE = "a8b43e5678fdb3000695bdaa573117ad683761e5ca38e591c4826eba6d25bb39"
BUILDER = "ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2"
FILES = re.compile(
    r"dgtledger/(?:\w+\.py|web/[\w-]+\.(?:html|js|svg|css)|data/openings\.(?:tsv|md))"
    r"|deploy/(?:check_pi\.py|pin_usb\.sh|dgt-ledger\.service|requirements-pi\.lock|notices/pyserial-3\.5\.txt)"
    r"|deploy/indicator/(?:indicator\.py|test_indicator\.py|dgt-ledger-indicator\.service|README\.md)"
    r"|LICENSE|NOTICE|deploy/notices/cc0-1\.0\.txt"
    r"|docs/(?:sidecar\.html|bench\.html|table-card\.html|credits\.md)|requirements\.txt"
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pypi(name, version, digest):
    """Locate an exact file by its pre-recorded digest. The index cannot change the pin."""
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as r:
        files = json.load(r)["urls"]
    for item in files:
        if item["digests"]["sha256"] != digest or item["yanked"]:
            continue
        if not item["url"].startswith("https://files.pythonhosted.org/"):
            break
        with urllib.request.urlopen(item["url"], timeout=60) as r:
            data = r.read(10_000_000)
        if sha(data) == digest:
            return item["filename"], data
    raise ValueError(f"Missing, withdrawn or mismatched PyPI file for {name} {version}")


def build_chess():
    # Only the verified source and setuptools wheel are executed. No site packages.
    _, source = pypi("chess", "1.11.2", SOURCE)
    _, builder = pypi("setuptools", "84.2.1", BUILDER)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(io.BytesIO(builder)) as z:
            z.extractall(root / "builder")
        with tarfile.open(fileobj=io.BytesIO(source)) as archive:
            archive.extractall(root, filter="data")
        code = (
            'import sys; sys.path[:0]=["../builder","."];'
            'from setuptools.build_meta import build_wheel; build_wheel("../")'
        )
        subprocess.run(
            [sys.executable, "-I", "-S", "-c", code],
            env={**os.environ, "HOME": tmp, "USERPROFILE": tmp, "SOURCE_DATE_EPOCH": "1704067200"},
            cwd=root / "chess-1.11.2",
            check=True,
            stdout=subprocess.DEVNULL,
        )
        return (root / CHESS).read_bytes()


def normalize_chess(wheel):
    """Remove ZIP host timestamps and normalize Windows-generated metadata to Linux LF."""
    out = io.BytesIO()
    record = "chess-1.11.2.dist-info/RECORD"
    rows = []
    with zipfile.ZipFile(io.BytesIO(wheel)) as src, zipfile.ZipFile(out, "w") as dst:
        if sum(x.file_size for x in src.infolist()) > 2_000_000:
            raise ValueError("Unexpected chess wheel size")
        for name in sorted(n for n in src.namelist() if n != record) + [record]:
            if name == record:
                body = ("".join(rows) + f"{record},,\n").encode()
            else:
                body = src.read(name)
                if name.endswith("/METADATA"):
                    body = body.replace(b"\r\n", b"\n")
                digest = (
                    base64.urlsafe_b64encode(hashlib.sha256(body).digest()).decode().rstrip("=")
                )
                rows.append(f"{name},sha256={digest},{len(body)}\n")
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            dst.writestr(info, body)
    return out.getvalue()


def get_wheel(pin, digest, filename, folder, fetch):
    name, version = pin.split("==")
    prefix = f"{name.replace('-', '_')}-{version}-"
    if not re.fullmatch(re.escape(prefix) + r"[\w.-]+\.whl", filename):
        raise ValueError(f"Unexpected wheel filename for {pin}")
    path = folder / filename
    if path.exists():
        if not path.is_file() or path.stat().st_size > 10_000_000:
            raise ValueError(f"Unexpected wheel in cache: {path}")
        data = path.read_bytes()
        if filename == CHESS:
            data = normalize_chess(data)
        if sha(data) != digest:
            raise ValueError(f"Wheel hash mismatch. Use a fresh cache: {path}")
        return data
    if not fetch:
        raise ValueError(
            f"Missing wheel for {pin} in {folder}. Use --fetch to populate a fresh cache."
        )
    if filename == CHESS:
        data = normalize_chess(build_chess())
    else:
        _, data = pypi(name, version, digest)
    if sha(data) != digest:
        raise ValueError(f"Wheel or build mismatch for {pin}")
    folder.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as file:
        file.write(data)
    return data


def git(*args):
    return subprocess.check_output(["git", "-c", "core.autocrlf=false", *args], cwd=ROOT)


def inputs(revision):
    archive = git(
        "archive",
        "--format=tar",
        revision,
        "LICENSE",
        "NOTICE",
        "dgtledger",
        "deploy",
        "docs",
        "requirements.txt",
    )
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        files = {
            e.name: tar.extractfile(e).read() for e in tar if e.isfile() and FILES.fullmatch(e.name)
        }
    for path in (
        LOCK,
        "LICENSE",
        "NOTICE",
        "deploy/notices/cc0-1.0.txt",
        "deploy/notices/pyserial-3.5.txt",
        "deploy/check_pi.py",
        "deploy/pin_usb.sh",
        "deploy/dgt-ledger.service",
        "deploy/indicator/indicator.py",
        "deploy/indicator/test_indicator.py",
        "deploy/indicator/dgt-ledger-indicator.service",
        "deploy/indicator/README.md",
        "dgtledger/__main__.py",
        "dgtledger/web/index.html",
        "dgtledger/web/readings.js",
        "dgtledger/web/squares.js",
        "dgtledger/web/app.js",
        "dgtledger/web/app.css",
        "dgtledger/data/openings.tsv",
        "docs/sidecar.html",
        "docs/bench.html",
        "docs/table-card.html",
        "requirements.txt",
    ):
        if path not in files:
            raise ValueError(f"Missing committed file {path}")
    return files


def bundle(files, folder, fetch):
    files = files.copy()
    pins = {}
    for line in files[LOCK].decode().splitlines():
        if line and not line.startswith("#"):
            pin, hash_option, _, name = line.split()
            pins[pin] = (hash_option.removeprefix("--hash=sha256:"), name)
    if not set(files["requirements.txt"].decode().splitlines()).issubset(pins):
        raise ValueError("Runtime pins changed. Refresh the Pi lock before packaging.")
    for pin, (digest, name) in pins.items():
        files[f"wheels/{name}"] = get_wheel(pin, digest, name, folder, fetch)
    files["SHA256SUMS"] = "".join(
        f"{sha(files[name])}  {name}\n" for name in sorted(files)
    ).encode()
    result = io.BytesIO()
    with (
        gzip.GzipFile(filename="", mode="wb", fileobj=result, mtime=0, compresslevel=9) as gz,
        tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as archive,
    ):
        for name, data in sorted(files.items()):
            member = tarfile.TarInfo(name)
            member.size = len(data)
            member.mode = 0o644
            archive.addfile(member, io.BytesIO(data))
    return result.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheelhouse", type=Path, default=ROOT / ".local/pi-wheels")
    parser.add_argument(
        "--fetch", action="store_true", help="Download missing pinned inputs from PyPI"
    )
    parser.add_argument("--out", type=Path, help="Create this new .tar.gz file")
    args = parser.parse_args()
    revision = git("rev-parse", "HEAD").decode().strip()
    output = args.out or ROOT / "dist" / f"plykeep-pi-{revision[:12]}.tar.gz"
    if output.exists():
        raise FileExistsError(f"Choose a new --out path. Already present: {output}")
    data = bundle(inputs(revision), args.wheelhouse, args.fetch)
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("xb") as archive:
        archive.write(data)
    print(f"Commit {revision}\nSHA256 {sha(data)}\n{output}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        sys.exit(f"Pi pack failed. {exc}")
