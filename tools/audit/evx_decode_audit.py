#!/usr/bin/env python3
"""Decode EVX files and validate EVX0 structural invariants."""
from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

from extract_dc_evx import decompress  # noqa: E402


def check(raw: bytes, expected: int):
    if len(raw) != expected:
        return False, f"length {len(raw)} != {expected}"
    if raw[:4] != b"EVX0":
        return False, f"magic {raw[:4]!r}"
    f4, f8 = struct.unpack_from("<II", raw, 4)
    if f4 != len(raw) - 8:
        return False, f"f4={f4:#x} want={len(raw)-8:#x}"
    if not (0x100000 <= f8 < 0x100000 + len(raw)):
        return False, f"f8={f8:#x}"
    return True, "ok"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("evx_dir", type=Path, help="directory containing *.EVX (ABP_) files")
    ap.add_argument("--out", type=Path, default=None, help="optional decoded *.bin output dir")
    args = ap.parse_args()

    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
    ok = 0
    bad = []
    for p in sorted(args.evx_dir.glob("*.EVX")):
        name = p.name
        data = p.read_bytes()
        if data[:4] != b"ABP_":
            bad.append((name, "not ABP_"))
            continue
        expected = struct.unpack_from("<I", data, 4)[0]
        try:
            raw = decompress(data, expected=expected)
        except Exception as exc:  # noqa: BLE001
            bad.append((name, str(exc)))
            continue
        good, why = check(raw, expected)
        if good:
            ok += 1
            if args.out is not None:
                (args.out / (name + ".bin")).write_bytes(raw)
        else:
            bad.append((name, why))
    print(f"{args.evx_dir}: OK={ok} FAIL={len(bad)}")
    for name, why in bad[:20]:
        print(f"  FAIL {name}: {why}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
