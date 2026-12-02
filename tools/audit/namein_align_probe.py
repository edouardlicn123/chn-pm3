#!/usr/bin/env python3
"""Dump DC hidden NAMEIN segments beside XP translation units by seq."""
from __future__ import annotations

import argparse
import sqlite3
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

from extract_dc_evx import decompress  # noqa: E402
from patch_evx_text import SjisEncoder, decode_sjis  # noqa: E402


def segs(blob: bytes):
    raw = decompress(blob, 0x18, 2, 0, expected=None)
    _, f8 = struct.unpack_from("<II", raw, 4)
    return raw[16:].split(b"\x00"), f8


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--orig-bin", type=Path, default=ROOT / "work/hidden-talk.bin")
    ap.add_argument("--patch", type=Path, default=ROOT / "patches/TALK/hant/NAMEIN.ABP")
    ap.add_argument("--db", type=Path, default=ROOT / "data/text/pm_text.sqlite3")
    ap.add_argument("--slot-allocation", type=Path, default=ROOT / "data/text/slot_allocation.csv")
    ap.add_argument("--font-dir", type=Path, default=ROOT / "reference/dc-game-extracted/FONT")
    ap.add_argument("--offset", type=int, default=831488)
    ap.add_argument("--slot", type=int, default=6144)
    ap.add_argument("--source-code", default="pm3xp")
    ap.add_argument("--rel-path", default="_NAMEIN.EVX")
    ap.add_argument("--count", type=int, default=100)
    args = ap.parse_args()

    region = args.orig_bin.read_bytes()
    a, f8a = segs(region[args.offset:args.offset + args.slot])
    b, f8b = segs(args.patch.read_bytes())
    enc = SjisEncoder(str(args.slot_allocation), str(args.font_dir))
    con = sqlite3.connect(args.db)
    xp = con.execute(
        "SELECT u.seq, u.text, t.status FROM units u "
        "JOIN files f ON f.file_id=u.file_id "
        "JOIN sources s ON s.source_id=f.source_id "
        "LEFT JOIN dc_translation t ON t.unit_id=u.unit_id "
        "WHERE s.code=? AND f.rel_path=? ORDER BY u.seq",
        (args.source_code, args.rel_path),
    ).fetchall()
    print(f"DC anchor f8={f8a:#x}, patched f8={f8b:#x}")
    print(f"XP units={len(xp)}, DC segments={len(a)}")
    n = max(len(xp), args.count)
    for i in range(n):
        ja = a[i].decode("cp932", errors="replace") if i < len(a) else ""
        zh = decode_sjis(b[i], enc) if i < len(b) else ""
        x = xp[i] if i < len(xp) else ("", "", "")
        mark = "  " if (not zh or zh == ja) else "* "
        print(f"{mark}[{i:3d}] DC_JA={ja!r}")
        print(f"       XP[{x[0]}]={x[1]!r} status={x[2]}")
        print(f"       PATCHED={zh!r}")


if __name__ == "__main__":
    main()
