## Offline clock and shutdown button

With the [Pi recorder](pi.md) already working, add a battery-backed real-time clock (RTC) for dated games away from Wi-Fi and a button to shut down Linux. This combination still needs a physical trial.

### Prepare while online

Use a [Zero 2 W with a presoldered 40-pin header](https://www.raspberrypi.com/documentation/computers/zero.html) (often sold as Zero 2 WH). Check the case leaves room for both plugs and protects the wiring. The [Adafruit PiRTC DS3231 #4282](https://www.adafruit.com/product/4282) needs a separate CR1220. Choose the normally open, momentary [MonkMakes Squid Button](https://monkmakes.com/squid-button), SKU00045B.

On Raspberry Pi OS Lite (Trixie), edit [`/boot/firmware/config.txt`](https://www.raspberrypi.com/documentation/computers/config_txt.html) with `sudo nano /boot/firmware/config.txt`. Ensure these settings appear once under `[all]`. Replace any existing `gpio-shutdown` line. The [button-only option](parts.md) uses GPIO3, which the clock needs.

```ini
[all]
dtparam=i2c_arm=on
dtoverlay=i2c-rtc,ds3231
dtoverlay=gpio-shutdown,gpio_pin=27
```

The [Pi overlays](https://github.com/raspberrypi/firmware/blob/master/boot/overlays/README) use BCM numbers. The shutdown overlay enables a pull-up. Pressing the button pulls GPIO27 low and sends a power-key event to [systemd-logind](https://manpages.debian.org/trixie/systemd/logind.conf.5.en.html). The settings take effect on the next boot.

### Fit with power removed

Run [`sudo poweroff`](https://www.raspberrypi.com/documentation/computers/getting-started.html#shutdown-options-from-the-command-line), let shutdown finish, then disconnect power and peripherals. Fit the cell following the holder polarity. Keep [coin cells](https://www.cpsc.gov/Safety-Education/Safety-Education-Centers/Button-Cell-Coin-Battery-Information-Center) inaccessible to children. Align the RTC and Pi mounting holes at the pin 1 end as in [Adafruit’s photos](https://learn.adafruit.com/adding-a-real-time-clock-to-raspberry-pi/wiring-the-rtc-2). An offset plug can damage both boards.

| [Physical header pins](https://github.com/gpiozero/gpiozero/blob/master/gpiozero/pins/data.py#L429-L436) | Connection |
| --- | --- |
| 1–6, first three pairs | PiRTC only. Pin 3 is SDA and 5 is SCL. |
| 7–12, next three pairs | Leave clear. |
| 13 and 14, seventh pair | One button socket on BCM27 (13), the other on ground (14). |

### Set and prove the clock

Connect a monitor and the DGT board before power. Boot online and run these checks over SSH.

```bash
cat /sys/class/rtc/rtc0/device/name
timedatectl status
systemctl is-active systemd-logind dgt-ledger.service
```

Require `ds3231`, the correct local date and time zone, [system clock synchronised](https://manpages.debian.org/trixie/systemd/timedatectl.1.en.html) and both services active. If the RTC is missing, check the overlay and power down before inspecting alignment. Once the checks pass, write the RTC in UTC. [`hwclock`](https://manpages.debian.org/trixie/util-linux-extra/hwclock.8.en.html) displays local time. If missing, run `sudo apt-get install util-linux-extra`.

```bash
sudo hwclock --rtc=/dev/rtc0 --systohc --utc
sudo hwclock --rtc=/dev/rtc0 --show --utc
```

1. Check the displayed time against an independent clock. Press and release once. Watch the console through the final power-off message. An SSH drop, blank screen or [Zero activity LED](https://www.raspberrypi.com/documentation/computers/configuration.html#raspberry-pi-zero-leds) alone cannot confirm a clean halt. If nothing happens, check `systemd-inhibit --list` and use `sudo poweroff`. GPIO27 cannot wake the Pi.
2. After confirmed halt, unplug the bank overnight. With Wi-Fi unavailable, set up the initial position, reconnect power and note the actual time. Allow startup, play `1. f3 e5 2. g4 Qh4#` slowly and let the final position settle.
3. Restore Wi-Fi without restarting. Check [previous boot logs](https://manpages.debian.org/trixie/systemd/journalctl.1.en.html) for a clean recorder stop if retained. Compare the latest `first_at` (UTC) with the observed boot time. [Pull the game](pi.md) and check its local PGN date, moves and `0-1` result. A correct clock after reconnecting can hide a failed cold start.

```bash
sudo journalctl -b -1 -u dgt-ledger.service -n 12 --no-pager
cd /opt/dgt-ledger
sudo -u dgt-ledger .venv/bin/python -B -m dgtledger --db /var/lib/dgt-ledger/board.sqlite3 runs | tail -n 12
```

**In the field**, finish play before pressing the button. It leaves bank power connected. The cell runs only the clock. This wiring gives Linux no low-charge warning or automatic shutdown on battery depletion. [Test runtime](sidecar.html#runtime) and reserve enough charge to regain console access if shutdown is uncertain. No fixed delay guarantees a safe unplug.
