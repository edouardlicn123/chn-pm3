#!/usr/bin/env python3
"""Verify patched files written back to a Dreamcast disc image.

Reads each file extent by manifest LBA from the produced CUE/BIN tracks and
compares it byte-for-byte with the corresponding file in a patches directory.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SECTOR = 2352
USER_OFF = 16
USER_LEN = 2048
TRACKS = [
    (0, "Track 1"),
    (450, "Track 2"),
    (45000, "Track 3"),
    (401764, "Track 4"),
    (402556, "Track 5"),
]
MODE_TRACKS = {0, 2, 4}
DEFAULT_PREFIX = "Princess Maker Collection (Japan)"


def track_file(disc: Path, idx: int, prefix: str) -> Path:
    return disc / f"{prefix} ({TRACKS[idx][1]}).bin"


def read_extent(disc: Path, lba: int, size: int, prefix: str) -> bytes:
    """Read an extent (all project files live inside a single MODE1 track)."""
    ti = len(TRACKS) - 1
    for i in range(len(TRACKS) - 1, -1, -1):
        if lba >= TRACKS[i][0]:
            ti = i
            break
    track_lba, _ = TRACKS[ti]
    out = bytearray()
    s = lba - track_lba
    n = 0
    with open(track_file(disc, ti, prefix), "rb") as fh:
        while n < size:
            fh.seek(s * SECTOR + USER_OFF)
            data = fh.read(USER_LEN)
            take = min(size - n, len(data))
            out += data[:take]
            n += take
            s += 1
    return bytes(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("disc", type=Path, help="directory containing the track BINs")
    ap.add_argument("patches", type=Path, help="patches tree to compare against")
    ap.add_argument("names", nargs="*", help="optional relative paths to check only")
    ap.add_argument("--manifest", type=Path, default=ROOT / "data/file_manifest.csv")
    ap.add_argument("--prefix", default=DEFAULT_PREFIX)
    args = ap.parse_args()

    rows = {}
    with open(args.manifest, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            rows[r["path"]] = (int(r["lba"]), int(r["size"]))

    targets = sorted(args.patches.rglob("*")) if not args.names else [args.patches / n for n in args.names]
    ok = fail = 0
    for p in targets:
        if not p.is_file():
            continue
        rel = str(p.relative_to(args.patches)).replace("\\", "/")
        key = next((k for k in rows if k == rel or k.endswith("/" + rel)), None)
        if key is None:
            print(f"SKIP {rel}: manifest has no such path")
            continue
        lba, size = rows[key]
        new = p.read_bytes()
        if len(new) > size:
            print(f"FAIL {rel}: {len(new)} > extent {size}")
            fail += 1
            continue
        got = read_extent(args.disc, lba, size, args.prefix)
        expect = new + b"\x00" * (size - len(new))
        if got == expect:
            ok += 1
            print(f"OK   {rel} ({len(new)}/{size} @lba {lba})")
        else:
            diff = sum(1 for a, b in zip(got, expect) if a != b)
            print(f"FAIL {rel}: {diff} bytes differ")
            fail += 1
    print(f"\n{ok} OK / {fail} FAIL")
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
