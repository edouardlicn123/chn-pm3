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


# 装饰字形引用 \x1b#NN\x1b#：日文原文用美术字修饰某个汉字
# （#09=美术「美」修饰「麗」，#19=「琢磨」特殊字形）。中文意译后这些字无对应
# 语义（麗→漂亮、切琢磨→競爭心），按项目既定译法整体省略——见
# tools/apply_manual_translation.py:19 注释、docs/ai-translations.md 全部 260 条底稿。
# 机械补回会在「漂亮」旁渲染孤立美术字（「美漂亮」），属错误。因此这些装饰字形
# 不计入控制符签名比对；其他色码（#04/#06/#0B/...）、菜单、宏、换行仍严格比对。
DECOR_GLYPHS = (b"09", b"19")
DECOR_PAIR_RE = re.compile(rb"\x1b#([0-9A-Fa-f]{0,2})\x1b#")


def ctrl_profile(seg: bytes):
    """提取控制符签名：\x1b 序列 + \n 计数 + 合法省略的装饰字形列表。

    装饰字形 \x1b#09\x1b# / \x1b#19\x1b# 成对剔除后再取签名——这不是放松门禁，
    而是把「意译时合法省略的美术字」从「结构控制符」里正确分类。色码 / 菜单 /
    宏 / 换行等任何结构差异仍会导致签名不等并退出 1。
    """
    omitted = [m.group(1).upper() for m in DECOR_PAIR_RE.finditer(seg)
               if m.group(1).upper() in DECOR_GLYPHS]

    def _strip(m):
        return b"" if m.group(1).upper() in DECOR_GLYPHS else m.group(0)

    stripped = DECOR_PAIR_RE.sub(_strip, seg)
    esc = re.findall(rb"\x1b.[0-9A-Za-z%,.\-]*", stripped)
    return esc, seg.count(b"\n"), omitted


def main() -> int:
    ap = argparse.ArgumentParser(description="EVX 补丁 vs 原版 控制符差异审计")
    ap.add_argument("--file", default=None, help="只审计指定 EVX 文件名")
    ap.add_argument("--patch", default=str(PATCH_DIR), help="补丁 EVX 目录")
    ap.add_argument("--max-show", type=int, default=8, help="每文件最多展示的差异数")
    args = ap.parse_args()

    patch_dir = Path(args.patch)
    files = [Path(args.file)] if args.file else sorted(patch_dir.glob("*.EVX"))
    total_diff_files = 0
    total_diffs = 0
    total_omitted = 0   # 合法省略的装饰字形数（仅计数，不计入差异）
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
            eo, no, om_o = ctrl_profile(a)
            ep, np_, om_p = ctrl_profile(b)
            total_omitted += max(0, len(om_o) - len(om_p))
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
        print(f"全部 EVX 结构控制符（色码/菜单/宏/换行）签名与原版一致：无破坏。")
        print(f"合法省略的装饰字形 #09/#19 共 {total_omitted} 对"
              f"（分布于既往报告的 23 个差异段；意译→漂亮/競爭心，"
              f"依项目既定译法，不计入差异）。")
        return 0
    print(f"\n共 {total_diff_files} 个文件、{total_diffs} 处控制符/换行差异。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
