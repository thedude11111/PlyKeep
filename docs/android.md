## Record with Android

**At the board you need the wooden DGT USB e-Board, an unlocked, charged phone and one data connection.** The phone replaces the Pi and power bank. It keeps the scores and raw readings locally. You can leave the PC off and play without Wi-Fi. A cable still joins the phone to the board.

[Android USB host mode](https://developer.android.com/develop/connectivity/usb/host) supplies bus power. [DGT specifies USB power](https://www.digitalgametechnology.com/products/home-use-e-boards/usb-e-board-walnut-in-gift-box) and a 1.8 m lead for its wooden USB-C board. Check that your phone supports USB host mode and can power the board. Test a longer session, reconnects and locked-screen behaviour with the [physical test](bench.html#android).

### Install and try a replay

The release APK supports [Android 9](https://developer.android.com/tools/releases/platforms) or later on ARM64 and x86-64. To record from USB you also need host support and enough power for the board.

1. Use a signed `plykeep-android-<revision>.apk` from a trusted release, or [build it yourself](../android/README.md). In PowerShell use `Get-FileHash -Algorithm SHA256 -LiteralPath ((Read-Host 'APK path').Trim('"'))` and check it against the trusted matching `SHA256SUMS-<revision>.txt`. Copy the APK to the phone's Downloads folder.
2. Open the APK in Files. Use Android's normal installation prompt. If allowed on your phone, grant temporary installation access only to the app opening this file. Turn that access off afterwards. Keep Play Protect enabled. Install only builds whose provenance you have checked. If Android or device policy blocks installation, keep the warning and use Windows while resolving it. See [Pixel app installation](https://support.google.com/pixelphone/answer/7391672?hl=en) and [Android developer verification](https://developer.android.com/developer-verification).
3. Open **PlyKeep → Try a replay**. Tap the last-position button to see checkmate. Try **Analyse game**, then tap the move that allowed mate. This example stays outside the library. A successful replay checks the app separately from the USB connection.

PlyKeep uses `org.plykeep.mobile`. If you tested a predecessor with a different app ID, keep that installation and its archive. A new app ID needs a new pairing. Install matching updates over the existing app. Export a full archive first. A signing mismatch is a reason to stop and check the build. **Uninstalling or clearing storage can erase the only copy of a game.** The app excludes its private records from Android cloud backup. Windows can import a phone archive. There is no restore-to-phone command.

If you have Android SDK Build Tools, run `apksigner verify --print-certs path/to/app.apk` with the path to your download. [Android's signature tool](https://developer.android.com/tools/apksigner) must report a valid signature. The signing certificate SHA-256 for the project's beta 1 and beta 2 APKs is `89c6682210a7074a811b7352a603f03f45f483d741284094c5c126e68fb416de`. The APK file hash changes with each build.

<img src="phone-replay.png" width="306" alt="PlyKeep's example after 3...Nf6. Stockfish finds mate in one with Qxf7." />

*Try stepping back one move from checkmate. Stockfish flags a mate in one. This screenshot shows the demo on an Android emulator.*

### Connect and record

1. Start on a non-metal table. Place the phone about 1 m away as a precaution based on [DGT's interference advice](https://www.digitalgametechnology.com/faq/home-use-e-boards/why-does-the-position-of-the-pieces-on-screen-not-match-with-the-actual-position-on-the-board). Use **Players** before the first move. Close any other apps that use the board.
2. **Unlock first.** Plug the board into the phone with a USB-C data cable. If the supplied DGT lead ends in a large USB-A plug, use a USB-C host (OTG) adapter on the phone. Try that combination if a direct USB-C cable fails. Start without a hub. [Android USB protection](https://support.google.com/android/answer/16778864?hl=en) may block new connections while locked.
3. Open PlyKeep if Android offers it, or tap **Check USB connection**. Select only the device that appeared when you plugged in the DGT. A generic FTDI or CDC ACM label can also belong to another instrument. Confirm **Connect**, allow USB access and enable alerts. Camera and local network permissions are for optional pairing.
4. Set up all 32 pieces in either orientation. Compare every piece and wait for **Ready to play**. Play `1. e4 e5 2. Nf3 Nc6`. Verify four half-moves. Open the reading age next to the status for firmware, received data and battery details.
5. When you know the result, use **Finish game → choose a result → Save game** before resetting. A detected checkmate finishes automatically. Look for **Game saved**. For a practice start or unfinished game, simply return the pieces to their original squares and wait for **Ready to play**. Check the score in **Games**.
6. After play choose **Disconnect** on the Board screen and unplug. Open **Last USB session** for duration and phone battery readings. For an important game, first complete the [locked-screen trial and interruption check](bench.html#android). Compare with a written score.

**When recording with the screen off**, leave the Android recording service running. Do not force-stop it. Check the USB recording notification after locking. A stationary phone can enter [Doze](https://developer.android.com/training/monitoring-device-state/doze-standby). If the app reports a pause, wait for a new reading and check the last moves against your scoresheet. Use **Keep screen on** for the next trial if recording pauses while locked. The app warns at 20% and 10% when battery notices are allowed. Those thresholds give no guarantee of remaining play time. Screen brightness, the clock, wireless radios and other apps also affect consumption.

**Clock** is a separate two-player tap clock. Choose **Time**, **Swap** if needed, then **Start**. Press your own side after moving. A move on the board does not press the clock. Leaving the clock screen can leave time running. Pause it when play ends. If the phone needs to stay far from the sensors, use a separate physical clock.

### Review on the phone

Disconnect USB, finish any open game and pause the tap clock. Choose **Games → a finished game → Analyse game**. Keep the review open. Leaving it can cancel an unfinished analysis. A completed review stays on the phone. Use **Show analysis** to return to it.

- The phone runs [Stockfish.js 19 Lite](https://github.com/nmrugg/stockfish.js/releases/tag/v19.0.2) offline. Its short searches use 15,000 nodes per position. Windows has a separate full Stockfish review. The two engines can disagree.
- Tap the graph or the move list. Positive evaluations favour White. The graph shows White's estimated score. A turning point opens the position **before** the selected move so you can compare the move played with the top suggestion. A drop in pp means percentage points of estimated score.
- Use **Save PGN** for the score or **Save annotated PGN** in a completed review for evaluations and comments. Both use the system file picker. Neither contains the raw sensor log. Resolve a flagged score on Windows before relying on analysis.

### Sync over home Wi-Fi

1. On this PC start [Open PlyKeep.cmd](../Open%20PlyKeep.cmd) and keep the console running. On another Windows x64 machine use the [matching portable kit](portable.md). The phone needs the same trusted home network. The PC can use Ethernet.
2. On Windows open **Sync an Android phone** from Board or Activity. Choose the PC's home IPv4 address, then **Enable receiver → Show pairing code**. Keep the code private. It works once and expires in two minutes.
3. On the phone, choose **Sync → Scan pairing code**. Allow camera and local network access. Android 17 can describe this as nearby devices. [Android explains this permission](https://developer.android.com/privacy-and-security/local-network-permission). Scan the PC screen, check the same IP address on both displays and tap **Pair**.
4. Pairing sends your history once play has ended. With USB connected, PlyKeep tries to send each new finished game and its readings immediately. If the receiver is busy, the app checks for another chance to send during capture, even with live sharing off. Android can defer background retries. An open game or unresolved draft can delay them. If Android defers a transfer, use **Sync archive now**. Confirm **Last archive receipt** on the phone and **Latest transfer** on Windows. Check **Games → Board readings** and compare the score. Windows keeps existing edits when there is a difference. The phone keeps its originals.
5. Open a verified game on Windows for **Analysis → Quick review** or **Deeper** after play. The Windows analysis is independent of the phone report. Save an annotated PGN to keep the phone evaluation in a portable form. Use **Activity → Full backup ZIP** and save the checksum separately.

The receiver is off until enabled. It remembers the selected address and listens on TCP 8767 when the PC app runs. The dashboard stays on the PC at `127.0.0.1:8765`. Only use the receiver on a trusted private network. Do not expose the ports to the internet. **Pause receiver** stops listening, retaining pairings. **Forget PC** stops automatic transfers on one phone. **Revoke all phones** on Windows ends all pairings. Use **Pair another phone** to add a second phone. Each phone remembers one PC.

### Check a delay while locked

1. Leave the PC receiver running and the phone on Wi-Fi. Play **1. Nf3 Nf6**, lock the screen, then play **2. g3 g6 3. Bg2 Bg7**. Wait for each move to settle. Lift both kings before placing either. Set them on **d4 and d5** and leave them still for at least five seconds. For this draw signal **e4 and e5** also work. Wait for the saved game before moving anything else.
2. Before waking the phone, check **Board** for the draw and **Games** for one new six-half-move score. The live reply confirms the position. A separate archive receipt confirms a saved transfer.
3. Wake the phone and open **Sync → Play with the screen off**. The last screen-off period of at least five seconds during capture stays in memory until replaced or the app exits. **USB reads** includes regular board snapshots. **Live PC replies** counts accepted live updates when sharing was on. The longest silence includes time up to wake-up. **Games queued** and **Archive receipts** appear when there was transfer activity. A single receipt can cover several games. The report checks whether the PC confirmed the last game queued during that interval. A matching reply after wake-up updates the report with the delay. Check **Games** on the PC if there is no matching receipt.
4. If you need help, tap **Copy test summary** and review the text before sharing it. It contains relative times, counters and power or network restriction indicators. It omits moves, names, addresses and pairing details. A power setting alone cannot establish what caused a delay.

If USB readings stop, pause play and check the last confirmed move. If USB continues and PC replies stop, check the PC receiver and Wi-Fi. Android may wait until wake-up to rejoin a lost network. The phone keeps its copy. If a transfer stays queued after reconnection, use **Sync archive now** once play ends.

Try the usual battery settings first. If delays persist on a Pixel, use **Sync → Open app info → App battery usage**, then tap the **Allow background usage** row to see **Unrestricted**. This optional change affects PlyKeep and can use more battery. Return to **Optimized** to undo it. Labels can vary by Android version. [Android power limits](https://developer.android.com/topic/performance/power/power-details) and [Low Power Standby](https://developer.android.com/reference/android/os/PowerManager#isLowPowerStandbyEnabled()) can still affect a locked phone.

### How the recorder handles resets

- Try **1. e4 e5**. Return either pawn to its home square. The phone can show **Checking reset** while it holds the last confirmed moves. Put the other pawn back. Once a full starting position is confirmed, **Ready to play** means you can begin another game.
- **Games** shows **Board reset** and **No result**. The moves and readings stay in the archive. Windows can filter for **Board resets**, **Completed** or **Needs checking**. A clean reset still allows analysis and PGN export. To add an agreed result later, use **Game details** on Windows.
- A reset gives no evidence of resignation or a draw. A legal return to an earlier position, such as both knights returning home, can be continued play. Returning a single piece may be a takeback. Use **Correct the score** to confirm a takeback if prompted.
- A missing reading, an uncertain final move or a position that cannot be explained by putting pieces away can still require review. Compare the score with **Board readings** on Windows. Older warnings remain with their original recordings.

### Watch the live board

After pairing, leave both apps running. Open **Board** on the PC. **Waiting for phone** means the Windows receiver is listening.

1. Leave **Sync → Share live board** on. It starts enabled for paired phones. Connect the DGT to the phone and start USB recording. Look for **Live on PC** on the phone.
2. Wait for **Ready to play**, then try **1. e4 e5 2. Nf3 Nc6**. Check the four half-moves, the highlighted last move and White to move on Windows. Use **Full screen** or flip the board for someone watching. No sync button is needed.
3. Give the recorder time to confirm each position. Pieces in the air do not become moves. If a score needs attention, check the phone. Make corrections and finish the game there. Only one phone at a time can show its board. A USB board connected directly to the PC takes priority.
4. If the network drops, keep recording on the phone. Windows marks a silent phone link paused after 15 seconds and removes the display after a minute. It catches up from the latest confirmed line when the phone reconnects. The full archive arrives separately after play. Check **Games** before starting a review.

To stop showing live moves while keeping finished-game transfers, switch off **Share live board**. When live sharing is on, the temporary view sends confirmed moves, recording status and the result to the paired PC. The temporary view is held in memory. Player details and raw readings travel with the finished archive.

### Transfer by file

Open **Games → Export full archive → Choose location** and keep `PlyKeep.sqlite3` in a private location. It includes names, unfinished games, raw readings and saved reviews. Copy the file to a local folder on Windows outside `.data`. Close the Windows recorder with **Ctrl+C** in its console, run [Import Phone Games.cmd](../Import%20Phone%20Games.cmd) in the intended installation and select your own archive. It imports finished games, preserves the exact file and skips duplicates. Finish any open game on the phone and export again. Keep your original until you have verified the PC library and its backup. The SQLite export and Windows backup ZIP are unencrypted.

### If something goes wrong

| What you see | What to do |
| --- | --- |
| No board listed | Unlock, reconnect, check the data cable and OTG adapter, then open **Connection help**. If Android sees an unsupported device, note the codes that appear only when the board is attached. They identify the USB layout without the serial number. |
| **Pause play**, a gap, or stale readings | Stop moving pieces. Reconnect while unlocked, leave the last position in place and wait for fresh readings. Compare the last moves with paper. Power loss can hide moves even if the pieces return to the same squares. |
| Missed start or different position | Use **Already playing? Enter moves** from setup, or **Correct the score** when offered. Supply actual moves such as `e4 e5 Nf3`. The result must match all 64 squares. Preserve an archive before repairing uncertain history. |
| Wi-Fi transfer waits | Finish the game. Check the PC app, permissions, address and local network. Guest isolation, a VPN or a firewall may block it. If the PC changed address, pause the receiver, select the new address and pair again. Use the file transfer if needed. |
| Switching phones | Export the old phone's full archive and verify it in Windows. Pair the new phone separately. Keep the old archive and its annotated PGNs. Windows remains the combined library. |
