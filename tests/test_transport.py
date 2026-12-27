"""All OS discovery, serial I/O and time are replaced by disposable fakes."""

import itertools
from contextlib import closing
from threading import Event

import pytest
from serial import SerialException
from serial.tools.list_ports_common import ListPortInfo

from dgtledger import transport
from dgtledger.recorder import Recorder
from dgtledger.store import Store


def board(device="COM7", serial="PrivateID"):
    info = ListPortInfo(device, skip_link_detection=True)
    info.vid = 0x045B
    info.pid = 0x8111
    info.description = "USB Serial Device"
    info.serial_number = serial
    return info


class Cable:
    def __init__(self):
        self.info = [board()]
        self.time = 0.0
        self.deadline = 4.5
        self.stop = Event()
        self.statuses = []
        self.writes = []
        self.opens = []
        self.received = []
        self.closes = 0
        self.pending = []
        self.waits = []

    def wait(self, seconds):
        self.waits.append(seconds)
        self.time += seconds
        if self.time >= self.deadline:
            self.stop.set()
        return self.stop.is_set()

    def open(self, **kwargs):
        self.opens.append(kwargs)
        return self

    def read(self, size):
        self.time += self.opens[-1]["timeout"]
        if self.time >= self.deadline:
            self.stop.set()
        return self.pending.pop(0) if self.pending else b""

    def write(self, data):
        self.writes.append((self.time, data))
        if data == b"\x42":
            self.pending.append(b"\x86\x00\x43" + bytes(64))
        return len(data)

    def close(self):
        self.closes += 1

    def status(self, code, message):
        self.statuses.append((code, message))

    def receive(self, data):
        assert self.statuses[-1][0] == "connected"
        self.received.append(data)

    def run(self, port="COM7", *, on_data=None, on_status=None, on_write=None, request=None):
        transport.run_serial(
            port,
            on_data or self.receive,
            on_status or self.status,
            self.stop,
            dump_request=request,
            on_write=on_write,
        )

    @property
    def codes(self):
        return [code for code, _ in self.statuses]


@pytest.fixture
def cable(monkeypatch):
    usb = Cable()
    monkeypatch.setattr(transport.list_ports, "comports", lambda: usb.info)
    monkeypatch.setattr(transport.serial, "Serial", usb.open)
    monkeypatch.setattr(transport, "monotonic", lambda: usb.time)
    monkeypatch.setattr(usb.stop, "wait", usb.wait)
    return usb


def test_discovery_is_passive_and_does_not_disclose_device_ids(cable):
    generic = board("COM8")
    generic.vid, generic.pid = 0x0403, 0x6001
    branded = board("COM9")
    branded.vid, branded.pid = None, None
    branded.description = "DGT e-Board PRIVATEID"
    cable.info.extend([generic, branded])
    choices = transport.ports()
    assert [p["hint"] for p in choices] == [True, False, True]
    assert choices[0] == {
        "device": "COM7",
        "description": "USB Serial Device",
        "vid": 0x045B,
        "pid": 0x8111,
        "hint": True,
    }
    assert "privateid" not in str(choices).lower()
    assert not cable.opens


@pytest.mark.parametrize("change", ["serial", "location", "port"])
def test_dashboard_choice_pins_the_first_serial_open(cable, change):
    initial = cable.info[0]
    if change == "location":
        initial.serial_number = None
        initial.location = "bus-1"
    selection = transport.ports(for_selection=True)[0]["selection"]
    assert transport.ports(for_selection=True)[0]["selection"] == selection

    # A swap can happen after the HTTP handler checks, before the reader runs.
    if change == "port":
        cable.info = [board("COM8")]
    elif change == "location":
        initial.location = "bus-2"
    else:
        initial.serial_number = "Different"
    replacement = transport.ports(for_selection=True)[0]
    assert selection != replacement["selection"]
    transport.run_serial(
        replacement["device"], cable.receive, cable.status, cable.stop, selection=selection
    )
    assert not cable.opens and not cable.writes
    assert cable.codes == ["opening", "disconnected", "stopped"]
    assert "changed" in cable.statuses[1][1]


