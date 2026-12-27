## Portable Windows kit

**Extract once, then double-click [Open PlyKeep.cmd](../Open%20PlyKeep.cmd).** The `plykeep-portable-<rev>.zip` includes its own 64-bit Python and dependencies. It runs offline without installing Python, using pip or changing Windows settings. Use a current x64 Windows PC with a browser and the [Windows Universal C Runtime](https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment?view=msvc-170), included in Windows 11.

### First use

1. Check the ZIP against its entry in the trusted `SHA256SUMS-<rev>.txt`. In PowerShell, use `Get-FileHash -Algorithm SHA256 -LiteralPath ((Read-Host 'ZIP path').Trim('"'))`. Stop if the values differ. A matching checksum detects transfer damage. It cannot establish who sent the package.
2. Use **Extract All** into a new, writable, private local folder with a short path, outside cloud sync. Keep the whole folder together. For an upgrade, [restore your games](#restore-your-games) **before first launch**.
3. Start the app and keep its console open. Choose **Explore an example** to try replay. See the [recording guide](../README.md) and [USB connection steps](windows-usb.md). Press **Ctrl+C** in the console to stop. The app saves your library in `.data` under the extracted folder. Retain a separate backup.
4. To pair an [Android phone](android.md), use **Sync an Android phone**. For a [configured Pi](pi.md#5-connect-and-copy-games), the supplied [sync shortcut](../Sync%20Pi%20Recorder.cmd) uses the Windows OpenSSH client. The desktop works without it. If local policy blocks PowerShell scripts, use the guide’s manual SSH tunnel and **Games → Pull from board**.

### Restore your games

1. In the original app choose **Activity → Full backup ZIP**. Select **Save checksum** and keep both downloads. The game ZIP is private and unencrypted. It includes all original phone and Pi snapshots already copied to the PC. The portable application ZIP contains no games. Close the original PC app before launching its replacement.
2. In the freshly extracted copy double-click [Restore PlyKeep Games.cmd](../Restore%20PlyKeep%20Games.cmd) **before opening the app**. Paste the full local path to your game backup ZIP. Open the matching `.sha256.txt` and paste the 64 characters when asked.
3. Confirm the reported game and recorder snapshot counts. Open PlyKeep and replay a familiar game. For wireless games check **Board readings** on both an early and a recent recording. Keep the old copy. If the destination already contains `.data`, use a fresh installation folder. [Manual and older backup recovery](offline-windows.md#restore-your-games)
4. When you decide to use the restored copy for play, enable **Sync an Android phone** on that PC and show a new pairing code. In the phone's **Sync** tab choose **Pair again** or **Scan pairing code**. Play a short practice game and check the saved game on Windows. The game backup excludes the receiver identity. Skip pairing when you are only rehearsing a restore.

### Optional analysis

Double-click [Add Stockfish.cmd](../Add%20Stockfish.cmd). Paste the local path to the original [Stockfish 19 universal Windows x64 ZIP](https://github.com/official-stockfish/Stockfish/releases/tag/sf_19) or type `DOWNLOAD` to fetch it from the official GitHub release. Press Enter at a blank prompt to cancel. The helper checks the archive, preserves the licence and source, and leaves existing installations in place. Restart the app after play.

To use a different trusted local UCI executable, close the recorder and start the extracted copy from PowerShell.

```powershell
& {
    $engine = (Read-Host 'Path to the engine executable').Trim().Trim('"')
    & .\runtime\python.exe -B -X utf8 -m dgtledger serve --open --engine $engine
}
```

### Build and maintain the portable kit

From the Git checkout, run `py -3.13 -B tools/portable_pack.py --fetch`. The builder reads committed files from `HEAD`, verifies pinned inputs and writes a fresh ZIP under `dist`. Omit `--fetch` to reuse the checked cache in `.local\portable-wheels`. Keep the printed revision and SHA-256. Rebuild for runtime or dependency updates. Replace the kit in a new directory and recover the games there.

The [CPython 3.14.11 Windows x64 embeddable ZIP](https://www.python.org/downloads/release/python-31411/) is pinned by SHA-256. Follow the Python Software Foundation’s [signature verification guide](https://www.python.org/downloads/metadata/sigstore/) when updating it. The only modification to the upstream runtime is `runtime\python314._pth`, which adds the vendored packages and app directory to the [isolated import path](https://docs.python.org/3.14/using/windows.html#the-embeddable-package). The binaries and `runtime\LICENSE.txt` are preserved. The portable launchers select `runtime\python.exe`.

The 21 wheel versions follow the Windows pack, including the phone receiver and a matching [CPython 3.14 pydantic-core extension](https://pypi.org/project/pydantic-core/2.50.5/#files). The builder verifies each archive and its [RECORD hashes](https://packaging.python.org/en/latest/specifications/binary-distribution-format/#the-dist-info-directory), then places the packages in `runtime\vendor`. See `deploy\requirements-portable.lock`, the individual `.dist-info` licences, the separate [pySerial notice](../deploy/notices/pyserial-3.5.txt) and [credits](credits.md).
