#!/usr/bin/env python3
"""Compare decoded EVX text segments between original and patched payloads."""
from __future__ import annotations

import argparse
import os
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

from extract_dc_evx import decompress  # noqa: E402
from patch_evx_text import SjisEncoder, decode_sjis  # noqa: E402


def decode_evx(path: Path):
    data = path.read_bytes()
    expected = struct.unpack_from("<I", data, 4)[0]
    raw = decompress(data, expected=expected)
    _, f8 = struct.unpack_from("<II", raw, 4)
    parts = raw[16:].split(b"\x00")
    return raw, f8, parts


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--orig", type=Path, default=ROOT / "reference/dc-game-extracted/EVX")
    ap.add_argument("--patched", type=Path, default=ROOT / "patches/EVX")
    ap.add_argument("--slot-allocation", type=Path, default=ROOT / "data/text/slot_allocation.csv")
    ap.add_argument("--font-dir", type=Path, default=ROOT / "reference/dc-game-extracted/FONT")
    ap.add_argument("--only", default="", help="comma-separated EVX basenames")
    ap.add_argument("--max", type=int, default=12)
    args = ap.parse_args()

    enc = SjisEncoder(str(args.slot_allocation), str(args.font_dir))
    names = sorted(f[:-4] for f in os.listdir(args.orig) if f.endswith(".EVX"))
    if args.only:
        keep = set(args.only.split(","))
        names = [n for n in names if n in keep]

    total_changed = 0
    for name in names:
        po = args.orig / (name + ".EVX")
        pp = args.patched / (name + ".EVX")
        if not pp.exists():
            continue
        ro, f8o, so = decode_evx(po)
        rp, f8p, sp = decode_evx(pp)
        if len(so) != len(sp):
            print(f"{name}: SEG COUNT {len(so)} -> {len(sp)}")
            continue
        changed = [i for i, (a, b) in enumerate(zip(so, sp)) if a != b]
        if not changed:
            continue
        total_changed += len(changed)
        print(f"\n=== {name}: {len(changed)} changed segments, "
              f"f8 {f8o:#x}->{f8p:#x}, raw {len(ro)}->{len(rp)} ===")
        for i in changed[:args.max]:
            old = so[i].decode("cp932", errors="replace")
            new = decode_sjis(sp[i], enc)
            print(f"  seg[{i:3d}] old={old!r}")
            print(f"          new={new!r}")
        if len(changed) > args.max:
            print(f"  ... {len(changed) - args.max} more")
    print(f"\nTOTAL changed segments: {total_changed}")


if __name__ == "__main__":
    main()
