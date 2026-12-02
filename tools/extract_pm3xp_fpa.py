#!/usr/bin/env python3
"""PM3 Windows XP (繁中版) FPA archive extractor.

FPA layout (same ABP_ LZSS family as the Dreamcast EVX files):
  outer header (16 bytes): u32 version=2, u32 hdr_size=0x10,
                           u32 base, u32 total_size
  @0x10: ABP_ compressed index block -> decompressed index = N x 15-byte records
         record: name[8] (space padded) + type[3] + rel_offset(u32)
  each entry: absolute offset = base + rel_offset -> ABP_ compressed block
              -> decompress(data_start=0x18, expected = u32 @ +4)

Usage:
    python3 tools/extract_pm3xp_fpa.py list <fpa>
    python3 tools/extract_pm3xp_fpa.py extract <fpa> <outdir> [--type TYPE]
    python3 tools/extract_pm3xp_fpa.py evx <fpa> <outdir>      # EVX + IBD text
"""

import argparse
import os
import struct

from extract_dc_evx import decompress

ENTRY_LEN = 15


class FPA:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            self.data = f.read()
        d = self.data
        self.version, self.hdr_size, self.base, self.total = struct.unpack_from("<IIII", d, 0)
        if d[0x10:0x14] != b"ABP_":
            raise ValueError(f"{path}: no ABP_ index at 0x10")
        idx_exp = struct.unpack_from("<I", d, 0x14)[0]
        self.index_raw = decompress(d[0x10:], data_start=0x18, expected=idx_exp)
        self.entries = []
        for i in range(0, len(self.index_raw), ENTRY_LEN):
            rec = self.index_raw[i:i + ENTRY_LEN]
            if len(rec) < ENTRY_LEN:
                continue
            name = rec[:8].rstrip(b" ").decode("ascii", "replace")
            typ = rec[8:11].decode("ascii", "replace")
            off = struct.unpack_from("<I", rec, 11)[0]
            if not name:
                continue
            self.entries.append((name, typ, off))

    def extract_entry(self, name, typ, off):
        d = self.data
        a = self.base + off
        if a + 8 > len(d) or d[a:a + 4] != b"ABP_":
            return None
        exp = struct.unpack_from("<I", d, a + 4)[0]
        if exp > 200_000_000:
            return None
        return decompress(d[a:], data_start=0x18, expected=exp)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("fpa")
    p = sub.add_parser("extract")
    p.add_argument("fpa")
    p.add_argument("outdir")
    p.add_argument("--type", action="append", help="only extract this type (repeatable)")
    p = sub.add_parser("evx")
    p.add_argument("fpa")
    p.add_argument("outdir")
    args = ap.parse_args()

    arc = FPA(args.fpa)
    if args.cmd == "list":
        types = {}
        for name, typ, off in arc.entries:
            types[typ] = types.get(typ, 0) + 1
        print(f"{args.fpa}: version={arc.version} base={arc.base:#x} "
              f"total={arc.total} entries={len(arc.entries)}")
        print("types:", dict(sorted(types.items())))
        for name, typ, off in arc.entries:
            print(f"  {name:10} {typ:4} rel={off:#x} abs={arc.base + off:#x}")
    else:
        os.makedirs(args.outdir, exist_ok=True)
        ok = fail = 0
        for name, typ, off in arc.entries:
            if args.cmd == "evx" and typ not in ("EVX", "IBD"):
                continue
            if args.cmd == "extract" and args.type and typ not in args.type:
                continue
            raw = arc.extract_entry(name, typ, off)
            if raw is None:
                fail += 1
                continue
            dest = os.path.join(args.outdir, f"{name}.{typ}.bin")
            with open(dest, "wb") as f:
                f.write(raw)
            ok += 1
        print(f"extracted {ok} entries, skipped/failed {fail} -> {args.outdir}")


if __name__ == "__main__":
    main()