def test_startup_and_periodic_snapshots_preserve_raw_bytes(cable):
    stale = b"\x8e\x00\x05\x34\x00"
    cable.pending.extend([stale[:3], stale[3:]])
    cable.run()
    assert cable.codes == ["opening", "connected", "stopped"]
    assert cable.closes == 1
    assert len(cable.opens) == 1
    settings = cable.opens[0]
    assert settings["port"] == "COM7"
    assert settings["baudrate"] == 9600
    assert (settings["bytesize"], settings["parity"], settings["stopbits"]) == (8, "N", 1)
    assert not any(settings[key] for key in ["rtscts", "dsrdtr", "xonxoff"])
    assert 0 < settings["write_timeout"] <= 1
    assert [command for _, command in cable.writes] == [b"\x4d", b"\x44", b"\x42", b"\x42"]
    assert cable.writes[1][0] - cable.writes[0][0] >= 0.15
    assert cable.writes[2][0] - cable.writes[1][0] >= 0.65
    assert cable.writes[3][0] - cable.writes[2][0] == pytest.approx(3, abs=0.06)
    assert b"".join(cable.received[:2]) == stale
    assert cable.received[2:] == [b"\x86\x00\x43" + bytes(64)] * 2


def test_commands_are_journaled_immediately_after_each_completed_write(cable):
    journal = []

    def record(command):
        assert len(cable.writes) == len(journal) + 1
        assert cable.writes[-1] == (cable.time, command)
        if not journal:
            assert cable.codes == ["opening"]
        journal.append(command)

    cable.run(on_write=record)
    assert journal == [b"\x4d", b"\x44", b"\x42", b"\x42"]


def test_lost_first_command_and_old_buffered_fields(cable, tmp_path, monkeypatch):
    first = (
        b"\x86\x00\x43"
        + bytes.fromhex("08 09 0a 0c 0b 0a 09 08")
        + b"\x07" * 8
        + bytes(32)
        + b"\x01" * 8
        + bytes.fromhex("02 03 04 06 05 04 03 02")
    )
    e4 = bytes.fromhex("8e00053400 8e00052401")
    e5 = bytes.fromhex("8e00050c00 8e00051c07")
    cable.deadline = 2.3
    streaming = False

    def send(command):
        nonlocal streaming
        cable.writes.append((cable.time, command))
        if len(cable.writes) == 1:
            return 1  # A board leaving bus mode may ignore the first command.
        if command == b"\x44":
            streaming = True
            # Delayed stale frames would otherwise create a phantom game.
            cable.pending.extend([b""] * 7 + [first[:33], first[33:] + e4 + e5])
        if command == b"\x42":
            cable.pending.append(first)
            if streaming:
                cable.pending.append(bytes.fromhex("8e00053300 8e00052301 8e00050b00 8e00051b07"))
        return 1

    monkeypatch.setattr(cable, "write", send)
    with closing(Store(tmp_path / "delayed.db")) as store:
        rec = Recorder(store)

        def status(code, message):
            if code == "stopped":
                rec.tick(now=cable.time)
            rec.status(code, message, now=cable.time)

        cable.run(
            on_data=lambda data: rec.feed(data, now=cable.time), on_status=status, on_write=rec.sent
        )
        assert store.active()["moves"] == ["d2d4", "d7d5"]
        assert store.counts()["games"] == 1
        assert not rec.firmware


def test_dump_requests_coalesce_and_cannot_skip_the_settle_window(cable):
    request = Event()
    request.set()

    def ask_again(data):
        assert not request.is_set()
        cable.receive(data)
        if len(cable.received) < 4:
            request.set()

    cable.deadline = 2.5
    cable.run(on_data=ask_again, request=request)
    dumps = [when for when, command in cable.writes if command == b"\x42"]
    assert len(dumps) == 4
    assert dumps[0] - cable.writes[0][0] >= 0.5
    assert all(0.25 <= b - a < 0.32 for a, b in itertools.pairwise(dumps))
    assert not request.is_set()


@pytest.mark.parametrize("requested", ["COM3", "COM11", "", "../COM7", "loop://", "/dev/null"])
def test_never_falls_back_to_another_port_or_bluetooth(cable, requested):
    bt = ListPortInfo("COM3", skip_link_detection=True)
    bt.description = "Standard Serial over Bluetooth"
    cable.info.append(bt)
    cable.deadline = 30
    cable.run(requested)
    assert not cable.opens
    assert cable.codes == ["opening", "disconnected", "stopped"]
    assert cable.waits[:6] == [0.5, 1, 2, 4, 8, 8]
    assert max(cable.waits) <= 8


