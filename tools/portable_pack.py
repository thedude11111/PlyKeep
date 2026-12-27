"""Build a portable extract-and-run kit for Windows x64. See docs/portable.md."""

import argparse
import base64
import csv
import hashlib
import io
import os
import re
import stat
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

if __package__:
    from . import pi_pack, windows_pack
else:
    import pi_pack
    import windows_pack

# https://www.python.org/downloads/release/python-31411/ (Windows embeddable, 64-bit)
RUNTIME = "python-3.14.11-embed-amd64.zip"
RUNTIME_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
# Windows 3.14 needs matching pydantic-core and cffi wheels. The latter
# comes from windows_pack.phone_pins alongside the stable-ABI cryptography wheel.
# https://pypi.org/pypi/pydantic-core/2.50.5/json
CORE = "pydantic-core==2.50.5"
CORE_WHEEL = "pydantic_core-2.50.5-cp314-cp314-win_amd64.whl"
CORE_SHA256 = "887424ba7c2145e97f131bc2cc73383a8c464d7bcd56eb98bbd941afb6868b95"


def runtime(folder, fetch):
    path = folder / RUNTIME
    cached = path.exists()
    if cached:
        with path.open("rb") as stream:
            data = stream.read(16_000_000)
    elif fetch:
        url = f"https://www.python.org/ftp/python/3.14.11/{RUNTIME}"
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read(16_000_000)
    else:
        raise ValueError(f"Missing {path}. Use --fetch to populate a fresh cache.")
    if pi_pack.sha(data) != RUNTIME_SHA256:
        raise ValueError("Unexpected Python archive. Use a fresh cache.")
    if not cached:
        folder.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as output:
            output.write(data)
    return data


def members(data):
    """Accept only plain, relative, non-overlapping members of the pinned inputs."""
    result = {}
    with zipfile.ZipFile(io.BytesIO(data)) as source:
        for item in source.infolist():
            name = item.filename
            if item.is_dir():
                continue
            if (
                not re.fullmatch(r"[A-Za-z0-9_./-]+", name)
                or {"", "..", "."}.intersection(name.split("/"))
                or name in result
                or stat.S_ISLNK(item.external_attr >> 16)
            ):
                raise ValueError(f"Unexpected archive entry {name!r}")
            result[name] = source.read(item)
    return result


def vendor(data, pin):
    """These exact wheels work in one import directory. No pip or install hooks."""
    files = members(data)
    for name in files:
        # Keep Segno's Unix manual in place, including its RECORD entry.
        if pin == "segno==1.6.6" and name == "segno-1.6.6.data/data/share/man/man1/segno.1":
            continue
        if ".data/" in name.casefold() or name.casefold().endswith(".pth"):
            raise ValueError(f"Cannot vendor this wheel unchanged: {pin}")
    if pin != "pyserial==3.5" and not any("/LICENSE" in name for name in files):
        raise ValueError(f"Check licence notices for {pin}")
    # pySerial's full source notice is included separately by windows_pack.inputs().
    (record,) = [name for name in files if name.endswith(".dist-info/RECORD")]
    pending = set(files)
    for name, digest, size in csv.reader(io.StringIO(files[record].decode("utf-8"))):
        if name not in pending:
            raise ValueError(f"Unexpected RECORD member in {pin}")
        pending.remove(name)
        if name != record:
            payload = files[name]
            actual = base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).rstrip(b"=")
            if digest != "sha256=" + actual.decode("ascii") or size != str(len(payload)):
                raise ValueError(f"RECORD mismatch in {pin}")
    if pending:
        raise ValueError(f"Missing RECORD entries in {pin}")
    return files


