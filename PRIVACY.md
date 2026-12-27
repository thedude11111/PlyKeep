## Privacy and data flow

PlyKeep can record and review games without an account or an internet connection. You choose whether to share a live board or transfer games to a PC. There is no hosted PlyKeep service, advertising or analytics SDK.

### What stays on each device

- The phone keeps an app-private database with games, player details you enter, saved analyses, board readings, USB traffic and connection history. It records while connected, including during screen-off play. Android cloud backup is disabled for the app. Clearing storage or uninstalling it can erase this copy.
- The desktop uses `.data/` inside the source or portable folder by default. The Pi service uses `/var/lib/dgt-ledger/`. These locations can contain scores, edits, PGNs, notes, original recordings and received snapshots. A full backup can contain multiple versions of the same game.
- Software downloads, optional engine installation and external links contact third-party sites. Gameplay and analysis run locally. Android asks for USB access to talk to the board, camera access to scan a pairing QR, notifications for capture status and network access for pairing and transfers.

### Before you pair

Pair only with a computer you trust. Open **Sync an Android phone** on the Windows PC and scan the single-use invitation from the phone. Keep it out of photos and screen shares. The phone checks the paired receiver certificate when transferring data over TLS. Windows stores the receiver identity separately from exported games.

**Pairing can transfer earlier games and raw board history**, including names and timestamps. The temporary live view sends positions and confirmed moves to the paired PC. Switching **Share live board** off leaves automatic archive transfers enabled. There is no spectator chat, cloud broadcast or public game URL.

Choose **Forget PC** on the phone to end the pairing. On Windows, **Pause receiver** stops listening and keeps the pairing. **Revoke all phones** cancels all existing phone pairings. These controls do not remove previously transferred data from the other device.

### Sharing a screen-off test

The last screen-off report stays in memory. **Copy test summary** puts counts, relative times and power or network restriction indicators on the system clipboard. It omits player details, moves, device and game identifiers, addresses, pairing information and dates. Review it before sharing. Clipboard history or cross-device clipboard sync may retain a copy. A screenshot of the Sync page can also show your PC's address.

### Exports and support

PGN files, SQLite exports, diagnostic timelines and backup ZIPs are unencrypted. Keep them out of public folders, synchronized source checkouts and Git. Choose a private folder for each installation and confirm that a backup can be read before changing devices. Windows can import the phone archive. The app cannot restore an archive onto a phone.

For bug reports, recreate the problem using a short example game. Share only the moves, the observed behaviour, the board model, the Android version and the app version. Do not attach your original session, pairing information or screenshots containing player details.
