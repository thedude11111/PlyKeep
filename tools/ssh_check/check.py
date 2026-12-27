"""Test a tunnel interruption during PTY play. Run with the adjacent Dockerfile.

Only USB enumeration is substituted. Both dashboards, pySerial, TCP forwarding,
the recorder, SQLite, backup, import and PGN use their normal code paths.
"""

import http.client
import json
import os
import select
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import uvicorn
from serial.tools.list_ports_common import ListPortInfo
from test_linux_serial import DUMP, FIELD, START, terminal

from dgtledger import transport
from dgtledger.runtime import Runtime
from dgtledger.store import Store
from dgtledger.web import create_app

HOST = "127.0.0.1"


def wait_for(condition, message):
    end = time.monotonic() + 10
    while not condition():
        if time.monotonic() >= end:
            raise AssertionError(f"Timed out waiting for {message}")
        time.sleep(0.04)


@contextmanager
def process(*args):
    with subprocess.Popen(args, stdin=subprocess.DEVNULL) as child:
        try:
            yield child
        finally:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()


def listening(port, child):
    if child.poll() is not None:
        raise RuntimeError(f"{child.args[0]} exited with {child.returncode}")
    with socket.socket() as client:
        return client.connect_ex((HOST, port)) == 0


@contextmanager
def ssh_server(folder):
    # No agent, host files or account credentials enter this container.
    for name in ("host", "client"):
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", folder / name], check=True
        )
    (folder / "known_hosts").write_text(f"[{HOST}]:2222 " + (folder / "host.pub").read_text())
    config = folder / "sshd_config"
    config.write_text(
        f"""ListenAddress {HOST}:2222
HostKey {folder}/host
AuthorizedKeysFile {folder}/client.pub
PidFile {folder}/daemon.pid
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
MaxSessions 0
AllowTcpForwarding local
AllowStreamLocalForwarding no
PermitOpen {HOST}:8765
LogLevel ERROR
"""
    )
    with process("/usr/sbin/sshd", "-e", "-D", "-f", config) as daemon:
        wait_for(lambda: listening(2222, daemon), "SSH server")
        yield


@contextmanager
def tunnel(folder):
    args = [
        "ssh",
        "-F/dev/null",
        "-N",
        "-p2222",
        f"-i{folder}/client",
        "-oIdentityAgent=none",
        "-oIdentitiesOnly=yes",
        "-oBatchMode=yes",
        "-oGlobalKnownHostsFile=/dev/null",
        f"-oUserKnownHostsFile={folder}/known_hosts",
        "-oStrictHostKeyChecking=yes",
        "-oExitOnForwardFailure=yes",
        "-oServerAliveInterval=30",
        f"-L{HOST}:8766:{HOST}:8765",
        f"trial@{HOST}",
    ]
    with process(*args) as client:
        wait_for(lambda: listening(8766, client), "SSH forward")
        yield


@contextmanager
def service(store, port, device=None):
    runtime = Runtime(store, device=device)
    cfg = uvicorn.Config(create_app(runtime), host=HOST, port=port, log_level="error")
    server = uvicorn.Server(cfg)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        wait_for(lambda: server.started, f"recorder on {port}")
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=8)
        assert not thread.is_alive()


def api(path, port=8766, *, expected=200):
    method = "POST" if path == "pull" else "GET"
    with closing(http.client.HTTPConnection(HOST, port, timeout=10)) as client:
        client.request(method, f"/api/{path}", headers={"X-Ledger": "1"})
        reply = client.getresponse()
        raw = reply.read()
        assert reply.status == expected, (path, reply.status, raw[:160])
        return raw if path.endswith("/pgn") else json.loads(raw)


