"""Run the Bash picker with simulated udev, no real ports, sudo or system settings."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Pi installer needs Linux and Bash")

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "pin_usb.sh"
ID = "by-id/usb-DGT_e-Board_ABCXYZ-if00"
NO_SERIAL = "by-id/usb-FTDI_FT232R_USB_UART-if00-port0"
PORT = "by-path/platform-3f980000.usb-usb-0:1:1.0-port0"
MOCK = r"""
id() { [[ $1 == dgt-ledger ]]; }
stat() {
    case $1 in
        -c) echo 0:0:644 ;;
        -Lc) if [[ $case == mode ]]; then echo dialout:666; else echo dgt-ledger:660; fi ;;
    esac
}
readlink() {
    [[ $3 == "$links"/* ]] || return 1
    case $3 in
        *DGT*) echo /dev/ttyACM1 ;;
        *) echo /dev/ttyUSB0 ;;
    esac
}
udevadm() {
    [[ $1 == info ]] || return 1
    if [[ $case == badsubsystem ]]; then echo SUBSYSTEM=block; else echo SUBSYSTEM=tty; fi
    if [[ $case == nonusb ]]; then echo ID_BUS=pci; else echo ID_BUS=usb; fi
    echo "DEVNAME=${2#--name=}"
    if [[ $2 == *ttyACM1 ]]; then
        echo "DEVLINKS=$links/$ID"
        echo ID_VENDOR_ID=045b
        echo ID_MODEL_ID=8111
        if [[ -e swapped ]]; then echo ID_SERIAL_SHORT=DIFFERENT; else echo ID_SERIAL_SHORT=ABCXYZ; fi
    else
        echo "DEVLINKS=$links/$PORT $links/$NO_SERIAL"
        echo ID_VENDOR_ID=0403
        echo ID_MODEL_ID=6001
    fi
    case $case in
        unowned) echo DEVLINKS=/dev/other ;;
        badid) echo ID_VENDOR_ID=extra ;;
        wrongnode) echo DEVNAME=/dev/tty8 ;;
    esac
}
sudo() {
    printf '%s\n' "$*" >> calls
    case $1 in
        -v) if [[ $case == swap ]]; then : > swapped; fi ;;
        udevadm)
            if [[ $case == late && $2 == trigger ]]; then : > swapped; fi
            [[ $case != "$2" ]] ;;
        -u) [[ $2 == dgt-ledger && $3 == test && $5 == "$links"/* && $case != "$4" ]] ;;
        mktemp|tee|chmod|ln|unlink)
            [[ ${!#} == "$PWD"/* ]] || return 1
            if [[ $case == race && $1 == ln && ${!#} == "$config" ]]; then
                echo previous > "$config"
            fi
            command "$@" ;;
        *) return 1 ;;
    esac
}
"""


@pytest.fixture
def run(tmp_path):
    # Substitute fixed directories before parsing. The restricted PATH has no
    # privileged commands. Exercise real exclusive ln, chmod and staging cleanup.
    source = SCRIPT.read_text(encoding="utf-8")
    targets = "readonly links=/dev/serial rulefile=/etc/udev/rules.d/99-dgt-ledger.rules config=/etc/dgt-ledger.env"
    assert source.count(targets) == 1
    script = MOCK + source.replace(
        targets, 'readonly links="$PWD/serial" rulefile="$PWD/rules" config="$PWD/config"'
    )
    commands = tmp_path / "commands"
    commands.mkdir()
    for name in ("mktemp", "tee", "chmod", "ln", "cmp", "unlink"):
        (commands / name).symlink_to(shutil.which(name))
    for item in (ID, NO_SERIAL, PORT, 'by-id/usb-"bad', "by-path/bad*"):
        path = tmp_path / "serial" / item
        path.parent.mkdir(exist_ok=True, parents=True)
        path.symlink_to("/dev/null")  # only for the character device check

    def invoke(reply="1\nPIN\n", *, case="", args=("--apply",)):
        return subprocess.run(
            [shutil.which("bash"), "-c", script, "mock", *args],
            cwd=tmp_path,
            env={
                "PATH": str(commands),
                "case": case,
                "ID": ID,
                "PORT": PORT,
                "NO_SERIAL": NO_SERIAL,
            },
            text=True,
            input=reply,
            capture_output=True,
            timeout=10,
            check=False,
        )

    return invoke


@pytest.mark.parametrize("choice,link,vid_pid", [("1", ID, "045b:8111"), ("2", PORT, "0403:6001")])
def test_preview_is_private_to_the_local_terminal(run, tmp_path, choice, link, vid_pid):
    result = run(choice + "\n", args=())
    assert result.returncode == 0 and "Preview only" in result.stdout
    assert vid_pid in result.stdout and f'SYMLINK=="serial/{link}"' in result.stdout
    assert NO_SERIAL not in result.stdout and "bad" not in result.stdout
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize("reply", ["", "\n", "0\n", "3\n", "01\n", "1+1\n", "1\n", "1\nY\n"])
def test_requires_a_number_then_confirmation_before_sudo(run, tmp_path, reply):
    assert run(reply).returncode
    assert not (tmp_path / "calls").exists()


@pytest.mark.parametrize(
    "case", ["swap", "nonusb", "badsubsystem", "unowned", "badid", "wrongnode"]
)
def test_rechecks_device_before_any_publication(run, tmp_path, case):
    assert run(case=case).returncode
    assert not (tmp_path / "config").exists() and not (tmp_path / "rules").exists()


@pytest.mark.parametrize("case", ["late", "mode"])
def test_changed_device_or_failed_permission_rule_cannot_be_activated(run, tmp_path, case):
    assert run(case=case).returncode
    assert (tmp_path / "rules").is_file() and not (tmp_path / "config").exists()


@pytest.mark.parametrize("case", ["verify", "control", "trigger", "-r", "-w"])
def test_retry_does_not_rewrite_rule_and_orders_checks_before_config(run, tmp_path, case):
    result = run(case=case)
    assert result.returncode and "Setup stopped" in result.stderr
    assert not (tmp_path / "config").exists()
    rule = tmp_path / "rules"
    original = rule.stat()
    assert original.st_mode & 0o777 == 0o644
    assert rule.read_text() == (
        f'SUBSYSTEM=="tty", SYMLINK=="serial/{ID}", ENV{{ID_VENDOR_ID}}=="045b", '
        'ENV{ID_MODEL_ID}=="8111", GROUP="dgt-ledger", MODE="0660"\n'
    )
    assert run("2\nPIN\n").returncode  # A different device cannot take over the first rule.
    result = run()
    assert result.returncode == 0 and "Board permissions verified" in result.stdout
    assert original.st_ino == rule.stat().st_ino
    config = tmp_path / "config"
    assert config.stat().st_mode & 0o777 == 0o600
    assert config.read_text() == f"DGT_DEVICE={tmp_path}/serial/{ID}\n"
    assert "udevadm trigger --settle --action=add /dev/ttyACM1" in (tmp_path / "calls").read_text()
    assert run().returncode
    assert not list(tmp_path.glob("rules.*")) and not list(tmp_path.glob("config.*"))


@pytest.mark.parametrize("path", ["rules", "config"])
def test_never_follows_existing_links(run, tmp_path, path):
    (tmp_path / path).symlink_to(tmp_path / "missing")
    assert run().returncode
    assert (tmp_path / path).is_symlink() and not (tmp_path / "missing").exists()


def test_racing_install_cannot_overwrite_config(run, tmp_path):
    assert run(case="race").returncode
    assert (tmp_path / "config").read_text() == "previous\n"
    assert not list(tmp_path.glob("config.*"))
