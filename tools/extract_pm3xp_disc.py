#!/usr/bin/env python3
"""PM3 XP (PM3XP_V_25) CloneCD image reader.

The image is a MODE2/2352 CD-ROM XA disc: Track 01 is data (ISO9660),
the remaining tracks are CD audio.  User data lives at sector offset +24.

Usage:
    python3 tools/extract_pm3xp_disc.py list  <img>            # list file tree
    python3 tools/extract_pm3xp_disc.py extract <img> <out> [prefix]
    python3 tools/extract_pm3xp_disc.py file <img> <path> <out>
"""

import argparse
import csv
import os
import struct
import sys

SECTOR = 2352
USER_OFF = 24
USER_LEN = 2048


class Disc:
    def __init__(self, img):
        self.f = open(img, "rb")

    def sector_user(self, lba):
        self.f.seek(lba * SECTOR + USER_OFF)
        return self.f.read(USER_LEN)

    def read_extent(self, lba, size):
        n = (size + USER_LEN - 1) // USER_LEN
        self.f.seek(lba * SECTOR)
        return b"".join(self.f.read(SECTOR)[USER_OFF:USER_OFF + USER_LEN]
                        for _ in range(n))[:size]

    def pvd(self, lba=16):
        pvd = self.sector_user(lba)
        if pvd[1:6] != b"CD001":
            raise ValueError(f"No PVD at LBA {lba}: {pvd[:16]!r}")
        return pvd

    def tree(self):
        pvd = self.pvd()
        root = pvd[156:190]
        root_lba = struct.unpack_from("<I", root, 2)[0]
        root_size = struct.unpack_from("<I", root, 10)[0]
        self.volume_id = pvd[40:72].rstrip(b" ").decode("ascii", "replace")
        files, dirs = [], []

        def parse_dir(lba, size):
            d = self.read_extent(lba, size)
            i, out = 0, []
            while i < len(d):
                rl = d[i]
                if rl == 0:
                    i = (i // USER_LEN + 1) * USER_LEN
                    continue
                if i + rl > len(d):
                    break
                rec = d[i:i + rl]
                if rl < 34:
                    i += rl
                    continue
                ext = struct.unpack_from("<I", rec, 2)[0]
                sz = struct.unpack_from("<I", rec, 10)[0]
                isdir = bool(rec[25] & 2)
                nl = rec[32]
                name = rec[33:33 + nl].decode("ascii", "replace")
                # ISO9660 version suffix, e.g. "PM3WIN.exe;1"
                if name.rsplit(";", 1)[-1].isdigit():
                    name = name.rsplit(";", 1)[0]
                if name in ("\x00", "\x01"):
                    i += rl
                    continue
                out.append((name, ext, sz, isdir))
                i += rl
            return out

        def walk(lba, size, path):
            for name, ext, sz, isdir in parse_dir(lba, size):
                p = path + "/" + name if path else name
                if isdir:
                    dirs.append(p)
                    walk(ext, sz, p)
                else:
                    files.append((p, ext, sz))

        walk(root_lba, root_size, "")
        return dirs, files

    def extract_file(self, ext, size, out_path):
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "wb") as out:
            remaining = size
            self.f.seek(ext * SECTOR)
            while remaining > 0:
                chunk = self.f.read(SECTOR)
                if len(chunk) < SECTOR:
                    break
                take = min(remaining, USER_LEN)
                out.write(chunk[USER_OFF:USER_OFF + take])
                remaining -= take


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("img")
    p = sub.add_parser("extract")
    p.add_argument("img")
    p.add_argument("out")
    p.add_argument("prefix", nargs="?", default="")
    p = sub.add_parser("file")
    p.add_argument("img")
    p.add_argument("path")
    p.add_argument("out")
    args = ap.parse_args()

    disc = Disc(args.img)
    dirs, files = disc.tree()
    if args.cmd == "list":
        print(f"volume: {disc.volume_id}  dirs={len(dirs)} files={len(files)}")
        for d in sorted(dirs):
            print("D", d)
        for p, lba, sz in sorted(files):
            print(f"F {sz:>10} {lba:>8} {p}")
    elif args.cmd == "extract":
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "manifest.csv"), "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["path", "lba", "size"])
            for p, lba, sz in sorted(files):
                w.writerow([p, lba, sz])
                dest = os.path.join(args.out, args.prefix, p.lstrip("/"))
                disc.extract_file(lba, sz, dest)
        print(f"extracted {len(files)} files to {args.out}")
    elif args.cmd == "file":
        for p, lba, sz in files:
            if p == args.path:
                disc.extract_file(lba, sz, args.out)
                print(f"extracted {p} ({sz} bytes) -> {args.out}")
                break
        else:
            sys.exit(f"not found: {args.path}")


if __name__ == "__main__":
    main()
