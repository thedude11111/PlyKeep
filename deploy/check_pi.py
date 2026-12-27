"""Read-only Pi check. Run python3 -I -B deploy/check_pi.py from the installed app.

0: working now. 1: attention needed. 2: could not confirm a working installation.
No USB access, database access, privilege escalation, port search or remote calls.
"""

import http.client
import json
import os
import platform
import subprocess
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

PORT = 8765
MAX_BODY = 16384
START = "rnbqkbnrpppppppp" + "." * 32 + "PPPPPPPPRNBQKBNR"
VENV = Path(__file__).resolve().parent.parent / ".venv/bin/python"


def _command(*args):
    """Capture only. Never forward diagnostic output containing device identities."""
    try:
        return subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=4,
            check=True,
            encoding="utf-8",
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
        ).stdout.strip()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return ""


def _platform_ok():
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return False
    probe = (
        "import sys,sysconfig; "
        "print(sysconfig.get_config_var('SOABI') if sys.prefix != sys.base_prefix else '')"
    )
    return (
        release.get("VERSION_CODENAME") == "trixie"
        and _command(str(VENV), "-I", "-B", "-c", probe) == "cpython-313-aarch64-linux-gnu"
    )


def _read(client, path, kind):
    client.request("GET", path)
    with client.getresponse() as reply:
        if reply.status != 200 or reply.headers.get_content_type() != kind:
            raise ValueError
        # Both local endpoints supply a fixed Content-Length.
        length = reply.length
        if length is None or not 0 < length <= MAX_BODY:
            raise ValueError
        body = reply.read(length)
        if len(body) != length:
            raise ValueError
        return body, reply.getheader("X-DGT-Session")


def _state():
    with closing(http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)) as client:
        body, session = _read(client, "/api/health", "text/plain")
        if body != b"dgt-ledger" or not session or not session.strip():
            raise ValueError
        before = time.monotonic()
        raw, _ = _read(client, "/api/state", "application/json")
        state = json.loads(raw)
        if state["session"] != session or state["fixed"] is not True:
            raise ValueError
        return state, time.monotonic() - before


def _board(s, latency):
    if s["error"] is not None or s["phase"] == "failed":
        return 2, "Recorder stopped. Check storage and the service log."
    if s["device"] is not True or s["link"] != "connected":
        if (
            s.get("message")
            == "Cannot open the port. Check permissions and close other board apps."
        ):
            return 1, "USB port unavailable. Check device permissions and close other board apps."
        return 1, "USB offline. Check the data cable, assigned port and device permissions."
    age = s["dump_age"]
    # The service rounds age to tenths. Allow for rounding down and transit.
    if type(age) not in (int, float) or not 0 <= age <= 5 - 0.05 - latency:
        return 1, "USB open. No recent full reading. Wait five seconds and check again."
    cells = s["cells"]
    chunks = s["counts"]["chunks"]
    if type(chunks) is not int or chunks <= 0 or type(s["draft"]) is not int:
        raise ValueError
    if not isinstance(cells, str) or len(cells) != 64 or set(cells) - set(".KQRBNPkqrbnp"):
        return 1, "Waiting for a valid board layout. Check Activity."
    if s["issue"] is not None or s["draft"] != 0 or s["draft_key"] is not None:
        return 1, "Fresh reading. Review the unresolved position on the dashboard."
    if s["phase"] == "setup":
        return 1, "Fresh reading. Set up the initial position or enter the known score."
    # A recent dump can predate a field-only change, even if the resulting
    # position matches the saved score. Wait for the board to confirm it.
    if type(s.get("confirmed_layout")) is not bool:
        return 2, "No valid layout confirmation. Check that service and diagnostic versions match."
    if s["confirmed_layout"] is not True:
        return 1, "Position unconfirmed. Hold the pieces still until the next full reading."
    if cells == s["expected"] and cells.count("K") == cells.count("k") == 1:
        if (
            cells == START
            and s["phase"] == "ready"
            and s["blocked"] is False
            and s["game_id"] is None
        ):
            return 0, "Fresh reading. Starting position recognised. Ready to play."
        game = s["game_id"]
        if s["phase"] == "recording" and s["blocked"] is True and type(game) is int and game > 0:
            return 0, "Fresh reading. Recording now. The pieces match the saved position."
    return 1, "Position changing or unconfirmed. Keep the pieces still and check the dashboard."


def main():
    if platform.system() != "Linux" or os.geteuid() == 0:
        print("Use an ordinary login on the recorder Pi.")
        return 2
    if not _platform_ok():
        print("Check the Trixie installation and the recorder's CPython 3.13 ARM64 environment.")
        return 2
    print("Trixie and the recorder's CPython 3.13 ARM64 environment detected.")
    properties = _command(
        "/usr/bin/systemctl",
        "--no-pager",
        "show",
        "dgt-ledger.service",
        "-p",
        "ActiveState",
        "-p",
        "SubState",
        "-p",
        "UnitFileState",
    ).splitlines()
    if "ActiveState=active" not in properties or "SubState=running" not in properties:
        print("Cannot confirm a running service. Check the selected board and service setup.")
        return 2
    enabled = "UnitFileState=enabled" in properties
    print("Service running." if enabled else "Service running. Check automatic startup.")
    rows = _command("/usr/bin/ss", "-Hltn", f"sport = :{PORT}").splitlines()
    fields = rows[0].split() if len(rows) == 1 else []
    if len(fields) != 5 or fields[0] != "LISTEN" or fields[3] != f"127.0.0.1:{PORT}":
        print("Cannot confirm a single loopback listener. Check the service port and binding.")
        return 2
    try:
        state, latency = _state()
        code, message = _board(state, latency)
        free, size = state["free_mb"], state["ledger_bytes"]
        if type(free) is not int or type(size) is not int or free < 0 or size <= 0:
            raise ValueError
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, RecursionError):
        print("Cannot confirm a consistent dashboard session. Check the service and retry.")
        return 2
    print("Local dashboard responding.", message)
    low = free * 1048576 < size + 256 * 1048576
    if low:
        print("Storage low. Allow space for a temporary backup and ongoing recording.")
    print(
        "Compare the Pi clock with an independent clock.",
        datetime.now().astimezone().isoformat(timespec="minutes"),
    )
    if code == 0:
        print("Verify actual moves and export on a practice game before relying on the recorder.")
    return max(code, int(low or not enabled))


if __name__ == "__main__":
    raise SystemExit(main())
