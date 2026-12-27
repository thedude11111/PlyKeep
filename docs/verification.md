## What has been verified

**Earlier hardware trials.** An Android phone powered a wooden USB-C e-Board and sent games to Windows. Check your own setup with the [bench worksheet](bench.html) and keep a paper score until you can trust it.

### During beta 2 development

The desktop and Android recorder code replayed three public DGT recordings at seven read sizes. All 199 half-moves matched, including the orientations and exported scores. The phone recorder preserved the input bytes. Separate synthetic tests exercised a rook pausing during castling, early king signals, interrupted resets and a game starting during desktop analysis.

In a screen-off trial on a disposable Android 17 developer emulator, the PC saw all seven half-moves through checkmate. The test receiver refused the first archive as busy. It accepted the retry about a minute later while the screen remained off. The phone's report agreed with the PC. A second score with en passant and both castles survived a receiver outage and a board reset, with 14 half-moves and no result.

That trial used a simulated USB device, an emulator-only USB host declaration, permissive SELinux and a receiver on the host PC. It checks the app's recording and delivery paths. A physical phone can behave differently under real battery, USB and Wi-Fi conditions. Follow the [screen-off trial](android.md#check-a-delay-while-locked) before relying on this setup.

### First PlyKeep beta

A disposable Android 17 emulator with 16 KiB memory pages sent a seven-half-move checkmate through the pairing and sync code to a temporary Windows library. The test interrupted live delivery and made the receiver reject the first archive as busy. Live play recovered, the PC saved one game and the full backup restored all eight analysed positions and the matching board readings. The link used the emulator host bridge. No physical board or radio was involved.

A separate install of the signed beta on the same Android 17 emulator opened the example and found mate in one using the bundled Stockfish engine. The dashboard and the Android licence viewer were exercised with test data in Chrome. The public serial fixtures replayed 199 half-moves at seven read sizes plus three connection traces. The older experiments below describe the project before it was renamed. They provide background and do not certify this build on any phone.

### What to prove at the table

1. Try the [Windows connection](windows-usb.md). Record the firmware string, try the white-pawn square check on an empty board and verify all 32 pieces in both orientations.
2. Compare every move, capture, castle and result with your own scoresheet. Check **Board readings** as well as the exported PGN. Confirm the last move before signalling the result. Wait for the saved game.
3. Repeat on the [battery-powered Pi](pi.md). Observe a cold start, a long pause and a complete session without a Wi-Fi connection. Verify date, charge remaining, safe shutdown, reconnection, transfer and a restored copy.
4. A failure of the battery, USB link, storage or host can leave missing moves. The board's own memory after loss of power is uncertain. [Recovery options](research.md#what-to-do-if-the-recorder-misses-moves)

### Android recording and review

In an earlier test with a physical board, Windows received a draw signalled with the kings and saved the analysis. Delivery was delayed. The app did not record when the screen was off, so the cause remains unknown.

On Android 17, a separate emulator build ran the recording service with simulated USB traffic and a disposable Windows receiver. During forced deep idle, 1.2 showed a live draw on the PC and delivered the archive only after wake. The updated app delivered the same draw before wake with normal battery settings. In another trial the test PC was offline for about 27 seconds. With Wi-Fi still connected, the live position returned 0.75 seconds after the receiver restarted and the archive arrived in 1.29 seconds. These timings are individual observations.

In two trials with the emulator’s Wi-Fi radio disabled and then re-enabled, Android waited to rejoin the network until wake. The PC received each game about four seconds after wake, including the trial with live sharing off. All five trials preserved the six half-moves, the draw and every simulated field change without gaps or duplicate imports. Locked transfers still require a physical trial on this beta.

The first physical two-pawn reset kept the score but flagged the intermediate layout. In 1.2, a disposable Android 17 test journal reproduced the sensor changes in both pawn orders, started the next game and saved both scores without warnings. The test passed with 4 KB and 16 KB memory pages. Separate recorder tests checked both orientations, restoration of captured pieces, a pawn sliding home via an intermediate square, genuine takebacks, unresolved positions, partial packets, lost connections and drafts. The revised reset logic still needs a physical trial.

The live-board update was exercised with a simulated seven-half-move game on Android 17 and a temporary Windows receiver. The receiver deliberately missed the first move, recovered automatically and caught up again after sharing was turned off for one move. It received the checkmate and then cleared the display on disconnect. Windows matched all 675 simulated USB bytes, imported the new game once, reviewed eight positions and recovered the saved game and analysis from backup. A separate browser test covered rotation, full screen, stale positions, recovery and expiry. During an earlier physical trial, Windows received live moves and a completed game. The live view briefly went stale. The cause is unknown.

