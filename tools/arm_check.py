"""Run the committed test suite in the cached ARM64 image. No host mounts.

From Windows PowerShell with Docker Desktop in Linux mode and CPython 3.13:

    py -3.13 tools/arm_check.py --wheelhouse .local/pi-wheels

To populate a fresh wheelhouse and run once with network access on the host:

    py -3.13 tools/arm_check.py --fetch --wheelhouse .local/pi-wheels

Only the host downloads missing wheels. tools/pi_pack.py verifies their hashes. The
container always uses the local image below and has loopback networking only.
Test-only GPIO libraries use a mock pin factory. The phone receiver depends
on Windows and is outside this fixture.
"""

import argparse
import io
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

if __package__:
    from . import pi_pack
else:
    import pi_pack

# Official python:3.13-slim manifest, CPython 3.13.18. Never pull implicitly.
IMAGE = "python@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f"

# Additional universal wheels for pytest and FastAPI TestClient on Linux.
TEST_WHEELS = {
    "httpx2==2.18.2": "fd5a5442460e9ee9ca8c20cb8a804353a6405b53ede0deb63eecc530e357acc9",
    "httpcore2==2.18.2": "cd1679a427a9ae15145b8c5489d38f1a2e3eaf800c6172ad5047c4eb0fececf9",
    "truststore==0.10.5": "9aaaedaefaf06d8b206278cf8b5012bc897f485a874503501e12d776df78951c",
    "gpiozero==2.0.1.post3": "d491734803a9bc6036602e6b8bbd73fb25c33da88de0fcd11a40e890b8bc2d3b",
    "colorzero==2.0": "0e60d743a6b8071498a56465f7719c96a5e92928f858bab1be2a0d606c9aa0f8",
    "setuptools==84.2.1": pi_pack.BUILDER,
    "iniconfig==2.3.1": "9121e2c1fdb355232495be3194c8dfe87ccc2d5dee45947b78e68f499790d7a7",
    "packaging==26.4": "81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2",
    "pluggy==1.7.0": "7dd7b0d8832ba3cb632c306926ded123429211b83641b35dc5c41ad2d34f9bec",
    "pygments==2.21.1": "25abec17e464ad42ce80606a0f2f9d9097c59868e168ec41f28620c1d74f15e6",
    "pytest==9.2.0": "07acdcf88ec174f907dc01af70bf52d49b014bbab03faeeade31c96b18c2e588",
}

CHECK = r"""
tar xzf -
sha256sum --quiet -c SHA256SUMS
python -m venv /tmp/venv
export PATH=/tmp/venv/bin:$PATH
python -m pip --isolated --disable-pip-version-check install -q --no-cache-dir --no-index \
    --no-compile --only-binary=:all: --require-hashes \
    --find-links wheels -r deploy/requirements-pi.lock
# An actual environment also supplies dependencies to the CLI's isolated -I Python.
python -m pip --isolated --disable-pip-version-check check
python -c '
import platform, sqlite3, sys, sysconfig
abi = sysconfig.get_config_var("SOABI")
print("Python", platform.python_version(), abi, "SQLite", sqlite3.sqlite_version)
if abi != "cpython-313-aarch64-linux-gnu":
    sys.exit("Expected AArch64 CPython 3.13")
'
python -m pytest -p no:cacheprovider -q -rs --tb=short tests deploy/indicator/test_indicator.py
if test -r /sys/fs/cgroup/memory.peak; then
    echo "Container peak bytes $(cat /sys/fs/cgroup/memory.peak)"
fi
"""


def fixture(revision, wheelhouse, fetch):
    files = pi_pack.inputs(revision)
    # Tests exercise Android's pure-Python recorder and package validation too.
    # Include their source/lock inputs only, never SDKs, generated assets or kits.
    extra = [
        "pyproject.toml",
        "deploy/check_pi.py",
        "deploy/requirements-phone.txt",
        "android/app/src/main/python/mobile.py",
        "tools/check_apk.py",
        "tools/check_public.py",
        "tools/import_phone.py",
        "tools/pi_pack.py",
        "tools/portable_pack.py",
        "tools/prepare_android.py",
        "tools/third_party_sources.py",
        "tools/windows_pack.py",
    ]
    archive = pi_pack.git("archive", "--format=tar", revision, "tests", *extra)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
        for entry in tree:
            if entry.isfile() and (
                entry.name in extra or re.fullmatch(r"tests/(?:\w+/)*\w+\.py", entry.name)
            ):
                files[entry.name] = tree.extractfile(entry).read()
    if not all(name in files for name in extra) or not any(f.startswith("tests/") for f in files):
        raise ValueError("Incomplete test fixture")
    # Extend only this in-memory copy. The normal Pi installer stays test-free.
    for pin, digest in TEST_WHEELS.items():
        tag = "py2.py3" if pin.startswith("colorzero==") else "py3"
        filename = pin.replace("==", "-") + f"-{tag}-none-any.whl"
        files[pi_pack.LOCK] += f"\n{pin} --hash=sha256:{digest}  # {filename}\n".encode()
    return pi_pack.bundle(files, wheelhouse, fetch)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--wheelhouse", type=Path, default=pi_pack.ROOT / ".local/pi-wheels")
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch missing pinned wheels on the host"
    )
    args = parser.parse_args()
    revision = pi_pack.git("rev-parse", "HEAD").decode().strip()
    payload = fixture(revision, args.wheelhouse, args.fetch)
    print(f"Testing {revision}\nFixture SHA256 {pi_pack.sha(payload)}\n{IMAGE}", flush=True)
    command = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--pull=never",
        "--platform=linux/arm64",
        "--network=none",
        "--read-only",
        "--user=10001:10001",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--cpus=1",
        "--memory=512m",
        "--memory-swap=512m",
        "--tmpfs=/tmp:rw,exec,nosuid,nodev,size=192m",
        "--workdir=/tmp",
        "-e",
        "HOME=/tmp",
        "-e",
        "PYTHONDONTWRITEBYTECODE=1",
        "-e",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD=1",
        IMAGE,
        "timeout",
        "900",
        "/bin/sh",
        "-eu",
        "-c",
        CHECK,
    ]
    return subprocess.run(command, input=payload, check=False).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        OSError,
        ValueError,
        subprocess.CalledProcessError,
        tarfile.TarError,
        zipfile.BadZipFile,
    ) as exc:
        sys.exit(f"ARM check failed. {exc}")
