#!/usr/bin/env python3
"""Find segments where a patched hidden ABP changed %macro placeholders."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

from extract_dc_evx import decompress  # noqa: E402
from patch_evx_text import SjisEncoder, decode_sjis  # noqa: E402

PAT = re.compile(r"%[A-Za-z0-9_]+")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--orig-bin", type=Path, default=ROOT / "work/hidden-talk.bin")
    ap.add_argument("--patch", type=Path, default=ROOT / "patches/TALK/hant/NAMEIN.ABP")
    ap.add_argument("--slot-allocation", type=Path, default=ROOT / "data/text/slot_allocation.csv")
    ap.add_argument("--font-dir", type=Path, default=ROOT / "reference/dc-game-extracted/FONT")
    ap.add_argument("--offset", type=int, default=831488)
    ap.add_argument("--slot", type=int, default=6144)
    ap.add_argument("--count", type=int, default=94)
    args = ap.parse_args()

    region = args.orig_bin.read_bytes()
    a = decompress(region[args.offset:args.offset + args.slot], 0x18, 2, 0,
                   expected=None)[16:].split(b"\x00")
    b = decompress(args.patch.read_bytes(), 0x18, 2, 0,
                   expected=None)[16:].split(b"\x00")
    enc = SjisEncoder(str(args.slot_allocation), str(args.font_dir))
    mismatches = 0
    checked = 0
    for i in range(args.count):
        if i >= len(a) or i >= len(b):
            break
        checked += 1
        old = a[i].decode("cp932", errors="replace")
        new = decode_sjis(b[i], enc)
        mo = PAT.findall(old)
        mn = PAT.findall(new)
        if mo != mn:
            mismatches += 1
            print(f"seg[{i:3d}] macros {mo} -> {mn}")
            print(f"  old={old!r}")
            print(f"  new={new!r}")
    print(f"检查 {checked} 段，宏占位符不一致 {mismatches} 处")
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
