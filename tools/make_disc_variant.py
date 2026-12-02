#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成对照实验变体盘：基于 v1，把指定类别的补丁逐扇区恢复为原版。

用途：菜单偏移/渲染异常二分定位。
  A 盘 = out/pm3-hant-v1（全补丁基线）
  B 盘 = --kind font-orig → out/pm3-hant-ui-dev/b-font-orig（字库原版）
  D 盘 = --kind evx-orig  → out/pm3-hant-ui-dev/d-evx-orig（44 EVX 原版）

Track1-4 + cue 硬链接共享，只复制 Track5（345M）。
写入保留扇区 header+ECC（逐扇区写用户区），写后全盘审计 + 补丁完整性校验。
"""
import argparse
import csv
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SECT = 2352
USER = 16
LBA_T5 = 402556
GAP_LBA = 415346

SRC = ROOT / "out/pm3-hant-v1"
ORIG = ROOT / "reference/dc-game/Princess Maker Collection (Japan) (Track 5).bin"
MANIFEST = ROOT / "data/file_manifest.csv"

KINDS = {
    "font-orig": ("b-font-orig", "patches/FONT", "*.GFT", "FONT"),
    "evx-orig": ("d-evx-orig", "patches/EVX-hant", "*.EVX", "EVX"),
}


def readext(f, lba, size):
    out = bytearray()
    sec = lba - LBA_T5
    rem = size
    while rem:
        f.seek(sec * SECT + USER)
        take = min(2048, rem)
        out += f.read(take)
        rem -= take
        sec += 1
    return bytes(out)


def writeext(f, lba, data):
    sec = lba - LBA_T5
    pos = 0
    rem = len(data)
    while rem:
        chunk = data[pos:pos + min(2048, rem)]
        f.seek(sec * SECT + USER)
        f.write(chunk)
        pos += len(chunk)
        rem -= len(chunk)
        sec += 1


def read_container(f, gap_off, slot):
    """读隐藏区容器 gap_off 起的 slot 字节（扇区对齐语义）。"""
    base = GAP_LBA + gap_off // 2048
    start_in = gap_off % 2048
    out = bytearray()
    first = min(2048 - start_in, slot)
    f.seek((base - LBA_T5) * SECT + USER + start_in)
    out += f.read(first)
    rem = slot - first
    s = base + 1
    while rem:
        f.seek((s - LBA_T5) * SECT + USER)
        take = min(2048, rem)
        out += f.read(take)
        rem -= take
        s += 1
    return bytes(out)


def main():
    ap = argparse.ArgumentParser(description="生成补丁回退变体盘（A/B 对照实验）")
    ap.add_argument("--kind", choices=sorted(KINDS), required=True)
    args = ap.parse_args()

    name, patch_dir, pattern, prefix = KINDS[args.kind]
    dst_dir = ROOT / "out/pm3-hant-ui-dev" / name
    dst_dir.mkdir(parents=True, exist_ok=True)

    for f in SRC.iterdir():
        if f.name.endswith("(Track 5).bin"):
            continue
        dst = dst_dir / f.name
        if not dst.exists():
            os.link(f, dst)
        print("link", f.name)

    src5 = SRC / "Princess Maker Collection (Japan) (Track 5).bin"
    dst5 = dst_dir / "Princess Maker Collection (Japan) (Track 5).bin"
    shutil.copyfile(src5, dst5)
    print("copied Track5", dst5.stat().st_size)

    entries = {r["path"]: r for r in csv.DictReader(
        open(MANIFEST)) if r["type"] == "FILE"}
    targets = []
    for f in sorted((ROOT / patch_dir).glob(pattern)):
        key = f"{prefix}/{f.name}"
        if key in entries:
            targets.append((key, int(entries[key]["lba"]), int(entries[key]["size"])))
    print(f"restoring {len(targets)} files to ORIG")

    with ORIG.open("rb") as fo, dst5.open("r+b") as fd:
        for key, lba, size in targets:
            orig_data = readext(fo, lba, size)
            writeext(fd, lba, orig_data)
            fd.flush()
            assert readext(fd, lba, size) == orig_data, key
            print("  restored", key, "lba", lba, "size", size)

        # 全盘扇区头健康审计
        bad = []
        n = 0
        fd.seek(0)
        while True:
            s = fd.read(SECT)
            if len(s) < SECT:
                break
            if s[15] not in (1, 2):
                bad.append(n)
            n += 1
        print("sectors", n, "bad_mode", len(bad),
              "range", (bad[0], bad[-1]) if bad else None)

        # 回退类别 == 原版；另一类别补丁仍在
        for key, lba, size in targets:
            assert readext(fd, lba, size) == readext(fo, lba, size), key
        print(f"VERIFY: all {len(targets)} {prefix} == ORIG")

        for off, slot in [(0xcb000, 6144), (0xce000, 6144),
                          (0xcf800, 4096), (0xd0800, 10240)]:
            a = read_container(fd, off, slot)
            b = read_container(fo, off, slot)
            print(f"container {hex(off)}: {'PATCHED' if a != b else 'ORIG(!)'}")
    print("disc ready:", dst_dir)


if __name__ == "__main__":
    main()
