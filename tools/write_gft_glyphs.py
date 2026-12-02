#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GFT 字形写入工具：把缺字（borrow 槽位）用 TTF 渲染成 1bit 点阵写入 GFT。

流程（见 docs/slot-allocation.md 第 6 节）：

  1. 读 slot_allocation.csv 的 borrow 行（char / sjis_code / glyph_index）；
  2. 用思源黑体 Medium 把每个借字渲染为 1bit 点阵：
       H24/M24/N24 = 24×24（字号 23）
       M22         = 24×22（字号 21）
       G32         = 32×32（字号 31）
     渲染参数经与 DC 原字形墨占比标定（work/fontcmp/calibrate.py）：
     px=23 th=110 时平均墨占比差 +0.056，视觉粗细最接近。
  3. 对 5 个字号前缀 × ZN1/ZN2 共 10 个分册，把字形写入
     offset 16 + index × glyph_bytes（其余字节保持原样）；
  4. 回读校验：所有写入槽位逐字节比对，其余区域哈希不变；
  5. 输出样张 PNG 供人工复核。

用法::

  python3 tools/write_gft_glyphs.py \
      --allocation data/text/slot_allocation.csv \
      --font-dir reference/dc-game-extracted/FONT \
      --out-dir patches/FONT \
      --sheet work/fontcmp/borrow_sheet.png
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gft_slots import enumerate_cp932_kanji_codes, read_gft_header  # noqa: E402

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

# ---------------------------------------------------------------------------
# 渲染参数（标定结果）
# ---------------------------------------------------------------------------

DEFAULT_FONT = "/usr/share/fonts/opentype/source-han-cjk/SourceHanSansSC-Medium.otf"
DEFAULT_THRESHOLD = 110
UPSCALE = 4

# cell 高度 -> (渲染字号 em px, 位图宽, 位图高)
SIZE_SPEC = {
    24: (23, 24, 24),   # H24 / M24 / N24
    22: (21, 24, 22),   # M22（宽仍 24 像素，仅高度 22）
    32: (31, 32, 32),   # G32
}

PREFIXES = ("H24", "M24", "M22", "N24", "G32")


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------

