"""Run the published setup blocks against disposable files, stopping at the first sudo."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("guide", ["pi.md", "offline-pi.md"])
def test_fresh_install_stops_before_reusing_old_recorder_files(guide, tmp_path):
    if not (ROOT / "README.md").is_file():
        pytest.skip("The minimal ARM test image omits the installation guides")
    if os.name == "nt":
        # Use Git Bash explicitly. Windows' bash.exe can launch WSL.
        git = shutil.which("git")
        bash = git and Path(git).parents[1] / "usr/bin/bash.exe"
    else:
        bash = shutil.which("bash")
    if not bash or not Path(bash).is_file():
        pytest.skip("Bash required for Pi installation instructions")

    text = (ROOT / "docs" / guide).read_text(encoding="utf-8")
    blocks = re.findall(r"```bash\n(.*?)```", text, re.DOTALL)
    (script,) = [block for block in blocks if "sudo useradd" in block]
    for prefix in ("/opt/", "/etc/", "/var/"):
        script = script.replace(prefix, "." + prefix)
    # No external commands are available. Simulate successful prerequisite checks.
    mock = """
    HOME=.
    PATH=/nonexistent
    python3() { :; }
    ss() { :; }
    sha256sum() { read -r line; }
    sudo() { exit 42; }
    """
    cases = (
        None,
        "opt/dgt-ledger/deploy/check_pi.py",
        "var/lib/dgt-ledger/board.sqlite3",
        "etc/dgt-ledger.env",
        "etc/udev/rules.d/99-dgt-ledger.rules",
        "etc/systemd/system/dgt-ledger.service",
        "etc/systemd/system/dgt-ledger-indicator.service",
    )
    for i, existing in enumerate(cases):
        card = tmp_path / str(i)
        card.mkdir()
        (card / "dgt-ledger.tar").touch()
        if existing:
            (card / existing).parent.mkdir(parents=True)
            (card / existing).write_bytes(b"original")
        result = subprocess.run(
            [bash, "--noprofile", "--norc", "-c", mock + script],
            cwd=card,
            env={"HOME": str(card), "PATH": "/nonexistent"},
            input=b"0" * 64 + b"\n",
            capture_output=True,
            check=False,
            timeout=5,
        )
        assert result.returncode == (1 if existing else 42), (existing, result.stderr)
        if existing:
            assert b"Found " in result.stdout
            assert (card / existing).read_bytes() == b"original"
