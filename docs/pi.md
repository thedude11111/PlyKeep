## A battery-powered recorder for the wooden USB e-Board

The Pi powers the DGT board through USB and stores games and USB logs on its microSD card. It records with the PC off and no Wi-Fi. After play, use a private SSH connection to copy games to Windows and review them with Stockfish.

The systemd unit and two example USB rules passed syntax checks on Debian 13. A separate emulated ARM64 trial installed the application offline, opened the dashboard and checked a backup. An OpenSSH trial kept recording from a simulated serial board through a tunnel outage. Actual Pi boot, battery life, piece detection and Wi-Fi still need a [bench trial](bench.html).

### Updating an existing recorder

Use a **second microSD card** for a new release. These instructions install a fresh recorder. Its game list starts empty.

1. Finish any open game and review outstanding moves on the old Pi. [Open the manual tunnel and pull the archive to Windows](#5-connect-and-copy-games). Check the score and **Board readings** for a recent game. The desktop imports only closed games. Leave the tunnel open for the next step.
2. On the [Pi dashboard](http://127.0.0.1:8766/), choose **Activity → Download backup** for the original recorder database. On the [PC](http://127.0.0.1:8765/), choose **Activity → Full backup ZIP** for your library and copied recordings. Select **Save checksum** after each download. Keep both backups and checksums private and [rehearse the Windows restore](offline-windows.md#restore-your-games).
3. Run `sudo poweroff` on the old Pi and confirm shutdown at the console before removing power. Label and retain the original card. [Prepare the spare card](#1-prepare-the-card-and-verify-the-pi) with a new hostname. Verify the new host fingerprint and pull a practice game before relying on the replacement.

### 1. Prepare the card and verify the Pi

1. On Windows, check that the [OpenSSH Client](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse) optional feature is installed. With no existing SSH key, run `ssh-keygen -t ed25519` in PowerShell. Choose a passphrase. Keep the default path only if unused. Never overwrite a key. [Windows key setup](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement)
2. In [Raspberry Pi Imager](https://www.raspberrypi.com/documentation/computers/imager.html), select **Zero 2 W → Raspberry Pi OS Lite (64-bit)**, [Debian 13 Trixie](https://www.raspberrypi.com/software/operating-systems/). Use a **spare** microSD card. Writing erases it. Set the correct country, time zone and 2.4 GHz Wi-Fi. Leave USB gadget mode off. Set an admin password for local login and `sudo`. Under **Remote access → Enable SSH → Use public key authentication**, select your Windows **.pub** file, normally `%USERPROFILE%\.ssh\id_ed25519.pub`.
3. Put the PC and Pi on the [same trusted LAN](https://www.raspberrypi.com/documentation/computers/remote-access.html) where devices can reach each other. Guest network isolation can block setup. The [supplied pack](offline-pi.md) needs no internet on a prepared Pi. This transfer still needs a temporary local connection. Once commissioned, recording works without Wi-Fi.

Use your chosen admin login and a fresh hostname in place of `boardadmin@dgt.local` throughout. If the name fails, get the Pi's LAN address with `hostname -I` at its console. Verify each address you use.

**First boot.** The [Zero 2 W](https://www.raspberrypi.com/documentation/computers/zero.html) has one USB data socket. With power off, insert the card, connect a mini-HDMI display and put a keyboard in the USB host adapter. Power through **PWR IN** last. After setup finishes, log in locally and get the [host fingerprint](https://man.openbsd.org/ssh-keygen.1#l) directly on the Pi.

```bash
ssh-keygen -l -E sha256 -f /etc/ssh/ssh_host_ed25519_key.pub
```

In Windows PowerShell, make the first connection **before** any transfer.

```powershell
& "$env:SystemRoot\System32\OpenSSH\ssh.exe" -F none -a -o HostKeyAlgorithms=ssh-ed25519 -o StrictHostKeyChecking=ask -o UpdateHostKeys=no boardadmin@dgt.local
```

Accept only if the entire **SHA256** fingerprint matches the Pi display. Stop on a mismatch or changed key and recheck locally. The Pi's host key identifies the recorder. Your Windows key identifies you. These commands [ignore custom SSH configuration](https://man.openbsd.org/ssh.1#F) and [require a verified host](https://man.openbsd.org/ssh_config.5#StrictHostKeyChecking) for later connections.

After login, run `sudo poweroff` on the Pi. Wait for the console to confirm shutdown, then remove power. Swap the keyboard for the DGT data cable using the micro-USB **host** adapter in **USB**. Apply regulated 5 V to **PWR IN** last. [Connecting USB after boot can restart a Zero](https://www.raspberrypi.com/documentation/computers/getting-started.html#raspberry-pi-zero-usb-devices). Follow the [wiring diagram and power checks](sidecar.html) and keep the electronics [at least 1 m away on a nonmetal table](https://www.digitalgametechnology.com/faq/home-use-e-boards/why-does-the-position-of-the-pieces-on-screen-not-match-with-the-actual-position-on-the-board).

### 2. Install the recorder

**With the supplied kit**, use the [offline pack instructions](offline-pi.md), then go to step 3. The Windows ZIP and Pi archive are separate. Install the Pi software once on a fresh system.

**Only for an online install from a Git checkout**, run this in PowerShell at the repository root. It sends committed files and leaves the desktop database behind.

```powershell
& {
  $ErrorActionPreference = 'Stop'
  $bundle = Join-Path $env:TEMP "dgt-ledger-$([guid]::NewGuid()).tar"
  git -c core.autocrlf=false archive --format=tar --output="$bundle" HEAD LICENSE NOTICE dgtledger/ deploy/ docs/sidecar.html docs/bench.html docs/table-card.html docs/credits.md requirements.txt
  if ($LASTEXITCODE -ne 0) { throw "Could not package this revision." }
  & "$env:SystemRoot\System32\OpenSSH\scp.exe" -F none -o StrictHostKeyChecking=yes -o UpdateHostKeys=no "$bundle" boardadmin@dgt.local:dgt-ledger.tar
  if ($LASTEXITCODE -ne 0) { throw "Transfer failed." }
  & "$env:SystemRoot\System32\OpenSSH\ssh.exe" -F none -a -o StrictHostKeyChecking=yes -o UpdateHostKeys=no boardadmin@dgt.local
}
```

On the Pi, run this in Bash. The admin owns the application files. The separate service account writes to its own state directory.

```bash
(
  set -eu
  test -r "$HOME/dgt-ledger.tar"
  for path in /opt/dgt-ledger /var/lib/dgt-ledger /etc/dgt-ledger.env \
              /etc/udev/rules.d/99-dgt-ledger.rules /etc/systemd/system/dgt-ledger.service \
              /etc/systemd/system/dgt-ledger-indicator.service; do
    if [[ -e $path || -L $path ]]; then
      echo "Found $path. Keep this card intact and install on a fresh one."
      exit 1
    fi
  done
  sudo apt-get update
  sudo apt-get install python3-venv iproute2
  sudo useradd --system --user-group --home-dir /var/lib/dgt-ledger --no-create-home --shell /usr/sbin/nologin dgt-ledger
  sudo install -d -m 0755 -o "$(id -un)" /opt/dgt-ledger
  cd /opt/dgt-ledger
  umask 022
  tar -xf "$HOME/dgt-ledger.tar"
  python3 -m venv .venv
  .venv/bin/python -m pip install --no-cache-dir -r requirements.txt
  .venv/bin/python -m pip check
  sudo -u dgt-ledger .venv/bin/python -B -m dgtledger ports
  echo 'Recorder software verified'
)
```

### 3. Give the recorder access to one board

Continue on the Pi after **Recorder software verified**. Use a dedicated Pi with a trusted OS image and verified recorder kit. Run the preview from the ordinary admin login. It reads [USB metadata](https://manpages.debian.org/trixie/udev/udevadm.8.en.html), leaves the board unopened and makes no changes.

```bash
bash /opt/dgt-ledger/deploy/pin_usb.sh
```

Select a number to preview a [stable link](https://github.com/systemd/systemd/blob/v257/rules.d/60-serial.rules). Press Enter to cancel. One device can appear more than once. Keep the list private because links can include serial numbers.

- Prefer `by-id` when the board has a unique serial number. Otherwise use `by-path` and reserve that physical socket for the board. Another adapter with the same USB IDs at that socket could match.
- Confirm the device, USB IDs and full link against the board you connected. IDs alone cannot identify a board. If uncertain, compare cold boots with and without the board, powering down between changes. If no usable links appear, check the host adapter, data cable, USB mode and serial driver.

To install, run the next command. **Check the displayed link again** because numbers can change. Type `PIN` only when the rule names your board. This changes its serial device group to `dgt-ledger` and reloads [udev rules](https://manpages.debian.org/trixie/udev/udev.7.en.html). The service stays out of the broader `dialout` group.

```bash
bash /opt/dgt-ledger/deploy/pin_usb.sh --apply
```

Proceed only after **Board permissions verified**. An interrupted setup can reuse its exact rule at `/etc/udev/rules.d/99-dgt-ledger.rules`. Resolve the reported problem and retry with the same link. The helper refuses to replace a different rule or an existing `/etc/dgt-ledger.env`. Stop and inspect those files if present.

### 4. Start on boot

```bash
(
  set -eu
  cd /opt/dgt-ledger
  sudo install -m 0644 deploy/dgt-ledger.service /etc/systemd/system/dgt-ledger.service
  sudo systemd-analyze verify /etc/systemd/system/dgt-ledger.service
  sudo systemctl daemon-reload
  sudo systemctl enable --now dgt-ledger.service
)
```

Set the pieces in their starting position. Allow a few seconds for startup. As the normal `boardadmin` login, run this read-only check without `sudo`. It checks the service, a single **127.0.0.1:8765** listener and the recorder's latest reading. It never opens the USB port.

```bash
python3 -I -B /opt/dgt-ledger/deploy/check_pi.py
printf 'Check result %d\n' "$?"
```

- **0** means ready or recording with a matching position. For a new installation, look for **Ready to play**. Compare the displayed date and time with an independent clock.
- **1** means attention needed. Follow the message about the board, storage or startup, then repeat the check.
- **2** means the check could not confirm a working recorder. Check the installation and inspect `sudo journalctl -u dgt-ledger.service -n 25 --no-pager` locally.

The app reconnects to the selected USB port. [Systemd](https://manpages.debian.org/trixie/systemd/systemd.service.5.en.html) restarts a failed process after 10 seconds. The private database is `/var/lib/dgt-ledger/board.sqlite3` in a [mode 0700 directory](https://manpages.debian.org/trixie/systemd/systemd.exec.5.en.html).

For games with the PC off, fit the [optional status light](../deploy/indicator/README.md) to a header-equipped Pi. One short green pulse means ready. Two blue pulses mean a game is open and the position matches the saved score. One long red pulse means check the recorder. A dark or steady light gives no confirmation. Check the dashboard after any interruption.

### 5. Connect and copy games

For play away from your router, see [offline play and optional hotspot setup](away.md). Keep the [folding table card](table-card.html) with the board.

**For the initial test and live view**, keep this [SSH forward](https://man.openbsd.org/ssh.1#L) running in desktop PowerShell. Use the same verified address. A key passphrase prompt is normal. If SSH exits or reports an error, stop and check the connection.

```powershell
& "$env:SystemRoot\System32\OpenSSH\ssh.exe" -F none -a -N -o StrictHostKeyChecking=yes -o UpdateHostKeys=no -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=2 -L 127.0.0.1:8766:127.0.0.1:8765 boardadmin@dgt.local
```

Open [the Pi recorder](http://127.0.0.1:8766/) on the desktop. For transfers, extract the [portable Windows kit](portable.md) or use the [Windows installer](offline-windows.md) and run [Open PlyKeep.cmd](../Open%20PlyKeep.cmd). After play, choose **Games → Pull from board → Pull archive** in the [Windows app](http://127.0.0.1:8765/). Use trusted machines. Keep both HTTP ports off the LAN and internet. Press **Ctrl+C** in the tunnel window to close it. If Wi-Fi drops, reopen the tunnel once connected.

**For a quick copy after play**, close the manual tunnel first. Double-click [Sync Pi Recorder.cmd](../Sync%20Pi%20Recorder.cmd), enter the verified login and host, and wait for the archive confirmation. It uses port 22, ignores custom SSH configuration and refuses unknown or changed hosts. [Batch mode](https://man.openbsd.org/ssh_config.5#BatchMode) needs a default key usable without prompting or a key already loaded in the [Windows SSH agent](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_keymanagement). If the key requires a prompt or [PowerShell blocks scripts](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_execution_policies?view=powershell-5.1), use the interactive tunnel and **Pull from board** above. Leave execution policy unchanged.

For a command-line pull over the open tunnel, run this in the desktop app folder in another window. Each pull archives a snapshot and imports only closed games. Replay the imported game and keep the original on the Pi. Avoid copying a live SQLite file directly. In the portable kit, substitute `.\runtime\python.exe` for `.\.venv\Scripts\python.exe`.

```powershell
.\.venv\Scripts\python.exe -m dgtledger pull --port 8766
```

**Archive management.** Pull once after a playing session. Each changed snapshot retains the full Pi history. Confirm finished scores and their **Board readings** on Windows. Keep the Pi’s originals and a private **Activity → Full backup ZIP** on the PC. A difference in the receipt can be a local edit. Both versions survive in the library and archived snapshot respectively.

The desktop warns on successful pulls at 75% of any limit. The limits are a 2 GiB snapshot, 10,000 games, 64 MiB of stored game data and 500,000 half-moves in closed scores. Slow storage or inadequate free space can prevent a transfer sooner. If warned, finish any live game, save a verified Pi backup, pull once more and rehearse the desktop restore. Retain the card intact and provision a fresh card for the next session.

### 6. Prove the recorder works at the board

1. Set up the initial position and compare every piece with the live view. Play `1. e4 e5 2. Nf3 Nc6`. Confirm four half-moves.
2. Close the tunnel and take the desktop offline. Play `3. Bb5 a6`, reconnect and verify all six half-moves. Choose **Finish game → Draw → Finish and review** in the Pi view. Pull the game, then **Export PGN** in Windows and compare it with your scoresheet.
3. Shut down cleanly, then try a cold boot with the Pi's Wi-Fi unavailable. Allow time for startup, play a short practice game and restore Wi-Fi. Compare the saved moves and date. The clock can synchronise later and hide a wrong start date. Correct **Game details → Date** (`YYYY.MM.DD`) and **Save details** on the Pi before pulling. If already imported, edit the Windows copy. Later pulls preserve desktop edits and flag differences. Original sensor times stay unchanged.
4. Moves during a USB or power outage may be unrecoverable. Check free space using `df -h /var/lib/dgt-ledger`. For shutdown, reconnect to the Pi and run `sudo poweroff`. Confirm shutdown at the console before disconnecting the bank. An SSH drop alone is inconclusive. For fully offline use, fit the [optional clock and shutdown button](offline-controls.md) or return to Wi-Fi with charge in reserve.

**If recording stops on a full card**, pause play and keep a paper score. The dashboard may still open. Preserve a Pi **Activity → Download backup** if there is room for the temporary copy. Once storage is available, restart with `sudo systemctl restart dgt-ledger.service`. Wait for a fresh full position and verify the score. A newly blue light cannot prove that all intervening moves were captured.