Use the [independent Android worksheet](bench.html#android). Verify phone power, idle time, locked play, reattachment, battery reserve and a real [Windows receipt](android.md). Keep another record until this works with your cable and board.

- The Android 17 software trials used two ordinary x86-64 emulators and a dedicated USB test image. The signed APK installed and ran on Android with 4 KB and 16 KB pages. The 16 KB image reported 16,384 bytes per page. Pixel-sized displays were emulated. ARM64 files were checked for package and native library alignment.
- A separate test build on the 16 KB image reopened a saved analysis after a cold app start in airplane mode without Wi-Fi. A second review and an annotated PGN export completed offline. All eight evaluations reopened on Windows. A running tap clock hid analysis. The signed app also reviewed its example. The three public game scores went through the APK interface and real Lite worker in desktop Chrome with a test bridge to the phone recorder. All 202 positions were annotated. Original scores and PGN agreed on 199 half-moves.
- The camera emulator read a temporary pairing code from a synthetic camera image. A receiver simulated a busy PC and eventually received the games. A separate job exercised immediate retry, incremental snapshots, Stockfish 19 on Windows and backup recovery. Two simulated phones with overlapping game numbers retained 80 distinct scores, a corrected copy, original traces and a review through ZIP recovery.
- A developer-only AOSP image with a temporary USB host declaration and relaxed SELinux enforcement accepted simulated FTDI and CDC ACM devices over loopback. The other emulators used normal enforcement. The test exercised Android USB code and foreground recording. It cannot establish physical power, RF interference, cable compatibility, home-network reachability or behaviour of the actual board firmware.
- In the USB test app, the first three games contained 7, 17 and 99 half-moves. The last game took 72 min 15 s from first to last move. Eleven checks found the screen asleep and the recorder wake lock held. The longest interval between position requests over those 99 half-moves was 3.094 s. The exported archive matched all 104,813 simulated bytes. The deliberate stall and unplug left two gaps in the second game. Windows skipped all three on repeat import and recovered all 100 positions of the long game's analysis from a backup. Interrupting a review on Android left no partial report. A new review saved all 100 positions.
- On the next two games, Android confirmed checkmate and then a draw on a reversed board. The emulator reported deep idle while the fifth game continued to 17 half-moves. The five-game export matched all 109,336 bytes from 1,928 reads and retained the earlier analysis. A separate test simulated a two-second suspension of the recorder, rejected a queued reply before a new handshake and kept the gap in the saved game.
- On the USB test image, an earlier signed build used Android's notification and one-time USB approval prompts. It captured checkmate during screen-off play, alerted at a simulated 19% charge, blocked engine advice during USB capture and saved a local analysis after disconnecting. The Android file picker exported all 1,822 bytes, four power observations and eight reviewed positions. The Windows import, duplicate check, independent analysis and backup recovery passed. Simulated charge levels tell us nothing about actual battery life.

### Software evidence

| Question | Observation | Limit |
| --- | --- | --- |
| Can the port be reused? | In Chrome, six simulated device swaps on the same COM number resulted in zero opens and zero writes to the replacement. The busy-port and unplug trials each recovered four half-moves and five Stockfish evaluations. | Windows may report identical details for two adapters. Confirm the newly appearing port yourself. |
| Can it read DGT byte streams? | Three published games, 199 half-moves and 461 positions at each of seven read sizes. Orientations, results and PGN matched. Three startup files passed. | The captures lack game timing. The test supplies a fresh reply after startup or a held signal. |
| Can it recover interruptions? | 222 replay interruptions covered every half-move in those games with a supplied fresh position. Seven deliberately ambiguous longer gaps produced five legal but incomplete scores with warnings and two drafts. | A position cannot prove the route taken to reach it. Check any correction with the players. |
| Can a result signal change? | Split messages, silence and a reply starting before the five-second mark kept the game open. The recorder waits for a fresh full reading and complete input. | A held but mistaken result can still be saved. Verify it. |
| Can it record without Wi-Fi? | A short Linux ARM64 pseudo-terminal trial kept all seven half-moves, five while the SSH tunnel was closed. A repeated pull added no duplicate. A second trial lasting nearly two hours is detailed below. | A closed tunnel simulates loss of access. Actual radio range, cable stability and Pi boot remain open. |
| Can the owner review a session? | Chrome and Edge 159 ran Stockfish 19 for two chosen games, 24 new evaluations, reload, annotated export, cancellation and a simulated first move. A 12-game trial kept all 60 positions and 688 legal suggested half-moves. | Search recommendations vary with time and hardware. |
| Can another PC recover the games? | Windows Python 3.13 → embedded 3.14 → 3.13 preserved three Pi snapshots byte for byte, their read-only flags, 27 linked readings, two reviews and Unicode notes. A mid-review backup retained the completed game and omitted the unfinished analysis. | Keep the original and a separate checksum. Opening a database alone cannot validate external recordings. |
| What happens if the card fills? | Three SQLite quota failures retained the preceding committed moves. The service reported a stopped recorder. A restart with space and a fresh reading recovered the simulated position with a warning. | A failed microSD card can behave differently. Preserve the sources and your manual score. |

[Game captures from dgtdriver](https://github.com/arnsholt/dgtdriver/tree/742c5f28c6377f94a371d2517f5e8b6033943913/src/test/resources) · [Startup captures from DGTSwiftSDK](https://github.com/NSStudent/DGTSwiftSDK/tree/956d0ff500548fff62909af6b36f64c208b53eda/Tests/DGTSwiftSDKTests/Fixtures) · [Official Stockfish release](https://github.com/official-stockfish/Stockfish/releases/tag/sf_19)

### Two games away from the PC

In a **116 minute 52 second rehearsal**, a simulated USB device played two known scores into the real recorder, once in each orientation. The Linux ARM64 environment ran under emulation with one CPU and 512 MiB. Its OpenSSH tunnel stayed closed for 80 minutes 44 seconds, then again for 29 minutes 21 seconds.

- The first pull during game two copied the finished game. The five half-moves already played in the second game stayed out of the desktop game list until it was finished. The test supplied a draw gesture in game one and left the second result open.
- Both exported scores matched all **156 half-moves**, including 28 captures, one en passant and four castling moves. The restored archive preserved all 163,328 received and 2,410 transmitted bytes. A repeated pull did not duplicate a game.
- The longest interval between full-board requests was 3.095 seconds. The whole test container peaked at 156.5 MiB. These figures describe this rehearsal. They do not predict battery life, card performance or behaviour on the physical board.

### Will a long game survive?

A separate simulated game ran for 156 half-moves on a rotated board, including 24 captures, both sides castling, two promotions, a simulated 31-minute pause and checkmate. The backup restored all 502 replay steps, a bilingual bookmark and evaluations of 157 positions. The long ending exposed two review problems. The corrected practice list returns to the decisive swings of 69.5, 29.8 and 11.1 percentage points. Both the app and the annotated PGN recognise the alternative immediate mate without claiming it beats the played checkmate.

### How long does analysis take?

On this Windows PC a single 57-half-move game from the published recordings took **8.9 seconds for Quick** and **33.6 seconds for Deeper** in Stockfish 19. Both reached all 58 positions, agreed on the preferred move in 47 of them and chose the same three positions for practice. Every suggested line was legal. This is one run of each mode on one game. Actual time and suggestions vary. Start with Quick, then try Deeper for a game you want to study closely.

### Scale and limits

- The integrated application in a previous test passed 933 tests on Windows plus 27 subtests. The Linux ARM64 suite passed 958 tests plus 27 subtests under emulation with one CPU and 512 MiB, peaking at 325,271,552 bytes for the whole test container. Windows skipped 31 Linux and restricted link cases. Linux skipped five Windows or optional GPIO cases. Both reported a deprecation warning for the development HTTP test client. The GPIO trials used mock pins.
- The 64-square guide observed all placements in both orientations. In one timed simulation it paused at g8 with 57 confirmed squares. The cause was not established. An instrumented replay passed. A deliberately disconnected browser reproduced the pause. The revised guide says to hold the pawn on the target and waits for a new full reading. Chrome and Edge both recovered at g8 and reached 64 of 64, including a rotated trial at three-second intervals in 202.2 seconds.
- The worksheet and folding card were checked at phone widths and in A4 print previews. Verify printed dimensions and tray fit yourself.
- A 12-hour simulated idle journal with one poll every three seconds and two reads per reply produced a 5.36 MiB final snapshot. Pulling each hour kept 35.09 MiB in 12 snapshots. Real use depends on firmware, clock traffic and how the OS groups reads. Pull once per session, keep earlier originals and plan for storage growth.

### Offline kits

An earlier portable Windows runtime passed a separate test run. A fresh folder recovered a simulated Pi game through `Restore PlyKeep Games.cmd`. Its 49 replay steps, a bilingual note and the original archive survived a second restore to Python 3.13. The separate Windows installer tested all 17 packages and Stockfish setup without internet access. The Linux ARM64 trial installed 16 wheels offline and exercised the server, transfer, PGN and recovery.

The subsequent square-guide change only affects the prompt when a reported pawn is waiting for confirmation. The browser checks cover that case. These trials used disposable data and simulated board traffic.

### Repeating the checks

The source checkout includes `tools/check_recordings.py --fetch` for hash-pinned public captures, `tools/endurance.py` for synthetic long trials, `tools/arm_check.py` for isolated ARM64 checks, and browser exercises. These are development tools. No private recording or board is required.

From a prepared checkout in PowerShell with development dependencies, Chrome and a verified local engine, run these separately. Only the public recording check needs external access.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests deploy/indicator/test_indicator.py
.\.venv\Scripts\python.exe tools\check_recordings.py --fetch
.\.venv\Scripts\python.exe -m tools.browser_check --engine
.\.venv\Scripts\python.exe -m tools.square_check --rotated
.\.venv\Scripts\python.exe -m tools.multi_review_check
```
