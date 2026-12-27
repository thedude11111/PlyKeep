## Contributing to PlyKeep

The most useful first contribution is a short, reproducible recording from another board and phone combination. You can also test the desktop without owning a board.

### Report a hardware trial

1. Use a practice game with no real names. Start from the normal position and wait for **Ready to play**.
2. Play `1. e4 e5 2. Nf3 Nc6`. Signal a draw with the kings on d4 and d5. Wait for the result. Compare all four half-moves and the result with the PGN.
3. Reset, play one move, then return the pieces one at a time. Verify that the reset preserves the move with an unknown result and a new game can start.
4. If using Wi-Fi, lock the phone during a separate game. Check when moves and the finished archive appear. Confirm one game on the PC. Compare the USB and delivery information in **Sync → Play with the screen off** after waking.
5. Report the app version, board model, phone and OS, cable or adapter, the steps tried, what happened and what you expected. Mark untested steps. See the [full checklist](docs/bench.html#android).

Keep reports free of player information, account names, serial numbers, network details and pairing codes. Share a made-up move sequence instead of a database. Follow the [privacy guide](PRIVACY.md) and [security reporting instructions](SECURITY.md).

### Set up a development checkout

Use CPython 3.13 with pip 25.1 or newer. Run commands in the repository root. Windows can use `py -3.13 -m venv .venv` followed by `.venv\Scripts\Activate.ps1`. On Linux or macOS use `python3.13 -m venv .venv` and `. .venv/bin/activate`.

```sh
python -m pip install -r requirements.txt --group dev
python -m pip check
python -m pytest -q -rs tests deploy/indicator/test_indicator.py
python -m ruff check .
```

The main suite uses temporary databases, synthetic boards and loopback servers. Platform-dependent checks can skip. The following browser checks use an installed Chrome with a disposable profile and local fixtures. No phone or production archive is needed.

```sh
python -m tools.check_live_board
python -m tools.browser_check
```

For optional hardware captures, `python tools/check_recordings.py --fetch` fetches the public files described in [verification](docs/verification.md). For Android builds and tests, use the [Android guide](android/README.md). Raspberry Pi contributors can run `python tools/arm_check.py --fetch` with the specified Linux ARM64 Docker image already present. The container receives a fixture from the committed revision, with no host mounts or external networking.

### Make a focused change

- `dgtledger/` contains the rules, recorder, SQLite store, archive transfer and web dashboard. Keep the original readings when correcting a score. Flag uncertain histories and preserve unfinished games.
- `android/` owns the USB host, foreground service and phone UI. `tools/prepare_android.py` selects shared Python files. Do not hand-edit generated assets.
- `docs/` contains user guides. Rebuild `Start here.html` with `pwsh -NoProfile -File tools/build_handbook.ps1` on PowerShell 7.7 after changing a chapter. Run the same command with `-Check` to verify it.
- Include a test or a short verification procedure. For hardware reports, distinguish physical trials from emulators and replays. Include only material you have the right to contribute under the [project licence](LICENSE). Preserve upstream attribution and identify changes to third-party code.

### Prepare a release

Use a clean Git checkout, never a working installation. The kit builders read committed inputs. Run the checks above, inspect `git status --short` and review the [third-party notices](docs/credits.md). Test a fresh Windows install and restore using a synthetic game. Run the Android smoke test on a disposable emulator.

```sh
python tools/portable_pack.py --fetch
python tools/windows_pack.py --fetch
python tools/pi_pack.py --fetch
python tools/third_party_sources.py --fetch
```

The first command creates the Windows x64 portable ZIP. The second creates the separate Python 3.13 recovery kit. The last two prepare the Pi kit and matching third-party source. See [Android signing](android/README.md#signed-releases) for the APK.

Make a source archive from the exact release commit. Include all build scripts and notices. Offer the source ZIP and companion source alongside the binaries from the same release. Check the Stockfish network and python-chess source digests, the Android signer, the installer contents and the SHA-256 list. Include the build ID, supported hardware, manual checks and limitations in release notes. Do not publish any local worktree, private history, build cache, key, QR image, real game, log or backup.

Run `python -B tools/check_public.py dist` on the folder containing the exact downloads. The offline check looks inside nested packages for saved games, account paths and pairing data. Reports identify files by index so an offending filename stays private. Review any findings and resolve incomplete checks before publishing. Use `--include-upstream` to include third-party examples and build paths in the review. Inspect Git history, release notes, images and metadata separately. This check cannot recognise every personal detail or secret.
