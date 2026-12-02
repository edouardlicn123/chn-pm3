#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全盘（Track5 及可选其他 track）搜 SJIS/任意字节串，命中位置映射到 manifest 文件。

复用场景：定位某段日文/文本在镜像里的真实归属文件（UI 溯源、漏译排查等）。

用法::
  python3 tools/audit/find_bytes_in_disc.py --text "知 力" [--text "身 長"]
  python3 tools/audit/find_bytes_in_disc.py --hex 926d2097cd
  python3 tools/audit/find_bytes_in_disc.py --text "信頼度" --tracks all
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = ROOT / "data/file_manifest.csv"
SECT = 2352
USER = 16
DEFAULT_DISC_DIR = ROOT / "out/pm3-hant-ui-dev/c-ui-labels"


def load_manifest(path: Path):
    rows = []
    for r in csv.DictReader(path.open(encoding="utf-8-sig")):
        if r["type"] != "FILE":
            continue
        rows.append((r["path"], int(r["lba"]), int(r["size"])))
    rows.sort(key=lambda x: x[1])
    return rows


def lba_to_file(lba: int, files, lbas) -> str:
    import bisect
    i = bisect.bisect_right(lbas, lba) - 1
    if i < 0:
        return "?"
    path, flba, size = files[i]
    nsect = (size + 2047) // 2048
    if flba <= lba < flba + nsect:
        return f"{path} (+{lba - flba})"
    return f"(GAP/间隙? 最近={path} @{flba}+{nsect})"


def search_track(bin_path: Path, needles: dict[bytes, str], base_lba: int):
    """base_lba: 该 track bin 第一数据扇区对应的绝对 LBA。"""
    hits = []
    with bin_path.open("rb") as f:
        chunk_sz = 8 << 20
        overlap = max(len(k) for k in needles) - 1
        pos = 0
        prev_tail = b""
        while True:
            data = f.read(chunk_sz)
            if not data:
                break
            buf = prev_tail + data
            for pat, name in needles.items():
                start = 0
                while True:
                    i = buf.find(pat, start)
                    if i < 0:
                        break
                    abs_off = pos - len(prev_tail) + i
                    hits.append((abs_off, pat, name))
                    start = i + 1
            pos += len(data)
            prev_tail = data[-overlap:] if overlap else b""
    return hits


# 各 track bin 第一数据扇区的绝对 LBA（与 extract_dc_disc.py 基准一致）
TRACK_BASE = {1: 150, 3: 45000, 4: 45001, 5: 402556}


def main():
    ap = argparse.ArgumentParser(description="全盘字节串搜索（映射 manifest 文件）")
    ap.add_argument("--disc-dir", default=str(DEFAULT_DISC_DIR))
    ap.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    ap.add_argument("--text", action="append", default=[], help="要搜的文本（自动 SJIS 编码，可多次）")
    ap.add_argument("--hex", action="append", default=[], help="要搜的 hex 串（可多次）")
    ap.add_argument("--tracks", default="5", help="搜索的 track（如 5、3,5 或 all）")
    args = ap.parse_args()

    needles: dict[bytes, str] = {}
    for t in args.text:
        try:
            needles[t.encode("cp932")] = f"TEXT:{t}"
        except Exception as e:
            print(f"[skip] {t!r} 非 cp932 可编码: {e}")
    for h in args.hex:
        needles[bytes.fromhex(h)] = f"HEX:{h}"
    if not needles:
        ap.error("需要 --text 或 --hex")

    files = load_manifest(Path(args.manifest))
    lbas = [f[1] for f in files]
    disc_dir = Path(args.disc_dir)
    if args.tracks == "all":
        bins = sorted(disc_dir.glob("*.bin"))
    else:
        want = {int(t) for t in args.tracks.split(",")}
        bins = []
        for b in sorted(disc_dir.glob("*.bin")):
            m = re.search(r"Track (\d+)", b.name)
            if m and int(m.group(1)) in want:
                bins.append(b)

    total = 0
    for b in bins:
        m = re.search(r"Track (\d+)", b.name)
        base = TRACK_BASE.get(int(m.group(1)), 0)
        hits = search_track(b, needles, base)
        total += len(hits)
        print(f"=== {b.name}: {len(hits)} hits ===")
        for off, pat, name in hits[:200]:
            # raw 偏移 → 文件内扇区 → 绝对 LBA
            fsec = off // SECT
            lba = base + fsec
            inuser = off % SECT >= USER and off % SECT < 2064
            where = lba_to_file(lba, files, lbas)
            print(f"  {name}  raw_off=0x{off:x}  lba={lba}  {'用户区' if inuser else '头/ECC区!'}  → {where}")
        if len(hits) > 200:
            print(f"  ... 还有 {len(hits)-200} 条")
    print(f"\ntotal {total} hits, needles={len(needles)}")


if __name__ == "__main__":
    main()
