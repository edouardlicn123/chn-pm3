#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""借字码位迁移定向重编工具。

背景（2026-12-02）：slot_allocation 把「讲」「呢」借到 0x90C1/0x89ED——
这两个码位是「醒」「駕」的 cp932 原生码。XP 繁中译文后来用到了醒/駕，
字形槽已被讲/覆盖 → 醒/駕 显示成错字。修复：醒→0x88AE(旭)、駕→0x88B0(芦)
（原字均不在任何显示文本中），分配表加行、字库写新字形后，已写进镜像的
旧码段需要按本表的映射定向重编。

只动列出的段（解压→段内字节替换→重压缩→回读校验→扇区对齐写回），
不做全量重编，避免夹带 DB 演进带来的其他变化。

用法：
  python3 tools/patch_recode_borrow.py --dry-run   # 只打印计划与命中
  python3 tools/patch_recode_borrow.py -w          # 写 EVX 补丁 + 镜像
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from extract_dc_evx import decompress  # noqa: E402
from pack_dc_evx import compress  # noqa: E402
from patch_hidden_fill import read_region, write_region, DEFAULT_DISC  # noqa: E402

# 常规区 EVX 补丁：(文件名, raw 段索引) -> (旧码, 新码, 说明)
RECODES_EVX = {
    ("2EVENT.EVX", 4101): (0x90C1, 0x88AE, "日文残留弹出标签 醒"),
    ("3M01.EVX", 152): (0x89ED, 0x9FC1, "旧分配 鏟@89ed 残留 → 现行 9fc1"),
}

# 隐藏区容器：(container_idx, raw_idx 或 None=按文本找) -> (旧码, 新码, 说明)
RECODES_DISC = [
    (74, 38, 0x90C1, 0x88AE, "SCDL 时光倒流 甦醒"),
    (92, 1, 0x90C1, 0x88AE, "_LOADGAM 甦醒"),
    (89, None, 0x89ED, 0x88B0, "_AFTER 官方段 大駕光臨"),
]

EVX_DIR = ROOT / "patches/EVX-hant"


def recode_segment(seg: bytes, old: int, new: int) -> bytes:
    return seg.replace(old.to_bytes(2, "big"), new.to_bytes(2, "big"))


def main() -> None:
    ap = argparse.ArgumentParser(description="借字码位迁移定向重编")
    ap.add_argument("-w", "--write", action="store_true")
    ap.add_argument("--disc", default=str(DEFAULT_DISC))
    args = ap.parse_args()

    changed_files = []
    # ---- 1) 常规区 EVX 补丁 ----
    for (name, si), (old, new, note) in RECODES_EVX.items():
        p = EVX_DIR / name
        b = p.read_bytes()
        declared = int.from_bytes(b[4:6], "little")
        raw = decompress(b, 0x18, 2, 0, expected=declared)
        segs = raw.split(b"\x00")
        seg = segs[si]
        if old.to_bytes(2, "big") not in seg:
            print(f"EVX {name} seg{si}: 未找到旧码 {old:#06x}，跳过（可能已重编）")
            continue
        new_seg = recode_segment(seg, old, new)
        segs[si] = new_seg
        new_raw = b"\x00".join(segs)
        blob = b[:24] + compress(new_raw)
        back = decompress(blob, 0x18, 2, 0, expected=declared)
        assert back == new_raw, f"{name} 回读不一致"
        if len(blob) > len(b):
            print(f"EVX {name} seg{si}: 重压缩溢出 {len(blob)}>{len(b)}，放弃")
            continue
        print(f"EVX {name} seg{si}: {old:#06x}->{new:#06x} comp={len(blob)}/{len(b)}  {note}")
        if args.write:
            # 槽位补齐（与镜像写回同规则：补 0x00 到原大小）
            blob = blob + b"\x00" * (len(b) - len(blob))
            p.write_bytes(blob)
            changed_files.append(name)

    # ---- 2) 隐藏区容器（镜像 Track5 GAP 区） ----
    disc = Path(args.disc)
    reg = bytearray(read_region(disc))
    hits = [m.start() for m in __import__("re").finditer(b"ABP_", reg)]
    n_changed = 0
    for ci, ki, old, new, note in RECODES_DISC:
        h = hits[ci]
        nh = hits[ci + 1] if ci + 1 < len(hits) else len(reg)
        chunk = bytes(reg[h:nh])
        declared = int.from_bytes(chunk[4:6], "little")
        raw = decompress(chunk, 0x18, 2, 0, expected=declared)
        segs = raw.split(b"\x00")
        # 选段
        if ki is not None:
            import sqlite3
            con = sqlite3.connect(ROOT / "data/text/pm_text.sqlite3")
            row = con.execute(
                "SELECT raw_idx FROM hidden_seg_map WHERE container_idx=? AND kept_idx=?",
                (ci, ki)).fetchone()
            targets = [row[0]] if row and row[0] is not None else []
            con.close()
        else:
            # 按解码文本特征找（駕段：含 光臨 且含旧码）
            targets = [i for i, s in enumerate(segs)
                       if old.to_bytes(2, "big") in s and "光臨".encode("cp932") in s]
        for ri in targets:
            seg = segs[ri]
            if old.to_bytes(2, "big") not in seg:
                print(f"#{ci} seg{ri}: 旧码 {old:#06x} 不在段内，跳过")
                continue
            segs[ri] = recode_segment(seg, old, new)
            print(f"#{ci} seg{ri}: {old:#06x}->{new:#06x}  {note}")
        if not targets:
            print(f"#{ci}: 未找到目标段，跳过")
            continue
        new_raw = b"\x00".join(segs)
        blob = chunk[:24] + compress(new_raw)
        back = decompress(blob, 0x18, 2, 0, expected=declared)
        assert back == new_raw, f"#{ci} 回读不一致"
        if len(blob) > len(chunk):
            print(f"#{ci}: 重压缩溢出 {len(blob)}>{len(chunk)}，放弃")
            continue
        if args.write:
            padded = blob + b"\x00" * (len(chunk) - len(blob))
            reg[h:nh] = padded
            n_changed += 1
        else:
            print(f"#{ci}: comp={len(blob)}/{len(chunk)} (dry-run)")

    if args.write:
        write_region(disc, bytes(reg))
        print(f"已扇区对齐写回 {disc}（{n_changed} 容器）")
    else:
        print("（dry-run，未写盘）")


if __name__ == "__main__":
    main()
