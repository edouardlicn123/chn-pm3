#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""提取 EXE/数据文件内嵌 SJIS 文本串（供 UI 汉化工程建立译文表）。

背景（2026-12-02）：状态面板/商店/菜单 UI 文本硬编码在 PRIMA2.EXE / PM3.EXE /
MENU.EXE 里（全盘字节搜索实锤），隐藏区 96 容器是死数据。UI 中文化 = 翻译
EXE 内嵌文本（必须严格等长替换，防止破坏 MIPS 代码的指针/偏移引用）。

用法::
  python3 tools/audit/extract_exe_strings.py                        # 默认 3 个游戏 EXE
  python3 tools/audit/extract_exe_strings.py --files PRIMA2.EXE
产出：
  work/exe-strings/<name>.txt   [文件内偏移] 文本
  work/exe-strings/summary.csv  汇总（文件/串数/总字节）
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
SECT = 2352
USER = 16
DEFAULT_MANIFEST = ROOT / "data/file_manifest.csv"
DEFAULT_DISC_DIR = ROOT / "out/pm3-hant-v1"
DEFAULT_OUT = ROOT / "work/exe-strings"
DEFAULT_FILES = ["MENU.EXE", "PM3.EXE", "PRIMA2.EXE"]


LBA_T5 = 402556   # Track5 第一数据扇区（extract_dc_disc.py 同款基准）
LBA_T3 = 45000    # Track3 第一数据扇区


def read_file_user_data(disc_dir: Path, lba: int, size: int) -> bytes:
    """按绝对 LBA 自动选 Track3/Track5，逐扇区读用户区数据。"""
    if lba < LBA_T5 - 1000:
        disc = next(disc_dir.glob("*Track 3*.bin"))
        sec = lba - LBA_T3
    else:
        disc = next(disc_dir.glob("*Track 5*.bin"))
        sec = lba - LBA_T5
    out = bytearray()
    rem = size
    with disc.open("rb") as f:
        while rem:
            f.seek(sec * SECT + USER)
            n = min(2048, rem)
            out += f.read(n)
            rem -= n
            sec += 1
    return out


def scan_strings(data: bytes, min_len: int = 4):
    """扫描连续 SJIS 文本串（ASCII 可打印/单字节片假名/双字节 cp932）。

    返回 [(offset, bytes)]。串以 NUL 或 <0x20 控制字节结束。
    过滤：串内必须含假名或汉字（>0x2E80），且中日字符占比 >= 1/4。
    """
    results = []
    i = 0
    n = len(data)
    start = -1
    buf = bytearray()
    has_cjk = False
    cjk_cnt = 0

    def flush(end):
        nonlocal start, buf, has_cjk, cjk_cnt
        if start >= 0 and len(buf) >= min_len and has_cjk and cjk_cnt * 4 >= len(buf):
            results.append((start, bytes(buf)))
        start = -1
        buf = bytearray()
        has_cjk = False
        cjk_cnt = 0

    while i < n:
        b = data[i]
        ok = True
        if b == 0x00 or b < 0x20 and b != 0x0A:
            flush(i)
            i += 1
            continue
        if 0x81 <= b <= 0x9F or 0xE0 <= b <= 0xFC:
            # 双字节首字节
            if i + 1 < n:
                try:
                    ch = data[i:i + 2].decode("cp932")
                    if start < 0:
                        start = i
                    buf += data[i:i + 2]
                    if ord(ch) > 0x2E80:
                        has_cjk = True
                        cjk_cnt += 2
                    i += 2
                    continue
                except Exception:
                    pass
            flush(i)
            i += 1
            continue
        if 0xA1 <= b <= 0xDF:
            if start < 0:
                start = i
            buf.append(b)
            has_cjk = True
            cjk_cnt += 1
            i += 1
            continue
        if 0x20 <= b <= 0x7E or b == 0x0A:
            if start < 0:
                start = i
            buf.append(b)
            i += 1
            continue
        flush(i)
        i += 1
    flush(n)
    return results


def main():
    ap = argparse.ArgumentParser(description="提取 EXE 内嵌 SJIS 文本串")
    ap.add_argument("--disc-dir", default=str(DEFAULT_DISC_DIR), help="含 Track3/5 bin 的目录")
    ap.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    ap.add_argument("--files", default=",".join(DEFAULT_FILES))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--min-len", type=int, default=4)
    args = ap.parse_args()

    entries = {}
    for r in csv.DictReader(Path(args.manifest).open(encoding="utf-8-sig")):
        if r["type"] == "FILE":
            entries[r["path"]] = (int(r["lba"]), int(r["size"]))

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    disc_dir = Path(args.disc_dir)

    rows = []
    for name in args.files.split(","):
        name = name.strip()
        if name not in entries:
            print(f"[skip] {name} 不在 manifest")
            continue
        lba, size = entries[name]
        data = read_file_user_data(disc_dir, lba, size)
        hits = scan_strings(data, args.min_len)
        with (outdir / f"{name}.txt").open("w", encoding="utf-8") as f:
            for off, s in hits:
                try:
                    t = s.decode("cp932")
                except Exception:
                    t = s.decode("cp932", errors="replace")
                f.write(f"[{off:#x}] {t}\n")
        rows.append(dict(file=name, lba=lba, size=size, strings=len(hits),
                         bytes_total=sum(len(s) for _, s in hits)))
        print(f"{name}: {len(hits)} 串, 共 {sum(len(s) for _, s in hits)} 字节 → {outdir}/{name}.txt")

    with (outdir / "summary.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["file", "lba", "size", "strings", "bytes_total"])
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
