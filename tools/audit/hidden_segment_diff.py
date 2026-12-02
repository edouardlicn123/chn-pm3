#!/usr/bin/env python3
"""Compare original vs patched hidden-area ABP scripts segment by segment."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

from extract_dc_evx import decompress  # noqa: E402
from patch_evx_text import SjisEncoder, decode_sjis  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--version", default="hant", help="patch language: hant or hans")
    ap.add_argument("--meta", type=Path, default=ROOT / "work/hidden-talk-meta.json")
    ap.add_argument("--orig", type=Path, default=ROOT / "work/hidden-talk.bin")
    ap.add_argument("--patch-dir", type=Path, default=None,
                    help="default: ROOT/patches/TALK/<version>")
    ap.add_argument("--slot-allocation", type=Path, default=ROOT / "data/text/slot_allocation.csv")
    ap.add_argument("--font-dir", type=Path, default=ROOT / "reference/dc-game-extracted/FONT")
    ap.add_argument("--max", type=int, default=40)
    args = ap.parse_args()

    patch_dir = args.patch_dir or (ROOT / "patches/TALK" / args.version)
    meta = json.loads(args.meta.read_text(encoding="utf-8"))
    enc = SjisEncoder(str(args.slot_allocation), str(args.font_dir))
    orig_region = args.orig.read_bytes()

    for name in sorted(meta):
        off = meta[name]["gap_off"]
        slot = meta[name]["slot"]
        a = orig_region[off:off + slot]
        patch_path = patch_dir / f"{name}.ABP"
        if not patch_path.exists():
            print(f"MISSING {patch_path}")
            continue
        b = patch_path.read_bytes()
        ra = decompress(a, 0x18, 2, 0, expected=None)
        rb = decompress(b, 0x18, 2, 0, expected=None)
        sa = ra[16:].split(b"\x00")
        sb = rb[16:].split(b"\x00")
        changed = [i for i, (x, y) in enumerate(zip(sa, sb)) if x != y]
        print(f"\n=== HIDDEN {name}: segs {len(sa)}->{len(sb)}, "
              f"changed {len(changed)}, raw {len(ra)}->{len(rb)} ===")
        for i in changed[:args.max]:
            old = sa[i].decode("cp932", errors="replace")
            new = decode_sjis(sb[i], enc)
            print(f"  seg[{i:3d}] old={old!r}")
            print(f"          new={new!r}")
        if len(changed) > args.max:
            print(f"  ... {len(changed) - args.max} more")


if __name__ == "__main__":
    main()
