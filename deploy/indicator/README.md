## Optional offline recording light

Add one [MonkMakes Raspberry Squid RGB](https://monkmakes.com/squid-single) to a [Zero 2 W with headers](https://www.raspberrypi.com/documentation/computers/zero.html), sometimes sold as Zero 2 WH. The Pi Hut listed [MNK00044B](https://thepihut.com/products/squid-rgb) at £4.30 on 26 December 2026, excluding delivery. Its [470 Ω resistors](https://monkmakes.com/downloads/datasheet_squid.pdf) limit each colour to 1.6–3.0 mA at 3.3 V. Physical operation still needs a bench test.

Watch for a repeating pattern about every two seconds. Short pulses last 0.12 seconds and long ones last 0.48 seconds.

| Squid light | Meaning | Action |
| --- | --- | --- |
| One short green pulse | The starting position matches. | Start the game. |
| Two short blue pulses | A game is open and the pieces match the saved score. | Continue playing. |
| One long red pulse | The service is starting, needs attention or has lost fresh data. | If it persists, check the dashboard and keep a written score. |
| Dark or steady | No confirmation. Darkness is normal during moves, before setup or after finishing. | Wait for the next pattern. Check the recorder if uncertain. |

Green can return after a reset while the previous game still has a draft to review. Blue describes the current position. Earlier gaps may remain. Check the dashboard after an interruption. The light cannot confirm shutdown or battery charge. Keep the Pi’s [own green light](https://www.raspberrypi.com/documentation/computers/configuration.html#raspberry-pi-zero-leds) available for power and microSD activity.

### Connect with power removed

First shut down Linux, confirm it has halted, then disconnect power and peripherals. Use the [last two pairs of physical header pins](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#pin-functions), at the far end from pin 1.

| Physical pin | Squid wire | Pi signal |
| --- | --- | --- |
| 37 | Red | GPIO26 |
| 38 | Green | GPIO20 |
| 39 | Black | Ground |
| 40 | Blue | GPIO21 |

Check alignment and keep all four leads clear of 5 V. The clock on 1–6 and shutdown button on 13–14 can stay connected. Leave out the Squid if a HAT, SPI1 or audio overlay already uses these signals. Keep the assembly [at least 1 m from the DGT board](https://www.digitalgametechnology.com/faq/home-use-e-boards/why-does-the-position-of-the-pieces-on-screen-not-match-with-the-actual-position-on-the-board). Reconnect the DGT to USB before connecting the bank to **PWR IN**.

### Install and check

Use the fixed USB recorder on Raspberry Pi OS Lite (Trixie) with the dashboard at 127.0.0.1 port 8765. A separate [unprivileged service](https://manpages.debian.org/trixie/systemd/systemd.exec.5.en.html) reads local status using system Python. It leaves the recorder’s permissions, USB and storage alone. Check that the `gpio` group can read and write [gpiochip0](https://gpiozero.readthedocs.io/en/stable/api_pins.html#lgpio). Run each command on the Pi and stop at the first error.

```bash
cd /opt/dgt-ledger/deploy/indicator
getent group gpio
ls -l /dev/gpiochip0
/usr/bin/python3 -I -B -c 'from importlib.util import find_spec; assert find_spec("gpiozero") and find_spec("lgpio")'
/usr/bin/python3 -I -B -m unittest discover -s .
```

If packages are missing, run `sudo apt-get install python3-gpiozero python3-lgpio` [while online](https://gpiozero.readthedocs.io/en/stable/installing.html) and repeat the checks. Expect six tests to pass using simulated pins. Then start the lamp.

```bash
sudo install -m 0644 dgt-ledger-indicator.service /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/dgt-ledger-indicator.service
sudo systemctl daemon-reload
sudo systemctl enable --now dgt-ledger-indicator.service
systemctl is-active dgt-ledger-indicator.service
```

Compare pulses with the dashboard. Pause between steps for the two-second polling interval. Set up the starting position, play e4, lift the e7 pawn for five seconds and replace it. Expect green, double blue, long red and double blue again. Finish a practice game with Wi-Fi off, reconnect and verify the PGN.

Green and blue require a full reading of the current position in the last five seconds and at least 256 MiB free. The light can stay dark after the last piece is placed until the next full reading confirms the position. An active draft or recorder error triggers red.

Disable only the lamp with `sudo systemctl disable --now dgt-ledger-indicator.service`. The recorder continues independently. Never unplug power based on this light alone.
