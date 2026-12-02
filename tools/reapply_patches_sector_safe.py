#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扇区对齐补丁回填器（花字根因修复后的正式写盘工具）。

背景：expE 差分实验把 FONT(10) + EVX(44) 全恢复成原版，之后只补回了
隐藏区四容器（NAMEIN/_talk0/1/2），忘了补回 FONT/EVX。症状：状态面板、
商店、存档菜单全是日文，JIS 外借字显示为乱码。

本工具从 patches/FONT + patches/EVX-hant 读取补丁，按 MODE1/2352 扇区
对齐方式（seek 到 sector*2352+16，只写 2048 用户字节，保留 header+ECC）
写回镜像，绝不触碰扇区头——这是花字根因（扇区头被连续字节写摧毁）的
正式修复路径。

用法:
  python3 tools/reapply_patches_sector_safe.py --disc DIR [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECT = 2352
USER = 16
USER_SIZE = 2048
LBA_T5 = 402556
LBA_T3 = 45000
TRACK3 = "Princess Maker Collection (Japan) (Track 3).bin"
TRACK5 = "Princess Maker Collection (Japan) (Track 5).bin"

PATCH_SETS = [
    ("FONT", Path("patches/FONT")),
    ("EVX", Path("patches/EVX-hant")),
]


def locate(lba: int):
    if lba < LBA_T5 - 1000:
        return TRACK3, lba - LBA_T3
    return TRACK5, lba - LBA_T5


def load_manifest():
    out = {}
    with (ROOT / "data/file_manifest.csv").open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["type"] != "FILE":
                continue
            out[row["path"].lstrip("/").replace("\\", "/")] = {
                "size": int(row["size"]), "lba": int(row["lba"])}
    return out


def build_plan():
    entries = load_manifest()
    plan = []
    for prefix, patch_dir in PATCH_SETS:
        d = ROOT / patch_dir
        if not d.is_dir():
            print(f"[warn] missing patch dir {d}", file=sys.stderr)
            continue
        for pf in sorted(d.rglob("*")):
            if not pf.is_file():
                continue
            rel = pf.relative_to(d).as_posix()
            key = f"{prefix}/{rel}"
            if key not in entries:
                print(f"[warn] {key} not in manifest, skip", file=sys.stderr)
                continue
            info = entries[key]
            blob = pf.read_bytes()
            if len(blob) > info["size"]:
                print(f"[warn] {key} oversize {len(blob)}>{info['size']}, skip", file=sys.stderr)
                continue
            # 补齐到 manifest size（同 write_dc_disc.padded_payload 策略）
            payload = blob + b"\x00" * (info["size"] - len(blob))
            plan.append((key, info, payload))
    return plan


def write_sector_safe(fp, sector: int, payload: bytes, verify_fp=None):
    """逐扇区写用户区，保留 header(16)+ECC(288)。"""
    pos = 0
    s = sector
    while pos < len(payload):
        chunk = payload[pos:pos + USER_SIZE]
        fp.seek(s * SECT + USER)
        fp.write(chunk)
        pos += len(chunk)
        s += 1


def read_extent(fp, info: dict) -> bytes:
    _, sector = locate(info["lba"])
    rem = info["size"]
    out = bytearray()
    while rem:
        fp.seek(sector * SECT + USER)
        n = min(USER_SIZE, rem)
        out += fp.read(n)
        rem -= n
        sector += 1
    return bytes(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--disc", type=Path, default=ROOT / "out/pm3-hant",
                    help="目录，含 Track3/Track5 .bin")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    plan = build_plan()
    print(f"patch plan: {len(plan)} files")
    by_track = {TRACK3: [], TRACK5: []}
    for key, info, payload in plan:
        track, sector = locate(info["lba"])
        by_track[track].append((key, info, payload, sector))
        print(f"  {key:26s} {len(payload):7d}B lba={info['lba']} -> {track[:12]} sec={sector}")

    if args.dry_run:
        print("dry run: no image written")
        return 0

    handles = {}
    try:
        for track, items in by_track.items():
            if not items:
                continue
            fp = (args.disc / track).open("r+b")
            handles[track] = fp
            for key, info, payload, sector in items:
                write_sector_safe(fp, sector, payload)
            fp.flush()
            print(f"wrote {len(items)} files into {track}")
        # 校验用户数据 + 扇区头（与原版对照）
        ref_handles = {}
        try:
            for track in by_track:
                rp = ROOT / "reference/dc-game" / track
                if rp.is_file():
                    ref_handles[track] = rp.open("rb")
            for key, info, payload, sector in items_all(by_track):
                track, _ = locate(info["lba"])
                fp = handles[track]
                if read_extent(fp, info) != payload:
                    print(f"FAIL verify: {key} user data", file=sys.stderr)
                    return 1
                rp = ref_handles.get(track)
                if rp:
                    for pg in range((info["size"] + USER_SIZE - 1) // USER_SIZE):
                        s = sector + pg
                        fp.seek(s * SECT); cur = fp.read(16)
                        rp.seek(s * SECT); ref = rp.read(16)
                        if cur != ref:
                            print(f"FAIL verify: {key} sector header @{s}", file=sys.stderr)
                            return 1
        finally:
            for fh in ref_handles.values():
                fh.close()
    finally:
        for fh in handles.values():
            fh.close()
    print("verify PASS: user data matches patch; sector headers intact")
    return 0


def items_all(by_track):
    for items in by_track.values():
        for it in items:
            yield it


if __name__ == "__main__":
    raise SystemExit(main())
