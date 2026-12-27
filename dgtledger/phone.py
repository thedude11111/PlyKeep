"""An opt-in, upload-only TLS endpoint. Never mount the desktop app on this listener."""

from __future__ import annotations

import asyncio
import base64
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import threading
import time
from concurrent.futures import CancelledError

import uvicorn
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse

from . import live, transfer
from .phone_identity import Identity
from .store import utc

PORT = 8767
_INVITE_SECONDS = 120
_LAN = tuple(ipaddress.ip_network(v) for v in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def _local(ip):
    try:
        address = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return any(address in net for net in _LAN)


def addresses():
    try:
        info = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return []
    return sorted({entry[4][0] for entry in info if _local(entry[4][0])})


def _unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate field.")
    return data


class _Busy(ValueError):
    pass


class _Stream:
    """Move bounded pieces from ASGI to the existing synchronous, single-copy importer."""

    def __init__(self, request, stopping):
        self.loop = asyncio.get_running_loop()
        self.iterator = request.stream()
        self.tail = b""
        self.stopping = stopping

    def read(self, limit):
        if self.stopping.is_set():
            raise _Busy()
        if not self.tail:
            future = asyncio.run_coroutine_threadsafe(anext(self.iterator, b""), self.loop)
            try:
                self.tail = future.result(timeout=20)
            except (ClientDisconnect, CancelledError, TimeoutError):
                future.cancel()
                raise ConnectionError("Phone disconnected.") from None
        data, self.tail = self.tail[:limit], self.tail[limit:]
        return data


class _Inbox:
    """One listener generation. Stop accepting the old credentials before rotating them."""

    def __init__(self, identity, runtime, pull_lock):
        self.identity = identity
        self.runtime = runtime
        self.pull_lock = pull_lock
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.code = ""
        self.invite_id = ""
        self.expiry = 0.0
        self.paired = False
        self.receipt = runtime.store.setting("phone_receipt")
        self.issue = ""

    def invite(self, host):
        try:
            import segno
        except ImportError:
            raise ValueError("Update the Windows installation to show the pairing code.") from None
        with self.lock:
            self.code = secrets.token_hex(32)
            self.invite_id = secrets.token_hex(12)
            self.expiry = time.monotonic() + _INVITE_SECONDS
            self.paired = False
            image = io.BytesIO()
            value = f"dgt-ledger/1|{host}|{PORT}|{self.identity.pin}|{self.code}"
            segno.make_qr(value, error="m").save(image, kind="png", scale=6, border=4)
            return "data:image/png;base64," + base64.b64encode(image.getvalue()).decode("ascii")

    def cancel(self):
        with self.lock:
            self.code = ""
            self.expiry = 0.0

    def state(self):
        with self.lock:
            inviting = bool(self.code and time.monotonic() < self.expiry)
            return {
                "inviting": inviting,
                "invite_id": self.invite_id if inviting else "",
                "paired": self.paired,
                "receipt": self.receipt,
                "issue": self.issue,
            }

    def _guard(self):
        if self.stopping.is_set() or self.runtime.device or self.runtime.local_blocked:
            raise _Busy()

    def _receive(self, stream, size, digest):
        if not self.pull_lock.acquire(blocking=False):
            return 409, {}
        try:
            self._guard()
            store = self.runtime.store
            if shutil.disk_usage(store.path.parent).free < size + 32 * 1024**2:
                raise OSError("Not enough space.")
            result = transfer.receive(
                store, stream, size=size, digest=digest, before_merge=self._guard
            )
            summary = {key: result[key] for key in ("imported", "skipped", "conflicts", "active")}
            receipt = {
                "at": utc(),
                **summary,
                "ids": result["ids"][-12:],
                "archive": result["archive"],
                "differences": result.get("differences", [])[:12],
                "capacity_warning": result.get("capacity_warning", ""),
            }
            with store.transaction():
                store.set_setting("phone_receipt", receipt)
            with self.lock:
                self.issue = ""
                self.receipt = receipt
            return 200, {"sha256": digest, **summary}
        except _Busy:
            return 409, {}
        except (OSError, sqlite3.Error):
            issue = "Transfer interrupted. Check the connection and free space on this PC."
            status = 503
        except (ValueError, TypeError, OverflowError, RecursionError):
            issue = "The phone archive could not be verified. Keep the original on the phone."
            status = 422
        finally:
            self.pull_lock.release()
        with self.lock:
            self.issue = issue
        return status, {}

    async def _live(self, request):
        headers = request.headers
        size = headers["content-length"]
        if (
            headers.getlist("content-type") != ["application/json"]
            or not re.fullmatch("[1-9][0-9]{0,4}", size)
            or int(size) > live.MAX_BYTES
        ):
            return 400, {}
        try:
            body = await asyncio.wait_for(request.body(), timeout=5)
            if len(body) != int(size) or self.stopping.is_set():
                return 400, {}
            score = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_fields)
            seq = await asyncio.to_thread(self.runtime.phone_live.update, score)
            return 200, {"seq": seq}
        except live.Occupied:
            return 409, {}
        except (ClientDisconnect, TimeoutError, ValueError, RecursionError):
            return 400, {}

    async def _handle(self, request):
        h = request.headers
        if (
            self.stopping.is_set()
            or request.method != "POST"
            or request.scope["scheme"] != "https"
            or request.scope["query_string"]
            or request.url.path not in {"/v1/pair", "/v1/archive", "/v1/live"}
            or any(x in h for x in ("origin", "transfer-encoding", "content-encoding"))
            or len(h.getlist("authorization")) != 1
            or len(h.getlist("content-length")) != 1
        ):
            return 404, {}
        match = re.fullmatch("Bearer ([a-f0-9]{64})", h["authorization"])
        if not match:
            return 401, {}
        token = match[1]
        if request.url.path == "/v1/pair":
            with self.lock:
                if (
                    h["content-length"] != "0"
                    or time.monotonic() >= self.expiry
                    or not secrets.compare_digest(token, self.code)
                ):
                    return 401, {}
                self.code = ""
                self.paired = True
                return 200, {"token": self.identity.token}
        if not secrets.compare_digest(token, self.identity.token):
            return 401, {}
        if request.url.path == "/v1/live":
            return await self._live(request)
        digest = h.get("x-sha256", "")
        size = h["content-length"]
        if (
            h.get("content-type") != "application/octet-stream"
            or len(h.getlist("x-sha256")) != 1
            or not re.fullmatch("[a-f0-9]{64}", digest)
            or not re.fullmatch("[1-9][0-9]{0,9}", size)
            or not 512 <= int(size) <= transfer._MAX_BYTES
        ):
            return 400, {}
        stream = _Stream(request, self.stopping)
        return await asyncio.to_thread(self._receive, stream, int(size), digest)

    async def __call__(self, scope, receive, send):
        # No access logs, external exception detail, redirects, CORS, or dashboard routes.
        try:
            status, data = await self._handle(Request(scope, receive))
        except Exception:  # noqa: BLE001 - isolate the network boundary from private exception data
            status, data = 503, {}
        await JSONResponse(data, status, headers={"Cache-Control": "no-store"})(
            scope, receive, send
        )


