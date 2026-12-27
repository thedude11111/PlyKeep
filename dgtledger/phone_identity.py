"""Windows user-bound identity for the optional phone receiver.

Keep this file outside the portable ledger and its archives. A phone authenticates
the exact leaf certificate by its DER fingerprint before presenting its token.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import secrets
import ssl
import stat
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

_MAX_SIZE = 64 * 1024
_HOST = "dgt-ledger.local"


def _crypto():
    # The Pi and desktop users without phone sync do not need these packages.
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError:
        raise ValueError("Phone pairing needs the current PlyKeep Windows setup.") from None
    return x509, hashes, serialization, ec


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    """Windows DPAPI, current user only, without prompting or machine scope."""
    if os.name != "nt":
        raise ValueError("Saved phone pairing requires Windows.")
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    api = ctypes.WinDLL("crypt32", use_last_error=True, winmode=0x800)  # System32
    free = ctypes.WinDLL("kernel32", winmode=0x800).LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    operation = api.CryptProtectData if protect else api.CryptUnprotectData
    # Description, entropy, reserved and prompt arguments are all NULL.
    pointer = ctypes.POINTER(Blob)
    operation.argtypes = [pointer, *([ctypes.c_void_p] * 4), wintypes.DWORD, pointer]
    operation.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buffer))
    result = Blob()
    try:
        if not operation(
            ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)
        ):  # CRYPTPROTECT_UI_FORBIDDEN
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(buffer, 0, len(buffer))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            free(result.data)


class Identity:
    """Only explicit creation and saving can change the paired identity."""

    __slots__ = ("_certificate", "_password", "_private", "pin", "token")

    def __init__(self, certificate, key, token: str):
        _, hashes, serialization, ec = _crypto()
        if (
            not re.fullmatch("[a-f0-9]{64}", token)
            or not isinstance(key, ec.EllipticCurvePrivateKey)
            or certificate.public_key() != key.public_key()
        ):
            raise ValueError("Invalid pairing data.")
        now = datetime.now(UTC)
        if not certificate.not_valid_before_utc <= now < certificate.not_valid_after_utc:
            raise ValueError("Check the PC clock and pair the phone again if needed.")
        self.pin = certificate.fingerprint(hashes.SHA256()).hex()
        self.token = token
        self._certificate = certificate.public_bytes(serialization.Encoding.PEM)
        self._password = secrets.token_hex(32).encode("ascii")
        self._private = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(self._password),
        )

    @classmethod
    def create(cls) -> Identity:
        x509, hashes, _, ec = _crypto()
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, _HOST)])
        now = datetime.now(UTC)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(_HOST)]), critical=False)
            .add_extension(
                x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
            )
            .sign(key, hashes.SHA256())
        )
        return cls(certificate, key, secrets.token_hex(32))

    def context(self) -> ssl.SSLContext:
        """OpenSSL reads from a file, so give it only encrypted PKCS#8 plus the leaf."""
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            with tempfile.TemporaryDirectory(prefix="dgt-tls-") as directory:
                with tempfile.NamedTemporaryFile(dir=directory, delete=False) as pem:
                    pem.write(self._private)
                    pem.write(self._certificate)
                context.load_cert_chain(pem.name, password=self._password)
            return context
        except (OSError, ValueError):
            raise ValueError("Could not prepare phone TLS. Check temporary storage.") from None

    def save(self, path: Path) -> None:
        """Atomically publish the entire DPAPI-protected pairing in a private directory."""
        data = json.dumps(
            {
                "version": 1,
                "certificate": self._certificate.decode("ascii"),
                "key": self._private.decode("ascii"),
                "password": self._password.decode("ascii"),
                "token": self.token,
            }
        ).encode("ascii")
        try:
            sealed = _dpapi(data, protect=True)
            with tempfile.TemporaryDirectory(prefix=".pair-", dir=path.parent) as directory:
                staging = Path(directory) / "pairing"
                with staging.open("xb") as stream:
                    stream.write(sealed)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(staging, path)
        except OSError:
            raise ValueError("Could not save phone pairing. Check Windows and storage.") from None

    @classmethod
    def load(cls, path: Path) -> Identity:
        """Never silently replace a lost, inaccessible or damaged pairing."""
        if os.name != "nt":
            raise ValueError("Saved phone pairing requires Windows.")
        x509, _, serialization, _ = _crypto()
        from cryptography.exceptions import UnsupportedAlgorithm

        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError
            with path.open("rb") as stream:
                sealed = stream.read(_MAX_SIZE + 1)
            if not 0 < len(sealed) <= _MAX_SIZE:
                raise ValueError
            data = json.loads(_dpapi(sealed, protect=False))
            if data["version"] != 1:
                raise ValueError
            certificate = x509.load_pem_x509_certificate(data["certificate"].encode("ascii"))
            key = serialization.load_pem_private_key(
                data["key"].encode("ascii"), password=data["password"].encode("ascii")
            )
            return cls(certificate, key, data["token"])
        except (
            OSError,
            TypeError,
            ValueError,
            UnsupportedAlgorithm,
            AttributeError,
            KeyError,
            RecursionError,
        ):
            raise ValueError(
                "Cannot open phone pairing. Check the Windows account, clock and pairing file. "
                "Pair again if needed."
            ) from None