def exercise(folder):
    score = ["e2e4", "e7e5", "f1c4", "b8c6", "d1h5", "g8f6", "h5f7"]
    moves = [(52, 36), (12, 28), (61, 34), (1, 18), (59, 31), (6, 21), (31, 13)]
    pieces = bytearray(START)
    received = bytearray()
    commands = bytearray()

    def send(data):
        assert os.write(master, data) == len(data)
        received.extend(data)

    def expect(cmd):
        assert select.select([master], [], [], 8)[0], "No serial request"
        observed = os.read(master, 1)
        assert observed == cmd
        commands.extend(observed)

    def play(start, stop):
        for i in range(start, stop):
            a, b = moves[i]
            fields = FIELD + bytes((b, 0)) if pieces[b] else b""
            pieces[b], pieces[a] = pieces[a], 0
            send(fields + FIELD + bytes((a, 0)) + FIELD + bytes((b, pieces[b])))
            expect(b"\x42")
            send(DUMP + pieces)
            wait_for(
                lambda n=i + 1: pi.counts()["games"] and pi.get(1)["moves"] == score[:n],
                f"move {i + 1}",
            )

    with ExitStack() as resources:
        device = folder / "synthetic-usb"
        master = resources.enter_context(terminal(device))
        info = ListPortInfo(str(device), skip_link_detection=True)
        info.vid, info.pid = 0x045B, 0x8111
        resources.enter_context(patch.object(transport.list_ports, "comports", lambda: [info]))
        pi = resources.enter_context(closing(Store(folder / "pi" / "board.sqlite3")))
        pc = resources.enter_context(closing(Store(folder / "pc" / "ledger.sqlite3")))
        resources.enter_context(service(pc, 8767))
        resources.enter_context(service(pi, 8765, str(device)))
        expect(b"\x4d")
        send(b"\x93\x00\x05\x04\x02")
        expect(b"\x44")
        expect(b"\x42")
        send(DUMP + pieces)

        with tunnel(folder):
            wait_for(lambda: api("state")["phase"] == "ready", "initial position")
            play(0, 2)
            assert api("games/1")["moves"] == score[:2]
            early = api("pull", 8767)
            assert (early["active"], early["imported"]) == (1, 0)
            assert (pc.path.parent / "archives" / early["archive"]).is_file()
        # A failed pull must never silently use another endpoint.
        api("pull", 8767, expected=400)
        assert not pc.counts()["games"]
        play(2, 7)
        assert pi.get(1)["result"] == "1-0"
        assert not pi.get(1)["flags"]
        with tunnel(folder):
            assert api("games/1")["moves"] == score
            pulled = api("pull", 8767)
            assert (pulled["active"], pulled["imported"]) == (0, 1)
            assert pulled["archive"] != early["archive"]
            pgn = api("games/1/pgn")
            assert pgn == api("games/1/pgn", 8767)
            assert b"1. e4 e5 2. Bc4 Nc6 3. Qh5 Nf6 4. Qxf7# 1-0" in pgn
            again = api("pull", 8767)
            assert (again["imported"], again["skipped"], again["conflicts"]) == (0, 1, 0)
        assert pc.counts()["games"] == 1
        assert pc.get(1)["source"] == "bridge"
        assert pc.get(1)["uid"] == pi.get(1)["uid"]
        archive = pc.path.parent / "archives" / pulled["archive"]
        with closing(sqlite3.connect(archive.as_uri() + "?immutable=1&mode=ro", uri=True)) as db:
            data = b"".join(row[0] for row in db.execute("SELECT raw FROM chunks ORDER BY id"))
            tx = db.execute("SELECT detail FROM events WHERE kind = 'sent' ORDER BY id")
            sent = b"".join(bytes.fromhex(json.loads(row[0])["hex"]) for row in tx)
            # A slow test host may have an extra idle refresh waiting on the PTY.
            while len(commands) < len(sent):
                expect(b"\x42")
            assert data == received and sent == commands
        print(
            "PASS   7 plies, 5 while disconnected, exact PGN, repeat pull skipped,"
            f" archive matched {len(received)} RX and {len(commands)} TX bytes"
        )


if __name__ == "__main__":
    if (
        not Path("/.dockerenv").exists()
        or os.listdir("/sys/class/net") != ["lo"]
        or os.getuid() != 1000
        or os.environ.get("SSH_AUTH_SOCK")
        or " /home/trial tmpfs " not in Path("/proc/mounts").read_text()
        or not __debug__
    ):
        sys.exit(
            "Run this check in the disposable, offline Docker fixture with assertions enabled."
        )
    with TemporaryDirectory(dir="/home/trial") as tmp:
        root = Path(tmp)
        with ssh_server(root):
            exercise(root)
