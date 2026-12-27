"""Build-time checks only. No downloads, SDK, live library or machine setup."""

import base64
import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from tools import portable_pack, windows_pack

LOCK = Path(__file__).resolve().parents[1] / windows_pack.PHONE
MANUAL = "segno-1.6.6.data/data/share/man/man1/segno.1"


def test_windows_builds_reuse_stable_abi_but_select_matching_cffi():
    versions = []
    for minor in range(11, 15):
        pins = windows_pack.phone_pins(LOCK.read_bytes(), minor)
        by_name = {pin.split("==")[0]: wheel for pin, wheel in pins.items()}
        assert by_name["cffi"][1].endswith(f"-cp3{minor}-cp3{minor}-win_amd64.whl")
        assert by_name["cryptography"][1].endswith("-cp311-abi3-win_amd64.whl")
        assert by_name["segno"][1].endswith("-none-any.whl")
        assert by_name["pycparser"][1].endswith("-none-any.whl")
        versions.append(by_name)
    assert len({row["cffi"][0] for row in versions}) == 4
    for package in ("cryptography", "segno", "pycparser"):
        assert len({row[package] for row in versions}) == 1


def test_reject_unpinned_duplicate_or_missing_wheels():
    lock = LOCK.read_bytes()
    row = next(line for line in lock.splitlines(keepends=True) if line.startswith(b"segno=="))
    for invalid in (
        lock.replace(row, b""),
        lock.replace(row, row * 2),
        lock.replace(row, row.split(b" ")[0] + b"\n"),
        lock.replace(b"--hash=sha256:", b"--hash=sha256:0", 1),
    ):
        with pytest.raises(ValueError):
            windows_pack.phone_pins(invalid, 13)


def wheel(extra, *, damage=False):
    """Small wheel-like input for the portable pack's normal RECORD checks."""
    dist = "segno-1.6.6.dist-info"
    record = f"{dist}/RECORD"
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        rows = []
        for name in (extra, f"{dist}/licenses/LICENSE"):
            raw = b"test"
            archive.writestr(name, b"bad" if damage and name == extra else raw)
            digest = base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=")
            rows.append(f"{name},sha256={digest.decode()},{len(raw)}\n")
        archive.writestr(record, "".join(rows) + f"{record},,\n")
    return data.getvalue()


def test_only_segnos_exact_manual_can_remain_in_wheel_data():
    assert portable_pack.vendor(wheel(MANUAL), "segno==1.6.6")[MANUAL] == b"test"
    with pytest.raises(ValueError, match="RECORD mismatch"):
        portable_pack.vendor(wheel(MANUAL, damage=True), "segno==1.6.6")
    with pytest.raises(ValueError, match="Cannot vendor"):
        portable_pack.vendor(wheel(MANUAL), "other==1.6.6")
    for unexpected in (MANUAL + ".py", "segno-1.6.6.data/scripts/a.exe", "fish.PTH"):
        with pytest.raises(ValueError, match="Cannot vendor"):
            portable_pack.vendor(wheel(unexpected), "segno==1.6.6")


def test_offline_guide_only_links_to_included_local_resources():
    files = {
        "Start here.html": (
            b'<a href="#board">Play</a><a href="https://example.org/help">Web</a>'
            b'<a href="docs/a%20guide.pdf#page=1">PDF</a><img src="docs/phone.png" />'
        ),
        "docs/a guide.pdf": b"pdf",
        "docs/phone.png": b"png",
    }
    windows_pack.check_handbook(files)
    for path in ("docs/a guide.pdf", "docs/phone.png"):
        with pytest.raises(ValueError, match="Missing handbook resource") as error:
            windows_pack.check_handbook({k: v for k, v in files.items() if k != path})
        assert path in str(error.value)
