#!/usr/bin/env python3
"""Compare rebuilt GDI images: track sizes, total size, and last-track end LBA.

Usage: python3 compare.py <dirA> [dirB ...]
Each dir is a UDP output folder containing disc.gdi + track files. Prints a
per-track table plus the end LBA of the final track, which UDP pins to 549150.
"""
from __future__ import annotations

import sys
from pathlib import Path

SECTOR = 2352
GD_END_LBA = 549150
TRACKS = ["track01.bin", "track02.raw", "track03.bin", "track04.raw", "track05.bin"]


def read_gdi(folder: Path) -> dict | None:
    gdi = folder / "disc.gdi"
    if not gdi.is_file():
        return None
    lines = gdi.read_text(encoding="utf-8", errors="replace").splitlines()
    n = int(lines[0].strip())
    tracks = []
    for line in lines[1 : 1 + n]:
        p = line.split()
        tracks.append({"num": int(p[0]), "lba": int(p[1]), "type": int(p[2]),
                       "sect": int(p[3]), "name": p[4]})
    return {"folder": folder, "tracks": tracks}


def summarize(info: dict) -> None:
    folder = info["folder"]
    sectors = {}
    for t in info["tracks"]:
        f = folder / t["name"]
        if f.is_file():
            sectors[t["name"]] = f.stat().st_size // SECTOR
    total_bytes = sum((folder / n).stat().st_size for n in sectors)
    data_sectors = sectors.get("track03.bin", 0) + sectors.get("track05.bin", 0)
    last = info["tracks"][-1]
    end_lba = last["lba"] + sectors.get(last["name"], 0)

    print(f"--- {folder.name} ---")
    for t in info["tracks"]:
        n = t["name"]
        print(f"  track{t['num']:02d} {n:12s} LBA {t['lba']:>7,}  "
              f"{sectors.get(n, 0):>7,} 扇区  ({sectors.get(n, 0) * SECTOR:>12,} B)")
    print(f"  数据轨(t3+t5) : {data_sectors:,} 扇区 / {data_sectors * SECTOR:,} B")
    print(f"  全盘          : {sum(sectors.values()):,} 扇区 / {total_bytes:,} B")
    print(f"  末轨结束 LBA  : {end_lba:,}  (GD_END_LBA = {GD_END_LBA:,}) "
          f"{'OK' if end_lba == GD_END_LBA else 'MISMATCH'}")
    print(f"  DISC_BYTES={total_bytes}  DATA_SECTORS={data_sectors}  END_LBA={end_lba}")


def main() -> int:
    dirs = [Path(a) for a in sys.argv[1:]]
    if not dirs:
        print(__doc__, file=sys.stderr)
        return 2
    parsed = []
    for d in dirs:
        # UDP writes into a subfolder named "<patch> [GDI]"
        candidates = [d] if (d / "disc.gdi").is_file() else sorted(
            p for p in d.iterdir() if p.is_dir() and (p / "disc.gdi").is_file()
        )
        for c in candidates:
            info = read_gdi(c)
            if info:
                parsed.append(info)
    if not parsed:
        print("ERROR: no disc.gdi found", file=sys.stderr)
        return 1
    for info in parsed:
        summarize(info)
    print()
    sizes = []
    for info in parsed:
        f = info["folder"]
        sizes.append(sum((f / t["name"]).stat().st_size for t in info["tracks"]
                         if (f / t["name"]).is_file()))
    if len(sizes) > 1:
        print("全盘字节数是否全部相同:", len(set(sizes)) == 1,
              " 差值:", max(sizes) - min(sizes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
