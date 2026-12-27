"""Interactive recovery for a fresh Windows installation."""

import os
import sys
from pathlib import Path


def main(root: Path) -> int:
    target = root / ".data"
    if os.path.lexists(target):
        print("This folder already contains .data. No files changed.")
        print("Extract a new copy and restore there before opening PlyKeep.")
        return 1

    print(f"Restore PlyKeep games to {target}")
    print("Use a trusted game backup from Activity > Full backup ZIP.")
    print("Keep the original ZIP and its SHA-256. Leave either prompt blank to cancel.")
    try:
        name = input("Full path to the game backup ZIP > ").strip()
        if len(name) >= 2 and name[0] == name[-1] and name[0] in "\"'":
            name = name[1:-1]
        if not name:
            print("Restore cancelled.")
            return 1
        source = Path(name)
        if (
            not source.is_absolute()
            or source.drive.startswith("\\\\")
            or source.suffix.lower() != ".zip"
        ):
            raise ValueError("Enter the full local path to the game backup ZIP.")
        digest = input("Saved SHA-256 of the game backup (64 characters) > ").strip()
        if not digest:
            print("Restore cancelled.")
            return 1

        from dgtledger.collection import recover

        print("Checking the backup and restoring games...", flush=True)
        # recover verifies the digest, ledger and recorder snapshots before publishing .data.
        result = recover(source, target, sha256=digest)
    except (EOFError, KeyboardInterrupt):
        print("\nRestore interrupted. Keep your backup.")
        return 1
    except (OSError, ValueError, ImportError) as exc:
        print(f"Restore stopped. {exc}")
        print("Keep the original backup. Check the ZIP and its saved SHA-256.")
        return 1

    print(f"Restore verified. Games {result['games']}    recorder snapshots {result['archives']}")
    print("Double-click Open PlyKeep.cmd and replay a familiar game.")
    print("For wireless games, check Board readings. Keep your backup.")
    return 0


if __name__ == "__main__":
    # Resolve imports from the kit even when the interpreter runs in isolated mode.
    folder = Path(__file__).absolute().parent.parent
    sys.path.insert(0, str(folder))
    sys.exit(main(folder))
