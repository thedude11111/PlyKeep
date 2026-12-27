## Offline recovery on Windows x64

Keep this installation ZIP together with its SHA-256, a **separate** [game backup](#restore-your-games) and the [Pi package](offline-pi.md) if you use a wireless recorder. The ZIP contains the desktop app, the Windows shortcuts, the [board checks](bench.html), [tray template](../hardware/tray.pdf) and 21 pinned dependency wheels including the phone receiver. It excludes games, USB logs, keys, Python and Stockfish.

### Install in a fresh folder

1. Prepare standard **CPython 3.13 x64** with the [Windows Python launcher](https://docs.python.org/3/using/windows.html) and `venv` support before going offline. On the target PC `py -3.13 -V` should show `Python 3.13.x`.
2. Compare the ZIP’s SHA-256 with the one saved at build time. In PowerShell, run `Get-FileHash -Algorithm SHA256 -LiteralPath (Read-Host 'Path to the ZIP')`. Use the full path without surrounding quotes. Stop if the values differ.
3. Choose **Extract All** and a short new local folder, such as `C:\DGT\Desktop`. Double-click **Install Offline.cmd** there. Wait for **Ready**. The installer checks files against `SHA256SUMS` and uses [pip’s local-only install](https://pip.pypa.io/en/stable/cli/pip_install/#examples) with [hash checking](https://pip.pypa.io/en/stable/topics/secure-installs/). It stops if `.venv` or `.data` already exists. If setup fails, keep the old folder intact and use another fresh extraction.
4. **Restore first** if you have a game backup. Otherwise double-click **Open PlyKeep.cmd**. Choose **Explore an example** to check the 13 half-moves. Follow the [Pixel guide](android.md) for phone recording or [Windows USB guide](windows-usb.md) for direct capture. A [configured Pi](pi.md#5-connect-and-copy-games) can also supply games using **Sync Pi Recorder.cmd**.

### Restore your games

**For current backups**, choose **Activity → Full backup ZIP**, then **Save checksum** on the original PC. Keep both files privately. In a new installation, double-click [Restore PlyKeep Games.cmd](../Restore%20PlyKeep%20Games.cmd) **before first launch**. Paste the full local path to your game ZIP and the matching 64-character SHA-256 from the checksum file. Compare the reported counts, open a familiar game and check **Board readings** on an early and a recent wireless recording. Keep the previous installation.

**For a rehearsal**, open PowerShell in the installation folder. The example restores into a new `rehearsal` folder on the same drive. Verify the saved counts, replay a game, then press **Ctrl+C** to close the extra server. Use a fresh name if the destination exists.

```powershell
& {
    $python = if (Test-Path -LiteralPath '.\runtime\python.exe') {
        '.\runtime\python.exe'
    } else { '.\.venv\Scripts\python.exe' }
    $zip = (Read-Host 'Path to the game ZIP').Trim().Trim('"')
    $digest = (Read-Host 'Saved game ZIP SHA-256').Trim()
    if ($digest -notmatch '^[A-Fa-f0-9]{64}$') { throw 'Check the saved checksum.' }
    & $python -B -X utf8 -m dgtledger recover $zip rehearsal --sha256 $digest
    if ($LASTEXITCODE) { throw 'Recovery stopped. Keep the old installation.' }
    $db = '.\rehearsal\ledger.sqlite3'
    & $python -B -X utf8 -m dgtledger --db $db verify
    if ($LASTEXITCODE) { throw 'Verification failed. Keep the original.' }
    & $python -B -X utf8 -m dgtledger --db $db serve --open --port 8770
}
```

**For a legacy desktop SQLite snapshot**, use the following only in a fresh installation. Preserve the matching `archives` directory separately. A database-only download cannot restore those Pi logs by itself.

```powershell
& {
    $python = if (Test-Path -LiteralPath '.\runtime\python.exe') {
        '.\runtime\python.exe'
    } else { '.\.venv\Scripts\python.exe' }
    $backup = (Read-Host 'Path to the desktop SQLite backup').Trim().Trim('"')
    if (Test-Path -LiteralPath '.data') { throw 'Use a fresh installation folder.' }
    & $python -B -X utf8 -m dgtledger --db $backup verify
    if ($LASTEXITCODE) { throw 'Backup verification failed.' }
    New-Item -ItemType Directory -Path '.data' -ErrorAction Stop | Out-Null
    & $python -B -X utf8 -m dgtledger --db $backup restore '.data\ledger.sqlite3'
    if ($LASTEXITCODE) { throw 'Restore failed. Keep the original backup.' }
    & $python -B -X utf8 -m dgtledger verify
}
```

Confirm `integrity_check` is `ok`. Before opening this restored desktop, copy the original `archives` folder into the new `.data` folder, retaining the original names, bytes and read-only attributes. Keep it beside `ledger.sqlite3`. Running SQLite restore on individual Pi files can change their bytes and break the verified links. Check the linked games in **Board readings** and save a new full ZIP.

The backup excludes the receiver identity. When switching to the restored installation, close the old PC app and [pair your phone again](android.md) with the new receiver. Confirm that a new practice game arrives. Keep the original pairing if you are only rehearsing a restore.

### Add the optional engine

Keep the [official Stockfish 19 universal x64 ZIP](https://github.com/official-stockfish/Stockfish/releases/tag/sf_19) separately. Double-click [Add Stockfish.cmd](../Add%20Stockfish.cmd) and paste its path, or enter `DOWNLOAD` for an online install. The helper verifies the archive against a fixed digest without changing Python packages. Restart the recorder after play to enable analysis. [Credits](credits.md)

### Build a replacement ZIP

From the **Git checkout**, run `py -3.13 tools/windows_pack.py --fetch`. The first build downloads verified [PyPI](https://docs.pypi.org/api/json/) files. It reuses the [Pi pack’s chess build](offline-pi.md#where-the-wheels-come-from) and platform-independent wheels, selecting the [Windows pydantic-core wheel](https://pypi.org/project/pydantic-core/2.50.5/#files) and adding [Colorama](https://pypi.org/project/colorama/0.4.6/#files). The phone receiver adds four pinned dependencies from `deploy/requirements-phone.txt`. The generated lock is `deploy/requirements-windows.lock` inside the ZIP.

Keep the printed commit, SHA-256 and path under `dist`. Only selected committed files from `HEAD` enter the ZIP. A second run with `py -3.13 tools/windows_pack.py --out dist\check.zip` uses the verified `.local\windows-wheels` cache offline. The same commit and build scripts should produce the same SHA-256. Choose a fresh output path each time.