def launchers(files):
    """Adapt only the packaged launchers. Refuse a changed source contract."""
    old = rb".venv\Scripts\python.exe"
    new = rb"runtime\python.exe"
    open_cmd = "Open PlyKeep.cmd"
    sync = "tools/sync_windows.ps1"
    start = files[open_cmd]
    helper = files[sync]
    prompt = windows_pack.windows_lines(
        b'  if exist "Install Offline.cmd" (\n'
        b"    echo To prepare this copy, double-click Install Offline.cmd.\n"
        b"  ) else (\n"
        b"    echo To prepare this copy, run tools\\setup_windows.ps1 from PowerShell.\n"
        b"  )"
    )
    missing = rb"Prepare this project with tools\setup_windows.ps1 in PowerShell first."
    if (
        start.count(old) != 2
        or start.count(prompt) != 1
        or start.count(b" -X utf8 -m dgtledger serve --open") != 1
        or helper.count(old) != 1
        or helper.count(missing) != 1
        or helper.count(b"$python -E -s -m dgtledger pull") != 1
    ):
        raise ValueError("Recheck the Windows launchers for the portable kit.")
    hint = b"Runtime missing. Extract the full portable ZIP into a new folder."
    files[open_cmd] = (
        start.replace(prompt, b"  echo " + hint)
        .replace(old, new)
        .replace(b" -X utf8 -m dgtledger", b" -B -X utf8 -m dgtledger")
    )
    files[sync] = (
        helper.replace(missing, hint)
        .replace(old, new)
        .replace(b"$python -E -s -m dgtledger", b"$python -B -X utf8 -m dgtledger")
    )


def bundle(revision, folder, fetch):
    extra = tuple(name for name in windows_pack.EXTRA if name != "tools/setup_windows.ps1")
    files, pins = windows_pack.inputs(revision, extra, minor=14)
    launchers(files)
    embedded = members(runtime(folder, fetch))
    for name in ("python.exe", "python314.zip", "python314.dll", "python314._pth", "LICENSE.txt"):
        if name not in embedded:
            raise ValueError(f"Missing embedded runtime member {name}")
    # The embedded interpreter resolves these relative to its DLL. Keep site disabled.
    embedded["python314._pth"] = b"python314.zip\r\n.\r\nvendor\r\n..\r\n"
    files.update({"runtime/" + name: data for name, data in embedded.items()})
    if CORE not in pins:
        raise ValueError("Refresh the pinned pydantic-core build for the embedded interpreter.")
    pins[CORE] = (CORE_SHA256, CORE_WHEEL)
    lock = [f"# Windows x64, {RUNTIME} SHA-256 {RUNTIME_SHA256}\n"]
    for pin, (digest, name) in sorted(pins.items()):
        if not (
            name == CORE_WHEEL
            or name.endswith("-none-any.whl")
            or (pin.startswith("cffi==") and name.endswith("-cp314-cp314-win_amd64.whl"))
            or (pin.startswith("cryptography==") and name.endswith("-cp311-abi3-win_amd64.whl"))
        ):
            raise ValueError(f"Check the native ABI of {name}")
        raw = pi_pack.get_wheel(pin, digest, name, folder, fetch)
        for entry, data in vendor(raw, pin).items():
            path = "runtime/vendor/" + entry
            if path in files:
                raise ValueError(f"Overlapping wheel contents in {pin}")
            files[path] = data
        lock.append(f"{pin} --hash=sha256:{digest}  # {name}\n")
    if len({path.casefold() for path in files}) != len(files):
        raise ValueError("Case-insensitive path conflict in portable ZIP")
    files["deploy/requirements-portable.lock"] = "".join(lock).encode()
    files["README.md"] = (
        b"**Portable Windows kit.** Start with [the portable guide](docs/portable.md). "
        b"Use the included runtime instead of installing Python or running setup.\n\n"
        + files["README.md"]
    )
    return windows_pack.archive(files, revision, compression=zipfile.ZIP_DEFLATED)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheelhouse", type=Path, default=pi_pack.ROOT / ".local/portable-wheels")
    parser.add_argument("--fetch", action="store_true", help="Fetch missing pinned source files")
    parser.add_argument("--out", type=Path, help="Create a new ZIP at this path")
    args = parser.parse_args()
    revision = pi_pack.git("rev-parse", "HEAD").decode().strip()
    path = args.out or pi_pack.ROOT / "dist" / f"plykeep-portable-{revision[:12]}.zip"
    if path.exists():
        raise FileExistsError(f"Choose a new --out path. Already present: {path}")
    data = bundle(revision, args.wheelhouse, args.fetch)
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("xb") as output:
        output.write(data)
    print(f"Commit {revision}\nSHA256 {pi_pack.sha(data)}\n{path}")


if __name__ == "__main__":
    if os.name == "nt" and not sys.stdout.isatty() and not os.environ.get("PYTHONIOENCODING"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as exc:
        sys.exit(f"Portable pack failed. {exc}")
