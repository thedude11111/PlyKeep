"""Verify the bundled CC0 Lichess opening positions. Use --write to rebuild."""

import argparse
import csv
import hashlib
import io
import re
import urllib.request
from pathlib import Path

import chess

REVISION = "48a8c0e733facfdc9a3723fe882e51ec28014074"
SOURCE = f"https://raw.githubusercontent.com/lichess-org/chess-openings/{REVISION}"
FILES = {
    "a.tsv": "3282e4c9155289a29224f9a85fba0decb46efa35c2fa5e39662d2ac48fb0f793",
    "b.tsv": "2744a3890879bd9dce79093147fe5b6c3a9d9d42a3388af698e67b6829be1c48",
    "c.tsv": "447bbd4b15d68067b150faf12bf66aa14b18582cf80d736aaa7c0081131806ef",
    "d.tsv": "1cf4057a8aece94f27bb3f278ad410ee2844831a642364eeceaafa091dbcceda",
    "e.tsv": "48c6f6645b031a5937c8386839debab0e2e48837251687ba1afb6369677f8546",
}
OUTPUT = Path(__file__).resolve().parents[1] / "dgtledger" / "data" / "openings.tsv"


def build(source_dir: Path | None) -> str:
    lines = ["epd\teco\tname"]
    seen = set()
    for filename, expected in FILES.items():
        if source_dir:
            raw = (source_dir / filename).read_bytes()
        else:
            with urllib.request.urlopen(f"{SOURCE}/{filename}", timeout=30) as response:
                raw = response.read()
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError(f"Unexpected contents for {filename}")
        rows = csv.DictReader(io.StringIO(raw.decode("utf-8")), delimiter="\t")
        for row in rows:
            board = chess.Board()
            for token in row["pgn"].split():
                if not re.fullmatch(r"\d+\.", token) and not board.push_san(token):
                    raise ValueError(f"Null move in {row['name']}")
            epd = board.epd(en_passant="legal")
            if epd in seen:
                raise ValueError(f"Conflicting names for {epd}")
            seen.add(epd)
            lines.append(f"{epd}\t{row['eco']}\t{row['name']}")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    origin = parser.add_mutually_exclusive_group(required=True)
    origin.add_argument(
        "--fetch", action="store_true", help="Fetch pinned source files from GitHub"
    )
    origin.add_argument("--source-dir", type=Path, help="Read the five original TSVs from disk")
    parser.add_argument(
        "--write", action="store_true", help="Replace the bundled data after validation"
    )
    args = parser.parse_args()
    data = build(args.source_dir)
    if args.write:
        OUTPUT.write_text(data, encoding="utf-8", newline="\n")
    elif data != OUTPUT.read_text(encoding="utf-8"):
        raise SystemExit("Bundled opening data differs from the pinned source.")
    print(f"Verified {data.count(chr(10)) - 1:,} positions from {REVISION}")


if __name__ == "__main__":
    main()
