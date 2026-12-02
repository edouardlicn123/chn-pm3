#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对比 44 个 EVX 补丁与原版解压后每段的控制符（\\x1b 指令、\\n、\\x00 段结构）。

用途：汉化译文若丢失/新增换行或转义指令，会导致菜单/选项行布局错位
（选项上移、红条与文字错位等渲染偏移）。本工具静态定位这类破坏。

用法::
  python3 tools/audit/evx_control_diff.py                 # 全部 44 个 EVX
  python3 tools/audit/evx_control_diff.py --file 2INIT.EVX
  python3 tools/audit/evx_control_diff.py --max-show 5
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from extract_dc_evx import decompress  # noqa: E402

ORIG_DIR = ROOT / "reference/dc-game-extracted/EVX"
PATCH_DIR = ROOT / "patches/EVX-hant"


def ctrl_profile(seg: bytes):
    """提取段内控制符签名：\\x1b 序列列表 + \\n 计数。"""
    esc = re.findall(rb"\x1b.[0-9A-Za-z%,.\-]*", seg)
    return esc, seg.count(b"\n")


def main() -> int:
    ap = argparse.ArgumentParser(description="EVX 补丁 vs 原版 控制符差异审计")
    ap.add_argument("--file", default=None, help="只审计指定 EVX 文件名")
    ap.add_argument("--max-show", type=int, default=8, help="每文件最多展示的差异数")
    args = ap.parse_args()

    files = [Path(args.file)] if args.file else sorted(PATCH_DIR.glob("*.EVX"))
    total_diff_files = 0
    total_diffs = 0
    for pf in files:
        of = ORIG_DIR / pf.name
        if not of.exists():
            print(f"[skip] {pf.name}: 原版缺失")
            continue
        ro = decompress(of.read_bytes(), 0x18, 2, 0, expected=None)
        rp = decompress(pf.read_bytes(), 0x18, 2, 0, expected=None)
        # 跳过 16 字节 EVX0 头再分段（头内零字节会污染 split）
        so, sp = ro[16:].split(b"\x00"), rp[16:].split(b"\x00")
        problems = []
        if len(so) != len(sp):
            problems.append(f"段数变化 {len(so)} -> {len(sp)}")
        for i, (a, b) in enumerate(zip(so, sp)):
            eo, no = ctrl_profile(a)
            ep, np_ = ctrl_profile(b)
            # 控制符"种类+数量"签名对比（参数数值允许变，如颜色/坐标微调）
            sig_o = [e.split(b"0123456789")[0][:3] if False else e[:2] for e in eo]
            sig_p = [e[:2] for e in ep]
            if sig_o != sig_p or no != np_:
                problems.append(
                    f"seg{i}: esc签名 {sig_o} -> {sig_p}, \\n {no} -> {np_}"
                )
        if problems:
            total_diff_files += 1
            total_diffs += len(problems)
            print(f"=== {pf.name}: {len(problems)} 处差异")
            for p in problems[: args.max_show]:
                print(f"   {p}")
            if len(problems) > args.max_show:
                print(f"   ... 还有 {len(problems) - args.max_show} 处")
    if total_diff_files == 0:
        print("全部 EVX 控制符签名与换行数与原版一致：无破坏。")
        return 0
    print(f"\n共 {total_diff_files} 个文件、{total_diffs} 处控制符/换行差异。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
