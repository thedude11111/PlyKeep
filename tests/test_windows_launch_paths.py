"""Exercise the offline kit's pre-install check without installing any packages."""

import io
import os
import shlex
import subprocess
import sys
import zipfile

from tools import windows_pack


def test_installer_checks_complete_kit_before_creating_environment(tmp_path):
    folder = tmp_path / "Club d'échecs 棋局"
    files = {"wheels/example.whl": b"contents", "Open PlyKeep.cmd": b"example"}
    with zipfile.ZipFile(io.BytesIO(windows_pack.archive(files, "test"))) as kit:
        kit.extractall(folder)

    # cmd.exe runs each physical line separately, even inside a quoted -c argument.
    before_install, _ = windows_pack.INSTALL.split("py -3.13 -I -X utf8 -m venv", 1)
    (check,) = (line for line in before_install.splitlines() if line.endswith(" || goto corrupt"))
    assert check.startswith("py -3.13 ")
    env = dict(os.environ, CHECK_PYTHON=sys.executable)
    if os.name == "nt":
        check = check.replace("py -3.13", '"%CHECK_PYTHON%"', 1)
        batch = f"@echo off\n{check}\nexit /b 0\n:corrupt\nexit /b 1\n"
        (folder / "check.cmd").write_bytes(windows_pack.windows_lines(batch.encode("ascii")))
        command = [os.environ["COMSPEC"], "/d", "/c", "check.cmd"]
    else:
        command = [sys.executable, *shlex.split(check.removesuffix(" || goto corrupt"))[2:]]

    def run_check():
        return subprocess.run(command, env=env, cwd=folder, timeout=15, check=False).returncode

    assert run_check() == 0
    (folder / "wheels/example.whl").write_bytes(b"damaged")
    assert run_check() != 0
    (folder / "wheels/example.whl").write_bytes(b"contents")
    (folder / "SHA256SUMS").write_bytes(b"")
    assert run_check() != 0
