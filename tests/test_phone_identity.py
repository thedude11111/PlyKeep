"""Receiver tests use new disposable identities and a loopback socket only."""

import hashlib
import os
import re
import secrets
import socket
import ssl
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from dgtledger import phone_identity
from dgtledger.phone_identity import Identity

windows = pytest.mark.skipif(os.name != "nt", reason="Windows user-scope DPAPI")


@pytest.fixture
def identity():
    pytest.importorskip("cryptography")
    return Identity.create()


def test_optional_crypto_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "cryptography", None)
    with pytest.raises(ValueError, match="Windows setup"):
        Identity.create()


def test_each_pairing_has_a_new_independent_token_and_pin(identity):
    other = Identity.create()
    assert all(re.fullmatch("[a-f0-9]{64}", value) for value in (identity.token, identity.pin))
    assert len({identity.pin, identity.token, other.pin, other.token}) == 4
    assert all(
        value not in repr(identity)
        for value in (identity.token, identity._password.decode("ascii"), "PRIVATE KEY")
    )


def _handshake(context, paired):
    """Check the real peer fingerprint, hostname and server authentication usage."""
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.load_verify_locations(cadata=paired._certificate.decode("ascii"))

    def serve(listener):
        with listener.accept()[0] as connection:
            connection.settimeout(5)
            with context.wrap_socket(connection, server_side=True) as secure:
                secure.sendall(b"x")

    with socket.create_server(("127.0.0.1", 0)) as listener, ThreadPoolExecutor(1) as pool:
        listener.settimeout(5)
        job = pool.submit(serve, listener)
        with (
            socket.create_connection(listener.getsockname(), timeout=5) as connection,
            client.wrap_socket(connection, server_hostname="dgt-ledger.local") as secure,
        ):
            assert hashlib.sha256(secure.getpeercert(binary_form=True)).hexdigest() == paired.pin
            assert secure.recv(1) == b"x"
        job.result(timeout=5)


def test_context_serves_the_pinned_leaf(identity):
    _handshake(identity.context(), identity)


@pytest.mark.parametrize("fail", [False, True])
def test_temporary_key_is_encrypted_and_removed_even_on_error(identity, monkeypatch, fail):
    files = []
    original = ssl.SSLContext.load_cert_chain

    def check(context, certfile, keyfile=None, password=None):
        assert keyfile is None
        path = Path(certfile)
        files.append(path)
        pem = path.read_bytes()
        assert pem.startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----")
        assert all(value not in pem for value in (password, identity.token.encode("ascii")))
        if os.name != "nt":
            assert path.stat().st_mode & 0o077 == 0
            assert path.parent.stat().st_mode & 0o077 == 0
        if fail:
            raise ssl.SSLError("Temporary storage failure")
        return original(context, certfile, keyfile, password)

    monkeypatch.setattr(ssl.SSLContext, "load_cert_chain", check)
    if fail:
        with pytest.raises(ValueError, match="temporary storage"):
            identity.context()
    else:
        identity.context()
    assert len(files) == 1
    assert not files[0].parent.exists()


def test_no_plaintext_fallback_off_windows(identity, tmp_path, monkeypatch):
    monkeypatch.setattr(phone_identity, "os", SimpleNamespace(name="posix"))
    path = tmp_path / "pairing"
    with pytest.raises(ValueError, match="requires Windows"):
        identity.save(path)
    with pytest.raises(ValueError, match="requires Windows"):
        Identity.load(path)
    assert not path.exists()


@windows
def test_dpapi_round_trip_then_explicit_repair(identity, tmp_path):
    path = tmp_path / "é pairing"
    identity.save(path)
    blob = path.read_bytes()
    assert all(
        value not in blob
        for value in (
            identity.token.encode("ascii"),
            identity._password,
            b"PRIVATE KEY",
            b"CERTIFICATE",
        )
    )
    saved = Identity.load(path)
    if not secrets.compare_digest(saved.token, identity.token):
        pytest.fail("The receiver token changed during save and reload.")
    _handshake(saved.context(), identity)
    replacement = Identity.create()
    replacement.save(path)
    assert Identity.load(path).pin == replacement.pin != identity.pin
    assert list(tmp_path.iterdir()) == [path]


@windows
def test_failed_publication_preserves_previous_pairing(identity, tmp_path, monkeypatch):
    path = tmp_path / "pairing"
    identity.save(path)

    def fail_replace(*_args):
        raise PermissionError

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(ValueError, match="save phone pairing"):
        Identity.create().save(path)
    assert list(tmp_path.iterdir()) == [path]
    assert Identity.load(path).pin == identity.pin


@windows
def test_unreadable_pairing_is_never_replaced(identity, tmp_path):
    path = tmp_path / "pairing"
    with pytest.raises(ValueError, match="Cannot open"):
        Identity.load(path)
    assert not path.exists()
    identity.save(path)
    contents = (
        path.read_bytes()[:16],
        phone_identity._dpapi(b'{"version": 2}', protect=True),
        b"x" * (64 * 1024 + 1),
        b"",
    )
    for damaged in contents:
        path.write_bytes(damaged)
        with pytest.raises(ValueError, match="Cannot open"):
            Identity.load(path)
        assert path.read_bytes() == damaged
