## Playing away from home

**With an [Android phone](android.md)**, charge it, connect the data cable while unlocked and check a game offline before travelling. Keep a paper score, finish and replay each game, and export the full archive to a private location. Sync to Windows at home. The steps below are for a Pi.

**The Pi records offline.** After [setup](pi.md), the phone and PC can stay off during play. Before travelling, [rehearse](bench.html) a cold start, long pause, clean shutdown and later transfer.

### At the table

1. Use a nonmetal table. Keep electronics [at least 1 m away](https://www.digitalgametechnology.com/faq/home-use-e-boards/why-does-the-position-of-the-pieces-on-screen-not-match-with-the-actual-position-on-the-board). [Connect the board before power](sidecar.html) and set up the pieces.
2. Wait for **Ready to play** or a repeating short green pulse on the [optional light](../deploy/indicator/README.md). Two blue pulses after moving mean the position matches. Persistent red needs attention. Without a light or dashboard you lack confirmation. Keep a paper score.
3. Let the last move settle. For agreed results, use [king signals](../README.md#recording-at-the-board) or **Finish game** before resetting. Hold the result position still for at least five seconds and check the saved result. A dark indicator alone cannot confirm the save. [Print the table card](table-card.html).
4. Press the tested [shutdown button](offline-controls.md) once or run [`sudo poweroff`](https://www.raspberrypi.com/documentation/computers/getting-started.html#shutdown-options-from-the-command-line) at the Pi shell. Reserve enough charge to regain console access. Wait for confirmed shutdown before unplugging. A dark indicator or lost SSH connection cannot confirm it.

### Optional hotspot for setup or transfer

Use your own password-protected [2.4 GHz hotspot](https://www.raspberrypi.com/products/raspberry-pi-zero-2-w/). Mobile data charges may apply.

- **iPhone 12 or newer** · Enable [Allow Others to Join](https://support.apple.com/en-us/119837) and keep Personal Hotspot visible while connecting. [Maximize Compatibility](https://support.apple.com/guide/security/wi-fi-security-with-apple-devices-secfd166f620/web) selects 2.4 GHz and WPA2 Personal.
- **Android** · On [Galaxy](https://www.samsung.com/us/support/answer/ANS10002918/) choose 2.4 GHz. Check the idle timeout on Galaxy and [Pixel](https://support.google.com/pixelphone/answer/2812516?hl=en). Menus vary.

**At home**, run [`sudo nmtui`](https://manpages.debian.org/trixie/network-manager/nmtui.1.en.html) in the Pi SSH session. Select **Edit a connection → Add → Wi-Fi**. Use Client mode, the phone’s exact network name, matching security and password. Enable **Automatically connect** and **Available to all users** on this dedicated Pi. Save and quit without activating. [NetworkManager](https://manpages.debian.org/trixie/network-manager/nm-settings-nmcli.5.en.html) can then join before login without displacing the active connection.

**Test beyond home Wi-Fi range.** Join the laptop and Pi to the hotspot. Try the [usual tunnel](pi.md#5-connect-and-copy-games). If `.local` fails, replace `192.0.2.40` with the Pi’s IPv4 address from the hotspot if shown. In PowerShell use your original Windows account and Pi login. Set [HostKeyAlias](https://man.openbsd.org/ssh_config.5#HostKeyAlias) to the exact name verified at home. Stop on unknown or changed keys.

```powershell
ssh -F none -a -o StrictHostKeyChecking=yes -o HostKeyAlias=dgt.local -o ExitOnForwardFailure=yes -o UpdateHostKeys=no -o ServerAliveInterval=30 -o ConnectTimeout=10 -L 127.0.0.1:8766:127.0.0.1:8765 boardadmin@192.0.2.40
```

Leave this Pi shell open. The [tunnel](https://man.openbsd.org/ssh.1#L) keeps both web endpoints on loopback. Check the [Pi dashboard](http://127.0.0.1:8766/), then choose **Games → Pull from board** on the [PC](http://127.0.0.1:8765/). If the phone blocks communication, transfer at home. Keep both web ports private. Compare with paper and correct the date in **Game details** if needed. The [optional clock](offline-controls.md) helps preserve dates across offline boots.

Windows SSH settings were checked locally. Verify hotspot access, battery life, light and shutdown on your hardware.
