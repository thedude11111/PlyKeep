## PlyKeep

**Record a game on a real chessboard. Replay it later, down to the pieces you lifted.**

Connect a wooden DGT USB e-Board to an Android phone. The phone reads the board and can supply power over the same cable. Keep the score offline, show confirmed moves on a Windows PC over your own Wi-Fi, then review the game with Stockfish. No account or cloud service is required.

![PlyKeep on Windows showing the position after 9. h3 and the live move list from a simulated phone game](docs/live-board.png)

*The live board in a demonstration game. The phone keeps recording if the network drops.*

**Version 1.4.0-beta2** · [Android setup](docs/android.md) · [Windows portable kit](docs/portable.md) · [Hardware trials](docs/verification.md) · [Contribute](CONTRIBUTING.md)

### Get the beta

On the project's GitHub page, open **Releases** and expand **Assets** for the version you want. You can start with just the phone. For a live board and later analysis on the PC, get both files from the same release.

| Device | Download | First step |
| --- | --- | --- |
| Android | `plykeep-android-<revision>.apk` | Check the [phone requirements and signature](docs/android.md) before installing. |
| Windows x64 | `plykeep-portable-<revision>.zip` | Extract the whole ZIP to a new private folder. Open **Start here.html**. |

Compare the SHA-256 of each download with `SHA256SUMS-<revision>.txt`. **Upgrading from beta 1?** Back up your games first. Install the signed Android update over the existing app. On Windows, [restore the backup](docs/portable.md#restore-your-games) before starting the new copy. Keep the original folder until you have checked the scores and readings.

### Try it without a board

- **Android**. Open the app and select **Try a replay → Analyse game**. The sample stays out of the library. [See the phone replay](docs/phone-replay.png).
- **Windows x64**. Extract the complete `plykeep-portable-<revision>.zip` into a new folder. Double-click **Open PlyKeep.cmd**, choose **Explore an example** and try **Simulate board readings**. Add Stockfish separately for desktop analysis.
- **Source checkout**. With Python 3.13 on Windows, run `.\tools\setup_windows.ps1` in PowerShell, then open **Open PlyKeep.cmd**. For a local demo on Linux or macOS, run the following commands from the source root. Stop the server with **Ctrl+C**.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m dgtledger --db .data/demo.sqlite3 serve --open
```

For a source release, see the [Android build instructions](android/README.md) and [development guide](CONTRIBUTING.md). Check the published SHA-256 before installing a package. Keep game backups separate from software downloads.

### What has been tried

| Setup | Evidence |
| --- | --- |
| Wooden DGT USB-C e-Board and an Android phone | In earlier tests, the phone powered the board and sent games to Windows. This beta still needs a full game with the screen locked. |
| Android phone and Windows receiver | Simulated board traffic in an Android 17 emulator with a real Windows receiver, including a busy PC, network interruption, engine analysis and restore. |
| Direct USB on desktop and optional Raspberry Pi | Replays, simulated devices and Linux tests. Validate your board, cable, USB power and battery before trusting a session. |
| Other boards and phones | Compatibility reports welcome. No Bluetooth, iOS or other board family is claimed. |

PlyKeep is an independent project. It is unaffiliated with Digital Game Technology. The first driver targets the wooden DGT USB e-Board. There is still a cable between board and phone.

### Start on Android

[Install and connect the Android app](docs/android.md) · [Test a game with the phone locked](docs/bench.html#android)

Try **PlyKeep → Try a replay → Analyse game** before connecting hardware. Then unlock the phone and plug the DGT into its USB-C port with a data cable. Use the original DGT lead and a USB-C host adapter if needed. The phone acts as the USB host and must supply enough power for the board. Wait for **Ready to play**, record a short game and compare every move against paper. Check that the game reaches Windows with the screen locked before relying on live updates.

**To watch live on Windows**, pair once from **Sync an Android phone** on the PC and **Sync → Scan pairing code** on the phone. Open **Board** on Windows and leave **Sync → Share live board** on. The confirmed moves appear automatically. Use **Full screen** for a larger board.

**With the screen off**, PlyKeep tries to send a finished game immediately while the board is connected. After waking the phone, open **Sync → Play with the screen off** to compare USB activity, live replies and archive receipts. [Check a delay](docs/android.md#check-a-delay-while-locked) without changing a saved score.

To record an agreed result, choose **Finish game**. For an unfinished game, return the pieces to the start and wait for **Ready to play**. Choose **Disconnect** when done, then review on the phone with Stockfish Lite. The finished archive transfers separately. You can also use **Export full archive** and [Import Phone Games.cmd](Import%20Phone%20Games.cmd) with the desktop recorder stopped. The original phone copy stays in place.

### Start on this PC

1. Double-click [Open PlyKeep.cmd](Open%20PlyKeep.cmd). From source, run the Windows setup first. Keep the console open. Closing the browser leaves the recorder running. Press **Ctrl+C** in the console to stop after play.
2. With no board connected, select **Explore an example**. Use **← / →** to replay the queen sacrifice. Try **Analysis → Quick review**, then **Practice turning points** if available. **Simulate board readings** shows how sensor history is presented. This example is created only once and labelled separately.
3. Close other apps using the board. For the optional test of all 64 squares, start with the board empty. Plug in the original data cable, click **Refresh**, choose the new USB port and click **Connect board**. Set up the pieces. Compare all 32 with the screen and wait for **Ready to play**.
4. Play `1. e4 e5 2. Nf3 Nc6`. Look for **Recording** and four half-moves. Choose **Finish game → Draw → Finish and review**. Check the score and try **Export PGN**. For the first few games also keep a paper score.

[USB troubleshooting and optional 64-square check](docs/windows-usb.md) · [Printable board trials](docs/bench.html) · [Table card](docs/table-card.html) · [Wireless wiring and runtime calculator](docs/sidecar.html)

**On a new Windows x64 PC**, use the [portable kit](docs/portable.md). Extract into a fresh private folder, restore any game backup before first launch, then run the same shortcut. The [separate wheel kit](docs/offline-windows.md) requires an existing Python 3.13 installation.

### Recording at the board

- Set up the standard initial position with either player facing the USB connector. Once recognised, orientation stays with the game. The onscreen flip button changes only your view.
- If connected late, choose **Enter moves played** and supply the exact moves from the start. The final layout must match all 64 squares. Manually supplied moves have no sensor timestamps.
- For an agreed result, use **Finish game** or lift both kings together, then place them on the [two signal squares](https://worldrapidandblitz2024.fide.com/wp-content/uploads/2024/12/Technical-Meeting.pdf#page=9). Hold all pieces still for at least five seconds and wait for the saved game to appear. The recorder waits for a new full reading. Either king can be on either square. If a lift was missed, restore the last normal position before retrying or finishing manually. Check the recorded result before packing up.

| Result | Squares |
| --- | --- |
| White wins | d5 and e4 |
| Black wins | d4 and e5 |
| Draw | d4 and d5, or e4 and e5 |

A recognised checkmate or automatic draw ends the game. Returning all 32 pieces to the start can also close a recording. Wait for **Ready to play**. The recorder keeps the confirmed moves and marks **Board reset** with **No result** (`*` in PGN). Replacing pieces one at a time is fine. A legal move back to a repeated position still counts as play. If that was meant to end a game, use **Finish game**.

On Windows, **Games → Completed** shows played scores with a result and no outstanding warnings. **Board resets** includes short tests and longer unfinished games. A reset with ambiguous moves also appears under **Needs checking**. A later result entered in **Game details** stays with that game.

**Check board** means the sensor layout needs attention. Leave the pieces still. Complete any capture, promotion or castling. Choose **Check possible corrections** to confirm a takeback or supply the actual moves. The proposed score must be legal and match the physical board. A reconnect during a game leaves a warning in the archive.

If multiple moves pass between sensor readings, the recorder keeps possible continuations as a **Draft** where it can. A draft may be partial and even a unique match can have the wrong history. Compare it with the players’ score, then save a corrected copy. The original stays intact. Do not rely on reconstruction for long gaps, instant resets, or moves made while power is off. For lost history, see the [manufacturer recovery options and cautions](docs/research.md#what-to-do-if-the-recorder-misses-moves).

**Pause play during a USB or power outage.** The pieces can return to the same layout after several unseen moves. A perfectly legal recorded score can still be incomplete. Use **Board readings** and the paper score to find the gap. Games flagged for sensor gaps carry a `[DGTStatus "Sensor gap - verify moves"]` tag on PGN export. Other programs can ignore that tag. A Wi-Fi outage alone does not interrupt local USB capture.

### After play

- **Games** searches players, dates, events, notes and openings. In a game use **← / →**, **Home / End**, the move list or the evaluation graph. **Note or bookmark** attaches a comment to the selected position. A paused note stays in that tab only until saved.
- **Board readings** replays the recorded sensor positions, including lifts, corrections and gaps. A game copied over Wi-Fi uses the original phone or Pi snapshot retained alongside the desktop library.
- **Try moves** explores legal variations separately. Select a piece, then its destination, or use the keyboard. Evaluate a position with the local engine and use **Add line to note** to keep a variation. **Esc** returns to the recorded score.
- **Analysis** offers Quick or Deeper at 0.15 or 0.6 seconds per position. The graph is from White's perspective. A turning point is a newly allowed mate or a drop of at least 10 percentage points in estimated score when the engine recommends another move. The three largest drops appear first. Another immediate mate is shown as an equal alternative. Use **Practice turning points** to try your own move before revealing the saved suggestion. Search time and hardware can change the answer.
- **Games → Review games** runs Quick review on up to 12 selected games, 4,096 half-moves total. It uses the loaded list and current search. Examples, flagged scores, drafts, empty games and games with a review are excluded. Closing the browser leaves the local worker running. Cancelling, starting a game here or restarting the recorder stops the queue. Completed reviews stay saved. A disconnected PC cannot know a separate recorder has begun another game.
- **Export PGN** offers the score with personal notes, an optional engine-annotated version and the original source for imports. **Export games** saves confirmed games together or by played date. It ignores library filters. The source keeps its notes and analysis when you correct a copy.
- **Import PGN** reads UTF-8 standard chess main lines, including legal custom starts. Each file can contain up to 256 games, 2 MiB and 25,000 half-moves, with 2,048 half-moves per game. Use **Check a file with damaged games** for a preview before accepting the valid scores. Keep the original file.
- **Game details → Date** uses the recorder's local date at the start. Check it after offline Pi play. Use `????.??.??` for an unknown date and search **Undated** later. Browser timestamps display in the browser's time zone. Editing the date leaves sensor times intact. The recorder logs incoming clock reports when available, without requesting chess-clock times or downloading board memory.

### Make the connection wireless

The [Android recorder](docs/android.md) needs one data cable to the phone. Its battery and storage replace the external box. For a dedicated recorder that can stay with the board without a phone, use the Pi design below.

[**See the wiring diagram**](docs/sidecar.html) · [Parts checklist](docs/parts.md) · [A4 tray template](hardware/tray.pdf) · [Build notes](hardware/README.md)

One USB cable still connects the board to a nearby box. A protected USB power bank powers a Raspberry Pi Zero 2 W. Its USB host port powers the DGT and carries the sensor reports. The Pi stores games locally. Wi-Fi is for viewing and transfer, so the computer can be off while you play. Keep the electronics [at least 1 m from the sensing board](https://www.digitalgametechnology.com/faq/home-use-e-boards/why-does-the-position-of-the-pieces-on-screen-not-match-with-the-actual-position-on-the-board).

1. Follow [Pi setup](docs/pi.md) with the [offline application pack](docs/offline-pi.md) or an online install. For screen-free play you can add a [recording light](deploy/indicator/README.md) and a [battery-backed clock and shutdown button](docs/offline-controls.md).
2. Verify SSH access, then open the private forward described in the guide to check the board from a browser. Both web servers bind only to `127.0.0.1`. Do not expose them to the LAN or internet.
3. After the game, double-click [Sync Pi Recorder.cmd](Sync%20Pi%20Recorder.cmd) and enter the verified Pi login and hostname. Close any manual tunnel on port 8766 before running the helper. Alternatively, leave your manual tunnel open and choose **Games → Pull from board** on the desktop.
4. Review the imported game on the PC. Keep the original Pi archive until you've confirmed the whole score and copied a backup. [Play away from home](docs/away.md) covers offline sessions and the optional hotspot.

### Data and recovery

In Windows choose **Activity → Full backup ZIP → Save checksum**. Store both files separately from the PC, in a private location. The ZIP is unencrypted. It includes the desktop database and every phone and Pi snapshot in `.data\archives`, including conflicting or unfinished games. It excludes the app, engine and phone pairing credentials. A database-only download omits those external snapshots. On the Pi, use **Activity → Download backup** to save its database directly.

In a fresh Windows installation, run [Restore PlyKeep Games.cmd](Restore%20PlyKeep%20Games.cmd) **before first launch**. Give it the full path to your game ZIP and the 64-character SHA-256 in the saved checksum file. It refuses to replace an existing `.data` folder. Compare counts, replay a familiar game and check the linked phone or Pi recordings. When switching to the restored copy, close the previous PC app, enable the new receiver and [pair the phone again](docs/android.md). [Safe rehearsal and older backups](docs/offline-windows.md#restore-your-games)

Every changed Pi snapshot keeps the full history. Pull once per session to limit duplication and check **Activity** for storage. Nothing is automatically pruned. Keep the original recordings, protect private backups and check whether other software syncs the containing folder. Avoid copying a live SQLite file in File Explorer.

For a large backup, use the following in PowerShell in the Windows app folder. Choose a new ZIP path in an existing private local folder and keep the printed SHA-256. This avoids loading the whole ZIP in the browser.

```powershell
. {
    $python = if (Test-Path -LiteralPath '.\runtime\python.exe') {
        '.\runtime\python.exe'
    } else { '.\.venv\Scripts\python.exe' }
    $target = (Read-Host 'New game backup ZIP path').Trim().Trim('"')
    & $python -B -X utf8 -m dgtledger bundle $target
}
```

For a detailed incident record run `& $python -B -X utf8 -m dgtledger timeline .data\trace.jsonl` with the same interpreter. It includes received bytes, successful USB writes and correction events. Use `--db` before the subcommand to inspect a specific verified snapshot. The desktop database is `.data\ledger.sqlite3` and the Pi service uses `/var/lib/dgt-ledger/board.sqlite3`.

### Installation and evidence

- [Extract-and-run Windows kit](docs/portable.md) · [Offline Python 3.13 kit](docs/offline-windows.md) · [Offline Pi kit](docs/offline-pi.md)
- For a Git checkout on Windows with Python installed, run `.\tools\setup_windows.ps1`. For optional [Stockfish 19](https://github.com/official-stockfish/Stockfish/releases/tag/sf_19), double-click [Add Stockfish.cmd](Add%20Stockfish.cmd) and paste the full local path to the official universal x64 ZIP, or type `DOWNLOAD`. Restart the app after play.
- [Current alternatives and hardware research](docs/research.md) · [Third-party credits](docs/credits.md) · [Verification and its limits](docs/verification.md)

Software validation used simulated input, published board recordings, Android emulators and emulated Linux. Full-game live sharing, Pi boot, wireless range, battery life, indicator and tray still need physical testing. Use the [bench sheet](docs/bench.html) before trusting an important game.

### Licence and privacy

PlyKeep is licensed under [GNU GPL version 3 only](LICENSE). See [third-party notices](docs/credits.md) and [how to report a security concern](SECURITY.md). The app keeps your history and raw board readings on your own devices. Read [what pairing shares](PRIVACY.md) before connecting a shared PC. Never post a pairing code, backup, game database or unredacted trace in an issue.