def test_stable_alias_opens_only_its_enumerated_usb_device(cable, monkeypatch):
    cable.info = [board("/dev/ttyACM1")]
    with monkeypatch.context() as patch:
        patch.setattr(transport.os.path, "realpath", lambda path: "/dev/ttyACM1")
        cable.run("/dev/serial/by-id/usb-PrivateID")
    assert [entry["port"] for entry in cable.opens] == ["/dev/ttyACM1"]
    assert "PrivateID" not in str(cable.statuses)


@pytest.mark.parametrize("failure", [TypeError, ValueError, OSError])
def test_disappearing_usb_attributes_before_and_during_open(cable, monkeypatch, failure):
    polls = 0

    def enumerate_ports():
        nonlocal polls
        polls += 1
        if polls in (1, 2, 4):
            raise failure("incomplete USB information for PrivateID")
        return cable.info

    monkeypatch.setattr(transport.list_ports, "comports", enumerate_ports)
    with pytest.raises(ValueError, match="Cannot list serial ports") as exc:
        transport.ports()
    assert "PrivateID" not in str(exc.value)
    cable.run()
    assert cable.codes == ["opening", "disconnected", "connected", "stopped"]
    assert "PrivateID" not in str(cable.statuses)
    assert cable.closes == len(cable.opens) == 2
    assert cable.writes[0][0] >= 1.5  # no commands while the identity was incomplete
    assert cable.received


@pytest.mark.parametrize("kind", ["ttyACM", "ttyUSB"])
@pytest.mark.parametrize(
    "changed",
    [None, "vid", "pid", "serial_number", "location", "product", "manufacturer", "description"],
)
def test_linux_by_path_can_survive_renumbering_only_for_same_device(
    cable, monkeypatch, kind, changed
):
    def unnamed(index):
        device = board(f"/dev/{kind}{index}", serial=None)
        if kind == "ttyUSB":
            device.vid, device.pid = 0x0403, 0x6001
        device.location = "1-1"
        device.description = device.name  # pySerial fallback when product and interface are absent
        return device

    old, new = unnamed(0), unnamed(7)
    if changed is not None:
        setattr(new, changed, 123 if changed in ("vid", "pid") else "Different")
    cable.info = [old]
    read = cable.read

    def renumber(size):
        if len(cable.opens) == 1:
            cable.info = [new]
            raise SerialException("Unplugged")
        return read(size)

    with monkeypatch.context() as patch:
        patch.setattr(transport.os.path, "realpath", lambda path: cable.info[0].device)
        patch.setattr(cable, "read", renumber)
        cable.run("/dev/serial/by-path/platform-usb-0:1:1.0")
    if changed:
        assert [entry["port"] for entry in cable.opens] == [old.device]
        assert "changed" in cable.statuses[3][1]
        assert [command for _, command in cable.writes] == [b"\x4d"]
    else:
        assert [entry["port"] for entry in cable.opens] == [old.device, new.device]
        assert cable.codes == ["opening", "connected", "disconnected", "connected", "stopped"]
        assert cable.received


def test_linux_alias_waits_for_usb_identity_before_pinning_or_opening(cable, monkeypatch):
    device = "/dev/ttyACM4"
    incomplete = ListPortInfo(device, skip_link_detection=True)
    complete = board(device)

    with monkeypatch.context() as patch:
        patch.setattr(transport.os.path, "realpath", lambda path: device)
        patch.setattr(
            transport.list_ports, "comports", lambda: [incomplete if cable.time < 0.4 else complete]
        )
        cable.run("/dev/serial/by-id/usb-PrivateID")
    assert cable.codes == ["opening", "disconnected", "connected", "stopped"]
    assert len(cable.opens) == 1 and cable.writes[0][0] >= 0.5
    assert cable.received


def test_no_write_if_usb_identity_changes_during_open(cable, monkeypatch):
    def switch(**kwargs):
        cable.info = [board(serial="Other")]
        return cable.open(**kwargs)

    monkeypatch.setattr(transport.serial, "Serial", switch)
    cable.run()
    assert cable.codes == ["opening", "disconnected", "stopped"]
    assert "changed" in cable.statuses[1][1]
    assert not cable.writes
    assert cable.closes == len(cable.opens) == 1


