#!/usr/bin/env python3
"""EVX/容器 行宽审计：找出补丁引入的「幻影折行」风险段。

背景（菜单偏移根因，2026-12-02）：
  游戏菜单窗口按"可见宽度"（全角=2 半角位、半角=1）渲染并折行，
  菜单项按行数底部锚定。等长回填在段尾补的 0x20 若使末行可见宽度
  超过原版（≈窗口宽），会折出一条幻影空行，菜单整体上移一行，
  第一项被裁出窗口顶——即"菜单偏移/选项上移+裁切"现象。

审计规则：
  对每个段计算逐行可见宽度（控制序列 \x1b... 0 宽，\n 换行），
  比较原版 vs 补丁。报告：
    A) 补丁某行宽 > 原版同位置行宽且原版行宽 >= 10（贴边行）——高危；
    B) 补丁行数 > 原版行数（直接多行）——高危；
    C) 含 \\x1b[ 菜单标记的段优先展示。

用法：
  python3 tools/audit/evx_line_width_audit.py                       # 全部（hant）
  python3 tools/audit/evx_line_width_audit.py --version hans       # 简体补丁
  python3 tools/audit/evx_line_width_audit.py --file 2INIT         # 指定
  python3 tools/audit/evx_line_width_audit.py --all-lines          # 不限菜单段

对比基准：原版 reference/dc-game-extracted/EVX vs 补丁 patches/EVX-{hant,hans}，
直接解压二进制逐段算可见宽度。不查 DB（DB 的 pm3xp.zh_hant 全空，旧实现因此空跑）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from extract_dc_evx import decompress  # noqa: E402
from patch_evx_text import SjisEncoder, decode_sjis  # noqa: E402

ORIG_DIR = ROOT / "reference" / "dc-game-extracted" / "EVX"
PATCH_DIRS = {
    "hant": ROOT / "patches" / "EVX-hant",
    "hans": ROOT / "patches" / "EVX-hans",
    "zht": ROOT / "patches" / "EVX-zht",
}
ALLOCS = {
    "hant": ROOT / "data" / "text" / "slot_allocation.csv",
    "hans": ROOT / "data" / "text" / "slot_allocation.csv",
    "zht": ROOT / "data" / "text" / "alloc_zht.csv",
}
FONT_DIR = ROOT / "reference" / "dc-game-extracted" / "FONT"


def visible_tokens(bs: bytes):
    """(类型, 宽度) 流：W=全角 2、H=半角 1、NL=换行、MAC=宏(按全角 2 估)。"""
    out = []
    i, n = 0, len(bs)
    while i < n:
        b = bs[i]
        if b == 0x1B:
            j = i + 1
            if j < n and bs[j:j + 1] == b"%":
                j += 1
                while j < n and (chr(bs[j]).isalnum() or bs[j:j + 1] == b"_"):
                    j += 1
                out.append(("MAC", 2))
                i = j
                continue
            if j < n and bs[j:j + 1] in (b"[", b"]"):
                i = j + 3 if bs[j:j + 1] == b"[" else j + 1
                continue
            i = j + 1
            while i < n and 0x20 <= bs[i] < 0x7F and bs[i:i + 1] != b"%":
                i += 1
            continue
        if b == 0x0A:
            out.append(("NL", 0))
            i += 1
            continue
        if 0x81 <= b <= 0x9F or 0xE0 <= b <= 0xFC:
            out.append(("W", 2))
            i += 2
            continue
        out.append(("H", 1))
        i += 1
    return out


def line_widths(bs: bytes):
    res, w = [], 0
    for t, cw in visible_tokens(bs):
        if t == "NL":
            res.append(w)
            w = 0
            continue
        w += cw
    res.append(w)
    return res


def has_menu(bs: bytes) -> bool:
    return b"\x1b[" in bs


def audit(only: str | None = None, version: str = "hant",
          all_lines: bool = False):
    """对比原版与补丁二进制，返回 (problems, n_files, n_segs, n_menu)。

    problems 元素：(name, seg_idx, orig_widths, patch_widths, orig_text, patch_text)。
    n_menu 为实际参与风险判定的菜单段数（含 \\x1b[ 且内容有变化）。"""
    patch_dir = PATCH_DIRS[version]
    enc = SjisEncoder(str(ALLOCS[version]), str(FONT_DIR))
    problems = []
    n_files = n_segs = n_menu = 0
    for pf in sorted(patch_dir.glob("*.EVX")):
        if only and only not in pf.name:
            continue
        of = ORIG_DIR / pf.name
        if not of.exists():
            print(f"[skip] {pf.name}: 原版缺失")
            continue
        try:
            ro = decompress(of.read_bytes(), 0x18, 2, 0, expected=None)
            rp = decompress(pf.read_bytes(), 0x18, 2, 0, expected=None)
        except Exception as exc:
            print(f"[skip] {pf.name}: 解压失败 {exc}")
            continue
        n_files += 1
        so = ro[16:].split(b"\x00")
        sp = rp[16:].split(b"\x00")
        for i in range(min(len(so), len(sp))):
            n_segs += 1
            a, b = so[i], sp[i]
            if a == b:
                continue
            if not (has_menu(a) or has_menu(b)):
                if not all_lines:
                    continue
            n_menu += 1
            ow, pw = line_widths(a), line_widths(b)
            risky = (len(pw) > len(ow)
                     or any(p > o and o >= 10 for p, o in zip(pw, ow)))
            if risky:
                problems.append((pf.name, i, ow, pw,
                                 a.decode("cp932", "replace"),
                                 decode_sjis(b, enc)))
    return problems, n_files, n_segs, n_menu


def main() -> int:
    ap = argparse.ArgumentParser(description="EVX 行宽/幻影折行审计")
    ap.add_argument("--version", choices=("hant", "hans", "zht"), default="hant",
                    help="审计哪个补丁目录（默认 hant）")
    ap.add_argument("--file", default=None, help="只审计文件名含此子串的")
    ap.add_argument("--all-lines", action="store_true",
                    help="不限菜单段（默认只报含 \\x1b[ 的段）")
    args = ap.parse_args()
    problems, nf, ns, nm = audit(args.file, args.version, args.all_lines)
    scope = "全部段" if args.all_lines else "菜单段"
    print(f"检查文件 {nf} / 段 {ns} / 参与判定{scope} {nm}")
    print(f"行宽溢出风险: {len(problems)} 处")
    for name, seq, ow, pw, ot, pt in problems:
        print(f"  {name} seg{seq}: orig={ow} patch={pw}")
        print(f"    o={ot!r}")
        print(f"    p={pt!r}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
