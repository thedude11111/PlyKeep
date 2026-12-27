## Building PlyKeep for Android

The Android client and desktop recorder share a Python rules engine. The Java package namespace and Python module retain their historical names. The installable Android ID is `org.plykeep.mobile`. The debug ID adds `.bench` so you can try a build without replacing a release.

### Build from a clean checkout

Use a standard CPython 3.13, JDK 17, Gradle 9.6.0 and the [Android SDK](https://developer.android.com/tools). Accept the SDK terms yourself and install platform 37, build-tools 36.0.0 and platform-tools. Set `JAVA_HOME` and `ANDROID_HOME` for your tools and put Gradle on the path. The first build needs internet access to fetch dependencies.

On Windows with PowerShell, from the repository root, run the following commands. The desktop installer also prepares the dependencies for the optional receiver tests.

```powershell
py -3.13 -m venv .venv
.\tools\setup_windows.ps1
$env:DGT_PYTHON = (Resolve-Path '.venv\Scripts\python.exe').Path
& $env:DGT_PYTHON -B tools/prepare_android.py --fetch
gradle -p android --console=plain app:assembleDebug host:test app:testDebugUnitTest
```

On Linux or macOS with the same SDK, try the following from the checkout.

```sh
python3.13 -m venv .venv
export DGT_PYTHON="$PWD/.venv/bin/python"
"$DGT_PYTHON" -m pip install -r requirements.txt
"$DGT_PYTHON" -B tools/prepare_android.py --fetch
gradle -p android --console=plain app:assembleDebug host:test app:testDebugUnitTest
```

The result is `android/app/build/outputs/apk/debug/app-debug.apk`. Use a disposable device or emulator. The minimum is Android 9 (API 28) on ARM64 or x86-64. A physical board needs USB host mode, adequate power and a working data cable. The [hardware checklist](../docs/bench.html#android) is separate from the emulator tests.

`tools/prepare_android.py` checks pinned hashes for the USB driver, chess package, Lite engine and licence before adding them to `android/generated/`. It renders the pieces from the verified chess wheel. A second run can omit `--fetch`, and Gradle can use `--offline` once its dependencies are cached.

### Signed releases

The Windows release helper uses PowerShell 7.4 or newer, a clean Git checkout and the virtual environment above. It expects a toolchain folder containing `jdk/bin/java.exe`, `gradle/bin/gradle.bat` and `sdk/`. The default is `.local/droid` in the checkout. Use `-ToolchainPath` for another location. It keeps Gradle and Android caches in that folder. For an unsigned build on any supported development OS use `gradle -p android app:assembleRelease app:lintRelease`.

Only for the **first** signed release of your own distribution, run

```powershell
pwsh -NoProfile -File tools/build_android.ps1 -FirstSigningKey -Fetch
```

For updates, omit `-FirstSigningKey` and keep the same signer. The default identity folder is `%LOCALAPPDATA%\PlyKeep\signing`. A release maintainer can select an existing location with `-SigningDirectory`. The password is protected by Windows for the originating user. Keep recovery material private and outside the project. Never attach signing files to an issue or put them in a release.

The helper builds and lints the release, runs the host and Android unit tests, checks the packaged assets and both ABIs, verifies alignment and signs the APK. The file in `dist/` includes the Git revision. Use `-Candidate` for a separate output in the toolchain's `candidates/` folder. Review [release instructions](../CONTRIBUTING.md#prepare-a-release) before distributing any package.

Release 1.4.0-beta2 uses version code 6, up from 5 for beta 1. A build with a different application ID installs separately and has a separate archive and pairing. Android requires a matching signer for updates. Back up before updating and stop on a signing error. Removing the app or clearing storage can erase the only copy of a game.

### Locked play

The connected-device service owns the USB session and a renewable partial wake lock. The archive queue records each new finish before scheduling a background retry. During USB capture the file worker attempts delivery immediately, including when live sharing is off. If the receiver stays busy, a single delayed check can retry a pending archive after about one minute of active capture. The persisted Android job remains available after a restart. A refusal or missing permission needs attention. The live sender observes Wi-Fi availability, idle exit and screen wake. New moves can shorten a long retry delay after an outage. It still requires a fresh recorder state and a pinned PC connection.

The last screen-off report stays in process memory. It matches a verified receipt to the last queued game and distinguishes a reply during the interval from one received later. Copying the summary includes only counts, elapsed timings and power or network restriction indicators. The settings link opens the app details page and requests no new permission. See [the locked trial](../docs/android.md#check-a-delay-while-locked).

### Disposable emulator bench

The debug app **PlyKeep Bench** uses `org.plykeep.mobile.bench` and the instrumentation package uses `org.plykeep.mobile.bench.test`. The signed release uses `org.plykeep.mobile`. Bench tests create synthetic scores in the bench app. Use a dedicated disposable emulator with no personal games, pairing or physical USB board.

For the Windows layout under .local/droid, build the test APKs from the checkout. Use the SDK and Gradle paths from your setup if they differ. Allow an online dependency fetch on the first run. Keep `x86_64` enabled for the normal emulator workflow.

```powershell
$root = (Get-Location).Path
$env:JAVA_HOME = Join-Path $root '.local/droid/jdk'
$env:ANDROID_HOME = Join-Path $root '.local/droid/sdk'
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
$env:ANDROID_USER_HOME = Join-Path $root '.local/droid/home'
$env:GRADLE_USER_HOME = Join-Path $root '.local/droid/cache'
$env:DGT_PYTHON = Join-Path $root '.venv/Scripts/python.exe'
& .\.venv\Scripts\python.exe -B tools/prepare_android.py --fetch
& .\.local\droid\gradle\bin\gradle.bat -p android --console=plain app:assembleDebug app:assembleDebugAndroidTest host:test app:testDebugUnitTest
```

Start the dedicated emulator separately. Confirm its serial in the device listing, then set its actual `emulator-<number>` serial below. These commands install only the bench packages on that selected emulator.

```powershell
$adb = Join-Path $env:ANDROID_HOME 'platform-tools/adb.exe'
& $adb devices
$serial = 'emulator-5582'
& $adb -s $serial install -r android/app/build/outputs/apk/debug/app-debug.apk
& $adb -s $serial install -r android/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
& $adb -s $serial shell am instrument -w -e class 'org.dgtledger.mobile.LedgerDeviceTest#suspendedPhoneQuarantinesQueuedMovesUntilRenewedHandshake' org.plykeep.mobile.bench.test/androidx.test.runner.AndroidJUnitRunner
& .\.venv\Scripts\python.exe -B -m tools.check_android --serial $serial
& .\.venv\Scripts\python.exe -B -m tools.check_android --serial $serial --busy-once
& .\.venv\Scripts\python.exe -B -m tools.check_android --serial $serial --busy-auto
```

The end-to-end check in the source checkout (`tools/check_android.py`) rejects physical devices, uses a temporary desktop library and a loopback receiver, pairs through the emulator host bridge, follows a confirmed score through an outage, two missed heartbeats and a mid-game sharing pause, checks exact USB bytes and moves, then verifies backup and recovery. `--busy-once` adds a busy-receiver response and verifies that **Sync archive now** retries promptly. `--busy-auto` exercises a longer live outage. It requires the next move to reach Windows promptly and the final archive to recover from a busy receiver without a tap. Optional `--engine <path-to-Stockfish>` adds eight-position review and recovered-analysis checks. Android SDK 37 and newer receive the bench local-network permission during this check. The check needs no existing desktop library or user pairing.

For a standalone offline inspection of an APK, use the actual artifact path.

```powershell
& .\.venv\Scripts\python.exe -B tools/check_apk.py '.\dist\plykeep-android-<revision>.apk'
```

The APK checker in the source checkout (`tools/check_apk.py`) verifies packaged modules, assets, both ABIs and 16 KiB native alignment, and checks for common private-data files. It cannot establish signature validity, exhaustive absence of secrets or runtime behavior. The signed builder performs additional manifest and signature checks. `-PphoneOnly` is available in the Gradle project for an ARM64-only custom build, and `check_apk.py --phone-only` matches that inspection. The standard signed builder requires both ABIs.

The following checks use a disposable local Chrome profile, the APK's own assets and a desktop Python environment with Playwright and python-chess. They exercise stale readings and communication loss, then run the actual offline engine worker and validate its lines. The first check substitutes a message bridge. Use Android itself to test the native bridge and file picker.

```powershell
$apk = Read-Host 'Full local path of signed APK'
& .\.venv\Scripts\python.exe -B tools/check_phone_ui.py $apk
& .\.venv\Scripts\python.exe -B tools/check_phone_engine.py $apk
```

Emulator, packaging and transfer checks establish software evidence. Long locked play, reset behaviour on this version, reconnect recovery and full-session battery life still need [physical acceptance](../docs/android.md).