@pytest.mark.parametrize("new_serial", ["PrivateID", "Other"])
def test_unplug_retries_the_selected_board_only(cable, monkeypatch, new_serial):
    old_read = cable.read

    def unplug(size):
        if len(cable.opens) == 1:
            cable.info = [board(serial=new_serial)]
            raise SerialException("lost private id PrivateID")
        return old_read(size)

    monkeypatch.setattr(cable, "read", unplug)
    cable.run()
    assert cable.codes[:3] == ["opening", "connected", "disconnected"]
    assert "lost" in cable.statuses[2][1]
    assert "PrivateID" not in str(cable.statuses)
    if new_serial == "PrivateID":
        assert cable.codes[3:] == ["connected", "stopped"]
        assert cable.received
        assert cable.closes == 2
    else:
        assert "changed" in cable.statuses[3][1]
        assert not cable.received
        assert cable.closes == 1


def test_silence_forces_reconnect_even_when_write_succeeds(cable, monkeypatch):
    def no_response(data):
        cable.writes.append((cable.time, data))
        return 1

    monkeypatch.setattr(cable, "write", no_response)
    cable.deadline = 12
    cable.run()
    assert cable.codes == ["opening", "connected", "disconnected", "connected", "stopped"]
    assert "No board data" in cable.statuses[2][1]
    assert len(cable.opens) == cable.closes == 2
    assert not cable.received


@pytest.mark.parametrize(
    "traffic",
    [
        bytes.fromhex("8d 00 0a 21 23 45 02 34 56 0d"),  # Clock only.
        bytes.fromhex("93 00 05 04 02"),  # Firmware only.
        bytes.fromhex("8e 00 05 00 08"),  # Identical field repeated.
        b"\x86\x00\x43" + bytes(63) + b"\x7f",  # Invalid piece code.
        b"\x00\x03\x04",  # Unframed bytes.
        b"\x86\x00\x43" + bytes(64) + b"\x00",  # Dump invalidated in the same read.
    ],
    ids=["clock", "version", "field", "bad-piece", "noise", "invalidated-dump"],
)
def test_no_valid_position_during_play_times_out_and_recovers(
    cable, tmp_path, monkeypatch, traffic
):
    start = (
        bytes.fromhex("08 09 0a 0c 0b 0a 09 08")
        + b"\x07" * 8
        + bytes(32)
        + b"\x01" * 8
        + bytes.fromhex("02 03 04 06 05 04 03 02")
    )
    dump = b"\x86\x00\x43"
    e4 = bytes.fromhex("8e 00 05 34 00 8e 00 05 24 01")
    after = bytearray(start)
    after[52], after[36] = 0, 1
    times = {}
    cable.deadline = 14
    with closing(Store(tmp_path / "usb.db")) as store:
        rec = Recorder(store)

        def write(command):
            cable.writes.append((cable.time, command))
            if command == b"\x42":
                if len(cable.opens) > 1:
                    cable.pending.append(dump + after)
                elif not cable.received:
                    cable.pending.append(dump + start + e4)
                else:
                    cable.pending.append(traffic)
            return 1

        def receive(data):
            cable.receive(data)
            times.setdefault("start", cable.time)
            rec.tick(now=cable.time)
            return rec.feed(data, now=cable.time)

        def status(code, message):
            cable.status(code, message)
            if code == "stopped":
                assert rec.state()["phase"] == "recording"
                assert rec.game["moves"] == ["e2e4"]
                assert "Gap in sensor data" in rec.game["flags"]
            rec.status(code, message, now=cable.time)
            if code == "disconnected":
                times["gap"] = cable.time
                assert rec.state()["cells"] is None

        monkeypatch.setattr(cable, "write", write)
        cable.run(on_data=receive, on_status=status, on_write=rec.sent)
        assert cable.codes == ["opening", "connected", "disconnected", "connected", "stopped"]
        assert "No valid full board reading" in cable.statuses[2][1]
        assert times["gap"] - times["start"] == pytest.approx(10, abs=0.06)
        assert cable.waits == [0.1, 0.5, 0.1]
        rows = store.db.execute("SELECT raw FROM chunks ORDER BY id")
        assert [row[0] for row in rows] == cable.received


