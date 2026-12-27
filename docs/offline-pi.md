## Offline installation on a fresh Raspberry Pi

Use the supplied Pi archive for **step 2** of the [Pi guide](pi.md). For an upgrade, [back up the existing recorder and keep its card](pi.md#updating-an-existing-recorder) before starting. Complete [step 1](pi.md#1-prepare-the-card-and-verify-the-pi) first, including independent SSH fingerprint verification and booting again with the board connected. Keep these instructions on the PC.

The [24 December 2026 Raspberry Pi OS Lite 64-bit manifest](https://downloads.raspberrypi.com/raspios_lite_arm64/images/raspios_lite_arm64-2026-12-24/2026-12-24-raspios-trixie-arm64-lite.info) lists Debian 13 Trixie's Python 3.13, `python3-venv` and `iproute2`. With these installed, no internet is needed on the Pi. For another Trixie image missing either package, run `sudo apt-get update` then `sudo apt-get install python3-venv iproute2` while connected. The archive includes the recorder, web UI, openings, service, diagnostic and 16 wheels. Games, credentials, Stockfish and the OS stay separate.

### Copy the supplied kit from Windows

Save this matching pair from the same release in one folder. Windows needs no Git or Python for the transfer.

- `plykeep-pi-<rev>.tar.gz`
- `SHA256SUMS-<rev>.txt`

The revision is the same 12 characters in both names. Keep the archive compressed. Use a trusted kit. The [SHA-256 check](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/get-filehash?view=powershell-5.1) detects mismatches. A receipt in the same folder cannot prove who produced the files.

Run this block in PowerShell. Replace `boardadmin@dgt.local` throughout with the verified login and host. At the path prompt, right-click the Pi archive in File Explorer, choose **Copy as path** and paste into PowerShell. The block checks the receipt before [copying](https://man.openbsd.org/scp.1) on the LAN. Save the displayed SHA-256 for the Pi prompt.

```powershell
& {
  $ErrorActionPreference = 'Stop'
  $path = (Read-Host 'Full path to the Pi .tar.gz').Trim().Trim('"')
  $pack = Get-Item -LiteralPath $path
  $name = $pack.Name
  if ($name -cnotmatch '\Aplykeep-pi-([0-9a-f]{12})\.tar\.gz\z') { throw 'Check the Pi filename.' }
  $receipt = Join-Path $pack.DirectoryName "SHA256SUMS-$($Matches[1]).txt"
  $digest = (Get-FileHash -LiteralPath $pack.FullName -Algorithm SHA256).Hash
  $rows = @(Get-Content -LiteralPath $receipt | Where-Object { $_.EndsWith("  $name") })
  if ($rows.Count -ne 1 -or $rows[0] -ne "$digest  $name") { throw 'Check the kit and receipt.' }
  Write-Host 'SHA-256 for the Pi'
  Write-Host $digest
  Push-Location -LiteralPath $pack.DirectoryName
  try {
    & "$env:SystemRoot\System32\OpenSSH\scp.exe" -F none -o StrictHostKeyChecking=yes -o UpdateHostKeys=no ".\$name" boardadmin@dgt.local:plykeep-pi.tar.gz
    if ($LASTEXITCODE -ne 0) { throw 'Transfer failed.' }
  } finally { Pop-Location }
  Write-Host 'Transfer complete'
}
```

### Install on the Pi

After **Transfer complete**, open a fresh PowerShell window and sign in.

```powershell
& "$env:SystemRoot\System32\OpenSSH\ssh.exe" -F none -a -o StrictHostKeyChecking=yes -o UpdateHostKeys=no boardadmin@dgt.local
```

On the Pi, paste this block into Bash. At the prompt paste only the 64-character digest from Windows. The Pi checks prerequisites and the archive before creating the service account or application directory. An existing installation stops the process.

```bash
(
  set -eu
  umask 022
  python3 -I -B -c 'import ensurepip, platform, sysconfig, venv
if platform.freedesktop_os_release().get("VERSION_CODENAME") != "trixie":
    raise SystemExit("Use Raspberry Pi OS based on Debian 13 Trixie.")
if sysconfig.get_config_var("SOABI") != "cpython-313-aarch64-linux-gnu":
    raise SystemExit("Use ARM64 and system Python 3.13.")'
  command -v ss >/dev/null || { echo "Install iproute2 first."; exit 1; }
  pack="$HOME/plykeep-pi.tar.gz"
  read -r -p 'SHA-256 from the trusted computer: ' expected
  [[ "$expected" =~ ^[[:xdigit:]]{64}$ ]] || { echo "Expected 64 hexadecimal characters."; exit 1; }
  printf '%s  %s\n' "$expected" "$pack" | sha256sum -c -
  for path in /opt/dgt-ledger /var/lib/dgt-ledger /etc/dgt-ledger.env \
              /etc/udev/rules.d/99-dgt-ledger.rules /etc/systemd/system/dgt-ledger.service \
              /etc/systemd/system/dgt-ledger-indicator.service; do
    if [[ -e $path || -L $path ]]; then
      echo "Found $path. Keep this card intact and install on a fresh one."
      exit 1
    fi
  done
  sudo useradd --system --user-group --home-dir /var/lib/dgt-ledger --no-create-home --shell /usr/sbin/nologin dgt-ledger
  sudo install -d -m 0755 -o "$(id -un)" /opt/dgt-ledger
  cd /opt/dgt-ledger
  tar -xzf "$pack"
  sha256sum -c SHA256SUMS --quiet
  python3 -m venv .venv
  .venv/bin/python -m pip --isolated --disable-pip-version-check install \
    --no-cache-dir --no-index --only-binary=:all: --require-hashes \
    --find-links wheels -r deploy/requirements-pi.lock
  .venv/bin/python -m pip --isolated check
  sudo -u dgt-ledger .venv/bin/python -B -m dgtledger ports
  echo 'Recorder software verified'
)
```

Only after **Recorder software verified**, continue at [step 3](pi.md#3-give-the-recorder-access-to-one-board) in the same Pi shell. If installation stopped, check the reported error. Leave any existing `/opt/dgt-ledger` in place. Never unpack another copy over it.

### Build a replacement from source

Only use this section if you need to build your own pack. From the Git checkout on Windows, run `py -3.13 tools/pi_pack.py --fetch`. On Linux use `python3.13 tools/pi_pack.py --fetch`. The generator packages committed `HEAD` into `dist/plykeep-pi-<12-character-commit>.tar.gz`. It prints the commit, SHA-256 and path. Keep those values. A standalone build does not create a separate receipt.

After [step 1](pi.md#1-prepare-the-card-and-verify-the-pi), use the following command from the checkout, substituting the exact filename and verified destination. On successful copy, follow [Install on the Pi](#install-on-the-pi) using the digest printed at build time.

```text
scp -F none -o StrictHostKeyChecking=yes -o UpdateHostKeys=no "dist/plykeep-pi-<rev>.tar.gz" boardadmin@dgt.local:plykeep-pi.tar.gz
```

The verified wheels remain in `.local/pi-wheels`. Omit `--fetch` to rebuild offline. Use a new output path, for example `py -3.13 tools/pi_pack.py --out dist/rebuilt.tar.gz`, and compare both SHA-256 values. If a cached wheel fails verification, use `--wheelhouse` with a fresh directory and fetch again.

### Where the wheels come from

The lock pins 15 published wheels by filename and SHA-256, checked against [PyPI release metadata](https://docs.pypi.org/api/json/). [Chess 1.11.2](https://pypi.org/project/chess/1.11.2/) publishes only source. The generator verifies its source archive and the [setuptools 84.2.1 wheel](https://pypi.org/project/setuptools/84.2.1/) against separate fixed hashes before building in a temporary directory. It standardizes ZIP metadata and line endings in the package metadata, regenerates [wheel checksums](https://packaging.python.org/en/latest/specifications/binary-distribution-format/) and checks the resulting wheel against the lock. [pip hash checking](https://pip.pypa.io/en/stable/topics/secure-installs/) verifies all 16 wheels again on the Pi.