def _serve(inbox, ip, port=PORT):
    """Bind on exactly one local interface. Only tests call this with loopback and port zero."""
    config = uvicorn.Config(
        inbox,
        host=ip,
        port=port,
        access_log=False,
        log_config=None,
        server_header=False,
        http="h11",
        ws="none",
        interface="asgi3",
        lifespan="off",
        proxy_headers=False,
        limit_concurrency=8,
        timeout_keep_alive=2,
        timeout_graceful_shutdown=3,
    )
    config.load()
    config.ssl = inbox.identity.context()
    listener = socket.create_server((ip, port), backlog=8)
    server = uvicorn.Server(config)

    def run():
        try:
            with listener:
                server.run(sockets=[listener])
        finally:
            inbox.stopping.set()
            inbox.runtime.phone_live.clear()

    thread = threading.Thread(target=run, name="phone-inbox", daemon=True)
    thread.start()
    until = time.monotonic() + 5
    while thread.is_alive() and not server.started and time.monotonic() < until:
        thread.join(0.02)
    if not server.started or not thread.is_alive():
        inbox.stopping.set()
        server.should_exit = True
        thread.join(4)
        raise ValueError("The phone receiver could not start.")
    return server, thread, listener.getsockname()[1]


class Receiver:
    """Windows only. Persist explicit opt-in, keeping private pairing material out of backups."""

    def __init__(self, runtime, pull_lock):
        self.runtime = runtime
        self.store = runtime.store
        self.pull_lock = pull_lock
        self.available = os.name == "nt" and not runtime.fixed_device
        self.lock = threading.RLock()
        self.path = self.store.path.with_suffix(self.store.path.suffix + ".phone.identity")
        self.current = None
        self.host = ""
        self.issue = ""

    def _persist(self, host):
        with self.store.transaction():
            self.store.set_setting("phone_address", host)

    @property
    def listening(self):
        """Fast dashboard indicator without enumerating network interfaces on each poll."""
        current = self.current
        return bool(current and not current[0].stopping.is_set() and current[2].is_alive())

    def _start(self, host, *, restoring=False):
        if not host or not _local(host) or host not in addresses():
            raise ValueError("Choose this PC’s private home network address.")
        if self.current is not None:
            raise ValueError("Pause the receiver before changing networks.")
        if self.path.exists() or restoring:
            identity = Identity.load(self.path)
        else:
            identity = Identity.create()
            identity.save(self.path)
        inbox = _Inbox(identity, self.runtime, self.pull_lock)
        try:
            server, thread, _ = _serve(inbox, host)
        except OSError:
            raise ValueError(
                f"Cannot open the receiver. Check the network and port {PORT}."
            ) from None
        self.current = inbox, server, thread
        self.host = host
        self.issue = ""

    def restore(self):
        if not self.available:
            return
        with self.lock:
            host = self.store.setting("phone_address")
            if host:
                try:
                    self._start(host, restoring=True)
                except (OSError, ValueError):
                    self.issue = "Receiver paused. Check the saved address and pairing on this PC."

    def stop(self):
        with self.lock:
            if self.current:
                inbox, server, thread = self.current
                inbox.stopping.set()
                server.should_exit = True
                # Uvicorn cancels open clients and drains its executor before Store.close().
                thread.join()
                self.current = None
            self.host = ""

    def status(self):
        with self.lock:
            if not self.available:
                return {"available": False}
            if self.current and not self.current[2].is_alive():
                self.stop()
                self.issue = "Receiver stopped. Check your home network and try again."
            return {
                "available": True,
                "host": self.host,
                "port": PORT,
                "addresses": addresses(),
                "receipt": self.store.setting("phone_receipt"),
                "issue": self.issue,
                **(self.current[0].state() if self.current else {}),
            }

    def change(self, action, host=""):
        with self.lock:
            if not self.available:
                raise ValueError("Use a Windows desktop to receive phone games.")
            image = None
            if action == "start":
                self._start(host)
                try:
                    self._persist(host)
                except BaseException:
                    self.stop()
                    raise
            elif action in ("pause", "revoke"):
                self.stop()
                self._persist("")
                self.issue = ""
                if action == "revoke":
                    Identity.create().save(self.path)
            elif action == "invite" and self.current:
                image = self.current[0].invite(self.host)
            elif action == "cancel" and self.current:
                self.current[0].cancel()
            else:
                raise ValueError("Enable the receiver first.")
            result = self.status()
            if image:
                result.update(qr=image, seconds=_INVITE_SECONDS)
            return result
