"""Build the Windows x64 CPython 3.13 recovery ZIP. See docs/offline-windows.md."""

import argparse
import io
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

if __package__:
    from . import pi_pack
else:
    import pi_pack

# Reuse every platform-independent Pi wheel. Click also needs Colorama on Windows.
# Verified release metadata at https://pypi.org/pypi/<name>/<version>/json.
WINDOWS = {
    "colorama==0.4.6": (
        "4f1d9991f5acc0ca119f9d443620b77f9d6b33703e51011c16baf57afb285fc6",
        "colorama-0.4.6-py2.py3-none-any.whl",
    ),
    "pydantic-core==2.50.5": (
        "d34c0d4dd4a318f2be788a60a972c3a1ed5da0155a7c06d6dd810dc5d60ad704",
        "pydantic_core-2.50.5-cp313-cp313-win_amd64.whl",
    ),
}

PHONE = "deploy/requirements-phone.txt"
EXTRA = (
    PHONE,
    "Start here.html",
    "README.md",
    "CONTRIBUTING.md",
    "PRIVACY.md",
    "SECURITY.md",
    "android/README.md",
    "docs/live-board.png",
    "docs/phone-replay.png",
    "Add Stockfish.cmd",
    "Open PlyKeep.cmd",
    "Restore PlyKeep Games.cmd",
    "Sync Pi Recorder.cmd",
    "Import Phone Games.cmd",
    "tools/import_phone.py",
    "tools/install_stockfish.py",
    "tools/restore_windows.py",
    "tools/setup_windows.ps1",
    "tools/sync_windows.ps1",
    "docs/windows-usb.md",
    "docs/android.md",
    "docs/offline-windows.md",
    "docs/research.md",
    "docs/parts.md",
    "docs/away.md",
    "docs/portable.md",
    "docs/verification.md",
    "docs/pi.md",
    "docs/offline-pi.md",
    "docs/offline-controls.md",
    "hardware/README.md",
    "hardware/tray.pdf",
    "hardware/tray.svg",
)

# Always install into a fresh directory. No policy, global environment or user-site changes.
INSTALL = r"""@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || goto failed
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYLAUNCHER_ALLOW_INSTALL="
set "PIP_CONFIG_FILE=nul"
if exist ".venv" goto used
if exist ".data" goto used
if not exist "SHA256SUMS" goto corrupt
echo PlyKeep / Windows x64 offline setup
py -3.13 -I -X utf8 -c "import sys,sysconfig; sys.exit(not (sys.implementation.name=='cpython' and sys.version_info[:2]==(3,13) and sysconfig.get_platform()=='win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED')))" || goto python
echo Checking package files...
py -3.13 -I -X utf8 -c "import hashlib,sys; from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit; rows=Path('SHA256SUMS').read_text(encoding='utf-8').splitlines(); sys.exit(not rows or not all(Path(r[66:]).is_file() and hashlib.sha256(Path(r[66:]).read_bytes()).hexdigest()==r[:64] for r in rows))" || goto corrupt
py -3.13 -I -X utf8 -m venv .venv || goto failed
set "python=.venv\Scripts\python.exe"
"%python%" -I -X utf8 -m pip --isolated --require-virtualenv --disable-pip-version-check --no-input install --no-cache-dir --no-index --only-binary=:all: --require-hashes --find-links wheels -r deploy\requirements-windows.lock || goto failed
"%python%" -I -X utf8 -m pip --isolated --disable-pip-version-check check || goto failed
"%python%" -E -s -X utf8 -c "import dgtledger.web, sqlite3, serial, cryptography.x509, segno" || goto failed
echo.
echo Ready. Read docs\offline-windows.md to restore a backup before launching.
echo For a fresh library, double-click Open PlyKeep.cmd.
pause
exit /b 0
:used
echo This folder already has a Python environment or game data. Leave it intact.
goto failed
:python
echo Install standard CPython 3.13 x64 with the Windows py launcher first.
goto failed
:corrupt
echo A file is missing or changed. Check the ZIP against the saved SHA-256.
:failed
echo Setup stopped. Use Extract All in a new, short local path and retry.
pause
exit /b 1
"""


def pins(lock, requirements):
    result = {}
    for line in lock.decode().splitlines():
        if not line or line.startswith("#"):
            continue
        pin, option, _, name = line.split()
        digest = option.removeprefix("--hash=sha256:")
        if pin in result or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Expected unique, hash-pinned requirements")
        if name.endswith("-none-any.whl"):
            result[pin] = (digest, name)
        elif pin in WINDOWS:
            result[pin] = WINDOWS[pin]
        else:
            raise ValueError(f"Pin a Windows wheel for {pin} before building")
    if not set(requirements.decode().splitlines()).issubset(result):
        raise ValueError("Runtime pins changed. Refresh the lock before building.")
    result.update(WINDOWS)
    if len({entry.split("==")[0] for entry in result}) != len(result):
        raise ValueError("Conflicting Windows pins. Refresh the lock before building.")
    return result