def render_char(ch: str, font_path: str, cell_h: int, threshold: int) -> bytes:
    """渲染单字为 1bit 位图（行优先、每行整字节、MSB 在前），返回原始字节。"""
    px, w, h = SIZE_SPEC[cell_h]
    font = ImageFont.truetype(font_path, px * UPSCALE)
    img = Image.new("L", (w * UPSCALE, h * UPSCALE), 255)
    d = ImageDraw.Draw(img)
    b = font.getbbox(ch)
    if b is None or b[2] <= b[0]:
        raise ValueError(f"字体无法渲染字符 {ch!r}")
    d.text(((w * UPSCALE - (b[2] - b[0])) // 2 - b[0],
            (h * UPSCALE - (b[3] - b[1])) // 2 - b[1]), ch, font=font, fill=0)
    img = img.resize((w, h), Image.LANCZOS)
    data = list(img.getdata())

    stride = (w + 7) // 8
    out = bytearray()
    for y in range(h):
        row = bytearray(stride)
        for x in range(w):
            if data[y * w + x] < threshold:
                row[x // 8] |= 0x80 >> (x % 8)
        out.extend(row)
    return bytes(out)


def glyph_to_bits(data: bytes, width: int, height: int) -> List[List[int]]:
    stride = (width + 7) // 8
    rows = []
    for y in range(height):
        bits = "".join(f"{b:08b}" for b in data[y * stride:(y + 1) * stride])
        rows.append([1 if c == "1" else 0 for c in bits[:width]])
    return rows


def ink_ratio(bits: List[List[int]]) -> float:
    return sum(sum(r) for r in bits) / (len(bits) * len(bits[0]))


# ---------------------------------------------------------------------------
# 槽位映射
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BorrowEntry:
    char: str
    code: int
    index_h24: int
    original_char: str
    glyph_source: str


def load_allocation(csv_path: Path) -> List[BorrowEntry]:
    entries: List[BorrowEntry] = []
    with open(csv_path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            if row["kind"] != "borrow":
                continue
            entries.append(BorrowEntry(
                char=row["char"], code=int(row["sjis_code"], 16),
                index_h24=int(row["glyph_index"]),
                original_char=row["original_char"],
                glyph_source=row["glyph_source"]))
    if not entries:
        raise SystemExit("错误: 分配表中没有 borrow 行")
    return entries


def build_book_index() -> Tuple[Dict[int, int], Dict[int, int]]:
    """code -> (ZN1 index / ZN2 index)，均为分册内 0-based 序号。"""
    main, ext = enumerate_cp932_kanji_codes()
    full = main + ext
    zn1 = {code: i for i, code in enumerate(full[:2965])}
    zn2 = {code: i for i, code in enumerate(full[2965:2965 + 3766])}
    return zn1, zn2


# ---------------------------------------------------------------------------
# 写入与校验
# ---------------------------------------------------------------------------

def patch_book(src_path: Path, dst_path: Path, writes: List[Tuple[int, bytes]],
               glyph_bytes: int) -> List[str]:
    """把 (index, data) 写入 GFT 副本，返回问题列表。"""
    data = bytearray(src_path.read_bytes())
    problems: List[str] = []
    for idx, glyph in writes:
        off = 16 + idx * glyph_bytes
        if off + glyph_bytes > len(data):
            problems.append(f"{src_path.name}: index {idx} 越界")
            continue
        data[off:off + glyph_bytes] = glyph
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    dst_path.write_bytes(bytes(data))
    return problems


def verify_book(src_path: Path, dst_path: Path,
                writes: List[Tuple[int, bytes]], glyph_bytes: int) -> List[str]:
    """回读校验：写入槽位逐字节一致，其余区域与原文件完全相同。"""
    src = src_path.read_bytes()
    dst = dst_path.read_bytes()
    problems: List[str] = []
    if len(src) != len(dst):
        problems.append(f"{src_path.name}: 大小变化 {len(src)} -> {len(dst)}")
        return problems
    mutated = set()
    for idx, glyph in writes:
        off = 16 + idx * glyph_bytes
        mutated.update(range(off, off + glyph_bytes))
        if dst[off:off + glyph_bytes] != glyph:
            problems.append(f"{src_path.name}#{idx}: 写入后回读不一致")
    diff = [i for i in range(len(src)) if src[i] != dst[i] and i not in mutated]
    if diff:
        problems.append(f"{src_path.name}: 槽位外 {len(diff)} 字节被意外改动")
    return problems


# ---------------------------------------------------------------------------
# 样张
# ---------------------------------------------------------------------------

def save_sheet(chars: List[str], rendered: Dict[str, bytes],
               out_path: Path, columns: int = 24) -> None:
    """样张：每个借字渲染为 H24 24×24 点阵网格。"""
    scale = 5
    cell, pad = 26, 1
    rows = (len(chars) + columns - 1) // columns
    img = Image.new("L", ((columns * cell + 1) * scale, (rows * cell + 1) * scale), 255)
    for i, ch in enumerate(chars):
        bits = glyph_to_bits(rendered[ch], 24, 24)
        cx, cy = i % columns, i // columns
        for y in range(24):
            for x in range(24):
                if bits[y][x]:
                    x0 = (cx * cell + pad + x) * scale
                    y0 = (cy * cell + pad + y) * scale
                    img.paste(0, (x0, y0, x0 + scale, y0 + scale))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description="TTF 字形写入 GFT 借用槽位")
    ap.add_argument("--allocation", default="data/text/slot_allocation.csv")
    ap.add_argument("--font-dir", default="reference/dc-game-extracted/FONT")
    ap.add_argument("--out-dir", default="patches/FONT")
    ap.add_argument("--font", default=DEFAULT_FONT)
    ap.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD)
    ap.add_argument("--only-chars", default="",
                    help="只处理这些字符（调试用），如 '妳爸說'")
    ap.add_argument("--sheet", default="work/fontcmp/borrow_sheet.png")
    args = ap.parse_args()

    entries = load_allocation(Path(args.allocation))
    if args.only_chars:
        keep = set(args.only_chars)
        entries = [e for e in entries if e.char in keep]

    zn1, zn2 = build_book_index()
    font_dir = Path(args.font_dir)
    out_dir = Path(args.out_dir)

    # 1. 渲染（按 cell 高度各渲染一份）
    rendered: Dict[Tuple[str, int], bytes] = {}
    ink_stats: Dict[int, List[float]] = {24: [], 22: [], 32: []}
    problems: List[str] = []
    for e in entries:
        for cell_h in (24, 22, 32):
            try:
                g = render_char(e.char, args.font, cell_h, args.threshold)
            except ValueError as exc:
                problems.append(f"{e.char!r}: {exc}")
                continue
            if not any(g):
                problems.append(f"{e.char!r}: 渲染结果全空 (cell_h={cell_h})")
                continue
            bits = glyph_to_bits(g, SIZE_SPEC[cell_h][1], SIZE_SPEC[cell_h][2])
            r = ink_ratio(bits)
            if r > 0.60 or r < 0.02:
                problems.append(
                    f"{e.char!r}: 墨占比 {r:.2f} 异常 (cell_h={cell_h})")
            ink_stats[cell_h].append(r)
            rendered[(e.char, cell_h)] = g

    # 2. 写入 10 个分册（5 字号 × ZN1/ZN2）；每个码只属于一个区
    all_ok = True
    for prefix in PREFIXES:
        writes_all: Dict[str, List[Tuple[int, bytes]]] = {"ZN1": [], "ZN2": []}
        for e in entries:
            if e.code in zn1:
                writes_all["ZN1"].append((zn1[e.code], e))
            elif e.code in zn2:
                writes_all["ZN2"].append((zn2[e.code], e))
            else:
                problems.append(f"{e.char!r} 码 {e.code:#06x} 不在 ZN1/ZN2 区")
                all_ok = False
        for zn in ("ZN1", "ZN2"):
            book = prefix + zn
            src = font_dir / f"{book}.GFT"
            if not src.exists():
                problems.append(f"缺少分册文件 {src}")
                all_ok = False
                continue
            info = read_gft_header(str(src))
            cell_h = info["height"]        # 头里的 width 字段是 stride 字节数
            writes: List[Tuple[int, bytes]] = []
            for idx, e in writes_all[zn]:
                g = rendered.get((e.char, cell_h))
                if g is None:
                    continue  # 渲染失败已在 problems 记录
                writes.append((idx, g))
            dst = out_dir / f"{book}.GFT"
            errs = patch_book(src, dst, writes, info["glyph_bytes"])
            problems.extend(errs)
            verrs = verify_book(src, dst, writes, info["glyph_bytes"])
            problems.extend(verrs)
            print(f"  {book}: 写入 {len(writes)} 槽 -> {dst}  "
                  f"{'OK' if not errs and not verrs else 'FAIL'}")
            if errs or verrs:
                all_ok = False

    # 3. 统计与样张
    print("\n=== 渲染墨占比 ===")
    for cell_h, rs in ink_stats.items():
        if rs:
            print(f"  {cell_h}px: n={len(rs)} mean={sum(rs)/len(rs):.3f} "
                  f"min={min(rs):.3f} max={max(rs):.3f}")

    if args.sheet and not args.only_chars:
        chars = [e.char for e in entries if (e.char, 24) in rendered]
        save_sheet(chars, {ch: rendered[(ch, 24)] for ch in chars},
                   Path(args.sheet))
        print(f"样张: {args.sheet}")

    if problems:
        print("\n=== 问题清单 ===")
        for p in problems:
            print(f"  [!] {p}")
    print(f"\n结论: {'PASS' if all_ok and not problems else 'FAIL'}")
    sys.exit(0 if all_ok and not problems else 1)


if __name__ == "__main__":
    main()
