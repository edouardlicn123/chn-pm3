#!/usr/bin/env python3
"""List/extract files from the Princess Maker Collection GD-ROM CUE/BIN dump.

Quirks of this disc (verified 2026-11-30):
  - Two data tracks (03 and 05) form ONE ISO9660 volume.
  - MODE1/2352 sectors: user data begins at sector offset +16.
  - Directory extents: physical_sector = LBA - 45000  (always in track 3).
  - File extents:  LBA < 402000 -> track 3, sector = LBA - 45000
                   LBA >= 402000 -> track 5, sector = LBA - 402556
  - There is a ~792-sector gap between the two address spaces.

Usage:
  python3 extract_dc_disc.py <disc_dir> <out_csv> [extract_dir]
"""

import csv
import os
import struct
import sys

SECT = 2352
USER = 16
LBA_DIR = 45000
LBA_T5 = 402556
T3_SECTORS = 356764


class Disc:
    def __init__(self, directory):
        self.f3 = open(os.path.join(directory, "Princess Maker Collection (Japan) (Track 3).bin"), "rb")
        self.f5 = open(os.path.join(directory, "Princess Maker Collection (Japan) (Track 5).bin"), "rb")

    def sector(self, n):
        if n < T3_SECTORS:
            self.f3.seek(n * SECT + USER)
        else:
            self.f5.seek((n - T3_SECTORS) * SECT + USER)
        return self.f3.read(2048) if n < T3_SECTORS else self.f5.read(2048)

    def file_at(self, lba, size, out_file):
        if lba < LBA_T5 - 1000:
            f, start = self.f3, lba - LBA_DIR
        else:
            f, start = self.f5, lba - LBA_T5
        remaining = size
        while remaining:
            f.seek(start * SECT + USER)
            chunk = f.read(min(2048, remaining))
            if not chunk:
                raise IOError(f"short read at LBA {lba}")
            out_file.write(chunk)
            start += 1
            remaining -= len(chunk)


def parse_dir(disc, lba, size):
    data = b"".join(disc.sector(lba + i) for i in range((size + 2047) // 2048))
    p = 0
    dirs, files = [], []
    while p + 34 <= len(data):
        L = data[p]
        if L < 34 or p + L > len(data):
            break
        rec = data[p : p + L]
        ext = struct.unpack_from("<I", rec, 2)[0]
        sz = struct.unpack_from("<I", rec, 10)[0]
        flags = rec[25]
        nlen = rec[32]
        name = rec[33 : 33 + nlen].decode("ascii", errors="replace")
        name = name.split(";", 1)[0]
        if name in ("\x00", "\x01"):
            p += L
            continue
        entry = {"name": name, "lba": ext, "size": sz, "flags": flags}
        (dirs if flags & 2 else files).append(entry)
        p += L
    return dirs, files


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        return 1
    disc = Disc(sys.argv[1])
    out_csv = sys.argv[2]
    extract_dir = sys.argv[3] if len(sys.argv) > 3 else None

    pvd = disc.sector(16)
    root = pvd[156:190]
    root_lba = struct.unpack_from("<I", root, 2)[0] - LBA_DIR
    root_size = struct.unpack_from("<I", root, 10)[0]

    rows = []
    work = [(root_lba, root_size, "")]
    while work:
        lba, size, prefix = work.pop(0)
        dirs, files = parse_dir(disc, lba, size)
        for e in dirs:
            path = f"{prefix}/{e['name']}" if prefix else e["name"]
            rows.append(("DIR", path, 0, e["lba"]))
            work.append((e["lba"] - LBA_DIR, e["size"], path))
        for e in files:
            path = f"{prefix}/{e['name']}" if prefix else e["name"]
            rows.append(("FILE", path, e["size"], e["lba"]))

    os.makedirs(os.path.dirname(out_csv) or ".", exist_ok=True)
    with open(out_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["type", "path", "size", "lba"])
        w.writerows(rows)

    nfiles = sum(1 for r in rows if r[0] == "FILE")
    total = sum(r[2] for r in rows if r[0] == "FILE")
    print(f"{len(rows)} entries, {nfiles} files, {total/1048576:.1f} MiB listed -> {out_csv}")

    if extract_dir:
        for typ, path, size, lba in rows:
            if typ != "FILE":
                continue
            dest = os.path.join(extract_dir, path)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                disc.file_at(lba, size, fh)
        print(f"extracted {nfiles} files -> {extract_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