def test_timeout_before_first_position_and_bounded_retries(cable):
    cable.deadline = 83
    cable.run(on_data=lambda _: False)
    assert cable.waits[1::2] == [0.5, 1, 2, 4, 8, 8]
    assert len(cable.opens) == cable.closes == 6


@pytest.mark.parametrize("raw", [False, True], ids=["two-missed-polls", "legacy-raw-reader"])
def test_late_valid_dumps_and_raw_only_consumers(cable, raw):
    def intermittent(data):
        cable.receive(data)
        return len(cable.received) % 3 == 0

    cable.deadline = 31
    cable.run(on_data=None if raw else intermittent)
    assert len(cable.received) >= 10
    assert cable.codes == ["opening", "connected", "stopped"]


def test_busy_port_does_not_expose_os_error(cable, monkeypatch):
    def busy(**kwargs):
        raise SerialException("PrivateID OS error")

    monkeypatch.setattr(transport.serial, "Serial", busy)
    cable.run()
    assert cable.codes == ["opening", "disconnected", "stopped"]
    assert "Cannot open" in cable.statuses[1][1]
    assert "PrivateID" not in str(cable.statuses)


def test_short_write_closes_link_and_retries_without_data(cable, monkeypatch):
    monkeypatch.setattr(cable, "write", lambda data: 0)
    journal = []
    cable.run(on_write=journal.append)
    assert not journal
    assert cable.codes == ["opening", "disconnected", "stopped"]
    assert "incomplete" in cable.statuses[1][1]
    assert len(cable.opens) == cable.closes > 1
    assert not cable.received


@pytest.mark.parametrize("callback", ["on_status", "on_data", "on_write"])
def test_callback_io_errors_propagate_and_close_the_link(cable, callback):
    def failed(*args):
        if args[0] != "opening":
            raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        cable.run(**{callback: failed})
    assert len(cable.opens) == cable.closes == 1
    assert "disconnected" not in cable.codes


def test_non_discovery_type_errors_still_halt_recording(cable):
    def broken_callback(data):
        raise TypeError("decoder fault")

    with pytest.raises(TypeError, match="decoder fault"):
        cable.run(on_data=broken_callback)
    assert cable.closes == 1 and "disconnected" not in cable.codes


def test_stop_during_boot_never_writes(cable):
    cable.deadline = 0.01
    cable.run()
    assert not cable.writes
    assert cable.closes == 1
    assert cable.codes == ["opening", "stopped"]


def test_unknown_serial_number_pins_usb_location(cable, monkeypatch):
    device = board("/dev/ttyUSB0", serial=None)
    device.vid, device.pid = 0x0403, 0x6001
    device.location = "1-3"
    cable.info = [device]

    def unplug(size):
        device.location = "1-5"
        raise SerialException("USB unplugged")

    monkeypatch.setattr(cable, "read", unplug)
    cable.run(device.device)
    assert cable.closes == 1
    assert "changed" in cable.statuses[3][1]


def test_dump_request_survives_a_failed_write(cable, monkeypatch):
    request = Event()
    request.set()
    write = cable.write

    def fail_first(command):
        if command == b"\x42" and len(cable.opens) == 1:
            raise SerialException("broken")
        return write(command)

    def status(code, message):
        cable.status(code, message)
        if code == "disconnected":
            assert request.is_set()

    monkeypatch.setattr(cable, "write", fail_first)
    journal = []
    cable.run(request=request, on_status=status, on_write=journal.append)
    assert journal == [b"\x4d", b"\x44", b"\x4d", b"\x44", b"\x42"]
    assert cable.codes == ["opening", "connected", "disconnected", "connected", "stopped"]
    assert not request.is_set()
    assert cable.received


def test_absent_board_can_appear_after_startup(cable, monkeypatch):
    def available():
        return cable.info if cable.time >= 1.5 else []

    monkeypatch.setattr(transport.list_ports, "comports", available)
    cable.run()
    assert cable.codes == ["opening", "disconnected", "connected", "stopped"]
    assert cable.writes[0][0] >= 1.5
    assert cable.received