def phone_pins(lock, minor):
    """Select the standard Windows x64 wheels from the shared pip requirements."""
    # The stable ABI wheel works with both supported offline interpreters.
    tags = {
        "cryptography": "cp311-abi3-win_amd64",
        "cffi": f"cp3{minor}-cp3{minor}-win_amd64",
        "segno": "py3-none-any",
        "pycparser": "py3-none-any",
    }
    result = {}
    for line in lock.decode("ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        requirement, *hashes = line.split(" --hash=sha256:")
        if not hashes or not all(re.fullmatch("[0-9a-f]{64}", h) for h in hashes):
            raise ValueError("Expected SHA-256 pins for phone dependencies")
        pin, _, marker = requirement.partition(" ; ")
        if marker and marker != f'python_version == "3.{minor}"':
            continue
        package, version = pin.split("==")
        if package not in tags or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version):
            raise ValueError(f"Unexpected or duplicate phone dependency {pin}")
        result[pin] = (hashes[0], f"{package}-{version}-{tags.pop(package)}.whl")
    if tags:
        raise ValueError(f"Missing phone dependencies for CPython 3.{minor}")
    return result


def windows_lines(data):
    return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def check_handbook(files):
    """Check the links against the selected kit, not a developer's full checkout."""

    class GuideLinks(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attribute = {"a": "href", "img": "src"}.get(tag)
            if not attribute:
                return
            target = urlsplit(dict(attrs).get(attribute) or "")
            if target.scheme in ("http", "https") or not target.path:
                return
            name = unquote(target.path)
            if name not in files:
                raise ValueError(f"Missing handbook resource in Windows kit: {name}")

    parser = GuideLinks()
    parser.feed(files["Start here.html"].decode("utf-8"))
    parser.close()


def inputs(revision, extra=EXTRA, *, minor=13):
    """Read the selected application files and derive the tested Windows pins."""
    files = pi_pack.inputs(revision)
    files.pop("deploy/dgt-ledger.service")
    files.pop("deploy/check_pi.py")
    files.pop("deploy/pin_usb.sh")
    requirements = pins(files.pop(pi_pack.LOCK), files["requirements.txt"])
    # Read only the named, committed files. Ignore links, local installations and data.
    archive = pi_pack.git("archive", "--format=tar", revision, *extra)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar:
            if member.name in extra and member.isfile():
                data = tar.extractfile(member).read()
                if member.name.endswith((".cmd", ".ps1")):
                    data = windows_lines(data)
                files[member.name] = data
    for name in (*extra, "docs/bench.html", "docs/credits.md", "deploy/notices/pyserial-3.5.txt"):
        if name not in files:
            raise ValueError(f"Missing committed file {name}")
    check_handbook(files)
    phone = phone_pins(files[PHONE], minor)
    if {pin.split("==")[0] for pin in phone} & {pin.split("==")[0] for pin in requirements}:
        raise ValueError("Check overlapping Windows and phone pins before building.")
    requirements.update(phone)
    return files, requirements


def bundle(revision, folder, fetch):
    files, requirements = inputs(revision)
    lock = ["# Windows x64, standard CPython 3.13\n"]
    for pin, (digest, name) in sorted(requirements.items()):
        lock.append(f"{pin} --hash=sha256:{digest}  # {name}\n")
        files[f"wheels/{name}"] = pi_pack.get_wheel(pin, digest, name, folder, fetch)
    files["deploy/requirements-windows.lock"] = "".join(lock).encode()
    files["Install Offline.cmd"] = windows_lines(INSTALL.encode("ascii"))
    return archive(files, revision)


def archive(files, revision, *, compression=zipfile.ZIP_STORED):
    files["REVISION.txt"] = f"{revision}\r\n".encode("ascii")
    files["SHA256SUMS"] = "".join(
        f"{pi_pack.sha(files[name])}  {name}\n" for name in sorted(files)
    ).encode()
    # Default to storing already-compressed wheels unchanged. The portable
    # variant instead contains unpacked libraries and requests compression.
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo(name)
            info.create_system = 0
            info.external_attr = 0x20  # DOS archive bit
            target.writestr(info, data, compress_type=compression)
    return out.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheelhouse", type=Path, default=pi_pack.ROOT / ".local/windows-wheels")
    parser.add_argument("--fetch", action="store_true", help="Fetch missing pinned PyPI files")
    parser.add_argument("--out", type=Path, help="Create a new ZIP at this path")
    args = parser.parse_args()
    revision = pi_pack.git("rev-parse", "HEAD").decode().strip()
    path = args.out or pi_pack.ROOT / "dist" / f"plykeep-windows-{revision[:12]}.zip"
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
        sys.exit(f"Windows pack failed. {exc}")
