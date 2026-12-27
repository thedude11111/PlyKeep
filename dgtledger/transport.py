"""Single-board DGT USB transport. Port discovery never sends a probe.

The receiver must log raw bytes but ignore positions for the first 500 ms of
each connection and wait for a fresh dump. A firmware 4.2 board delivered
old field changes even after an initial dump. See the recordings here:
https://github.com/NSStudent/DGTSwiftSDK/blob/956d0ff500548fff62909af6b36f64c208b53eda/Documentation-en.md#hardware-quirks

DGT single-board link settings and command definitions:
https://github.com/jromang/picochess/blob/87d792edc547a59f88e5f7551fe25e016471efcb/test/dgtbrd-ruud.h#L83-L209
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable
from contextlib import contextmanager, suppress
from threading import Event
from time import monotonic

import serial
from serial.tools import list_ports
from serial.tools.list_ports_common import ListPortInfo

_FIELD_STREAM = b"\x44"
_DUMP = b"\x42"
_VERSION = b"\x4d"
_STALE_SECONDS = 10
_SELECTION_KEY = os.urandom(32)


def _name(info: ListPortInfo, *, by_path: bool = False) -> str:
    description = info.description
    # Linux pySerial falls back to "ttyUSB0" or "ttyACM0" without USB strings.
    # Only a pinned physical path lets us ignore that temporary device number.
    if by_path and description == info.name and not info.product and not info.interface:
        description = None
    return " ".join(filter(None, [description, info.product, info.manufacturer]))


def _devices() -> list[ListPortInfo]:
    try:
        return list(list_ports.comports())
    except (OSError, TypeError, ValueError) as exc:
        # pySerial 3.5 converts sysfs attributes to integers. Unplugging during
        # enumeration can leave a missing or incomplete string in that conversion.
        raise ValueError("Cannot list serial ports. Refresh and try again.") from exc


def _hint(info: ListPortInfo) -> bool:
    # Both modern CDC and older generic FTDI converters exist. A generic
    # FT232 (0403:6001) alone says nothing about the attached instrument.
    return (info.vid, info.pid) == (0x045B, 0x8111) or bool(
        re.search(r"\bDGT\b|digital game technology", _name(info), re.IGNORECASE)
    )


def _identity(info: ListPortInfo, *, by_path: bool = False) -> tuple:
    return (
        info.vid,
        info.pid,
        info.serial_number,
        info.location if not info.serial_number else None,
        _name(info, by_path=by_path) if not info.serial_number else None,
    )


def _selection(info: ListPortInfo) -> str:
    # Give the dashboard a stable choice for this process without disclosing
    # serial numbers or creating a device identifier usable across launches.
    data = repr((info.device, _identity(info))).encode()
    return hashlib.blake2s(data, key=_SELECTION_KEY, digest_size=16).hexdigest()


def ports(*, for_selection: bool = False) -> list[dict]:
    """List port choices. A hint is never authority to open a port."""
    choices = []
    for info in sorted(_devices(), key=lambda p: p.device):
        description = info.description or "Serial port"
        if info.serial_number:
            description = re.sub(
                re.escape(info.serial_number), "…", description, flags=re.IGNORECASE
            )
        choice = {
            "device": info.device,
            "description": description,
            "vid": info.vid,
            "pid": info.pid,
            "hint": _hint(info),
        }
        if for_selection:
            choice["selection"] = _selection(info)
        choices.append(choice)
    return choices


class _LinkError(Exception):
    """A reportable serial failure, distinct from a recorder callback error."""


@contextmanager
def _io(message: str):
    # Scope this narrowly. In particular an OSError from SQLite or a log
    # callback must reach the recorder, never start a serial reconnect loop.
    try:
        yield
    except OSError as exc:  # includes pySerial's SerialException
        raise _LinkError(message) from exc


def _selected(port: str, expected: tuple | None, selection: str | None = None) -> tuple[str, tuple]:
    # Only resolve the OS's stable Linux USB links. Pass the enumerated
    # device to pySerial, never an arbitrary path supplied by the client.
    alias = re.fullmatch(r"/dev/serial/by-(id|path)/[^/]+", port)
    try:
        if alias:
            port = os.path.realpath(port)
        available = _devices()
    except (OSError, ValueError) as exc:
        raise _LinkError("Cannot list serial ports. Retrying.") from exc
    for info in available:
        if os.path.normcase(info.device) != os.path.normcase(port):
            continue
        if alias and (
            info.vid is None or info.pid is None or not (info.serial_number or info.location)
        ):
            raise _LinkError("Waiting for USB identification. Retrying.")
        if not (
            info.vid is not None
            or _hint(info)
            or re.search("USB|FTDI", _name(info), re.IGNORECASE)
            or info.device.startswith(("/dev/ttyACM", "/dev/ttyUSB"))
        ):
            raise _LinkError("Select the USB board. This port has no USB identification.")
        # A COM number or tty name can be reassigned after a disconnect.
        # Keep device identity in memory only, out of the API and status log.
        identity = _identity(info, by_path=bool(alias and alias[1] == "path"))
        if (expected is not None and identity != expected) or (
            selection is not None and selection != _selection(info)
        ):
            raise _LinkError("Selected USB device changed. Reconnect the original board.")
        return info.device, identity
    raise _LinkError("Waiting for the selected USB port. Check the data cable.")


def _write(link: serial.Serial, command: bytes, on_write: Callable[[bytes], None] | None) -> None:
    with _io("Board command failed. Reconnecting."):
        if link.write(command) != 1:
            raise _LinkError("Board command was incomplete. Reconnecting.")
    if on_write is not None:
        on_write(command)


def _read_stream(
    link: serial.Serial,
    on_data: Callable[[bytes], bool | None],
    stop: Event,
    dump_request: Event | None,
    on_write: Callable[[bytes], None] | None,
) -> None:
    started = last_rx = monotonic()
    last_position = None
    stream_started = None
    last_request = None
    while not stop.is_set():
        now = monotonic()
        if now - last_rx >= _STALE_SECONDS:
            raise _LinkError(f"No board data for {_STALE_SECONDS} seconds. Reconnecting.")
        if last_position is not None and now - last_position >= _STALE_SECONDS:
            raise _LinkError(
                f"No valid full board reading for {_STALE_SECONDS} seconds. Reconnecting."
            )
        if stream_started is None and now - started >= 0.15:
            _write(link, _FIELD_STREAM, on_write)
            stream_started = monotonic()
        requested = dump_request is not None and dump_request.is_set()
        if (
            last_request is None and stream_started is not None and now - stream_started >= 0.65
        ) or (last_request is not None and now - last_request >= (0.25 if requested else 3.0)):
            _write(link, _DUMP, on_write)
            last_request = monotonic()
            if requested and dump_request is not None:
                dump_request.clear()
        with _io("USB connection lost. Reconnecting."):
            data = link.read(512)
        if data:
            last_rx = monotonic()
            valid = on_data(data)
            # The recorder has already validated the complete frame, including
            # piece codes and the startup quarantine. Clock and field packets
            # alone cannot confirm a fresh position. Raw consumers return None.
            if valid is True:
                last_position = last_rx
            elif valid is False and last_position is None:
                last_position = started


def run_serial(
    port: str,
    on_data: Callable[[bytes], bool | None],
    on_status: Callable[[str, str], None],
    stop: Event,
    *,
    selection: str | None = None,
    dump_request: Event | None = None,
    on_write: Callable[[bytes], None] | None = None,
) -> None:
    """Read the explicitly selected USB port until stopped or a callback fails.

    Connected means the link is open. Wait for a valid dump to establish
    a position. Have on_data return True for a fresh valid board dump and
    False otherwise to reconnect after ten seconds without one. Returning
    None selects only the silence timeout for a raw stream consumer.
    Set dump_request after a burst of updates to request an early
    snapshot. Requests coalesce. Idle refreshes continue every three seconds.
    on_write runs after each complete serial write. Wire it to Recorder.sent
    to gate board positions until after the first explicit request.
    """
    expected: tuple | None = None
    previous_error: str | None = None
    retry = 0.5
    if not stop.is_set():
        on_status("opening", "Looking for the selected USB board.")
    while not stop.is_set():
        attempt = monotonic()
        try:
            # A COM number may have changed hands even before this thread's
            # first open. Pin that first attempt to the choice from the UI.
            device, expected = _selected(port, expected, selection)
            with _io("Cannot open the port. Check permissions and close other board apps."):
                link = serial.Serial(
                    port=device,
                    baudrate=9600,
                    bytesize=serial.EIGHTBITS,
                    parity=serial.PARITY_NONE,
                    stopbits=serial.STOPBITS_ONE,
                    xonxoff=False,
                    rtscts=False,
                    dsrdtr=False,
                    timeout=0.05,
                    write_timeout=1.0,
                    exclusive=True,
                )
            try:
                if stop.wait(0.1):
                    break
                # Check again before writing in case the OS reused the name.
                if _selected(port, expected)[0] != device:
                    raise _LinkError("USB port changed while opening. Retrying.")
                # DGT P1.0 p14 describes a possible lost first command while
                # switching from bus to single-board mode on older boards.
                # Sacrifice a version response before risking the update stream.
                _write(link, _VERSION, on_write)
                previous_error = None
                on_status("connected", "USB port open. Waiting for a fresh board position.")
                _read_stream(link, on_data, stop, dump_request, on_write)
            finally:
                with suppress(OSError):
                    link.close()
        except _LinkError as exc:
            if stop.is_set():
                break
            if str(exc) != previous_error:
                previous_error = str(exc)
                on_status("disconnected", previous_error)
            if monotonic() - attempt >= 30:
                retry = 0.5
            stop.wait(retry)
            retry = min(8.0, retry * 2)
    on_status("stopped", "USB recording stopped.")
