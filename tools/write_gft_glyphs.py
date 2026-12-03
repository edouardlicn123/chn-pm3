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
from functools import lru_cache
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
    font = _font(font_path, px * UPSCALE)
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


@lru_cache(maxsize=16)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


@lru_cache(maxsize=64)
def _tofu(font_path: str, cell_h: int, threshold: int) -> bytes:
    """字体缺字时的 .notdef 位图（用私用区 U+E000 探测）。"""
    return render_char(chr(0xE000), font_path, cell_h, threshold)


def is_tofu(glyph: bytes, font_path: str, cell_h: int, threshold: int) -> bool:
    return glyph == _tofu(font_path, cell_h, threshold)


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
class GlyphEntry:
    char: str
    kind: str
    code: int
    index_h24: int
    original_char: str
    glyph_source: str


def load_allocation(csv_path: Path, all_chars: bool = False) -> List[GlyphEntry]:
    entries: List[GlyphEntry] = []
    with open(csv_path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            if not all_chars and row["kind"] != "borrow":
                continue
            entries.append(GlyphEntry(
                char=row["char"], kind=row["kind"],
                code=int(row["sjis_code"], 16),
                index_h24=int(row["glyph_index"]),
                original_char=row["original_char"],
                glyph_source=row["glyph_source"]))
    if not entries:
        raise SystemExit("错误: 分配表中没有可写入的字形")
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
    ap = argparse.ArgumentParser(description="TTF 字形写入 GFT 槽位")
    ap.add_argument("--allocation", default="data/text/slot_allocation.csv")
    ap.add_argument("--font-dir", default="reference/dc-game-extracted/FONT")
    ap.add_argument("--out-dir", default="patches/FONT")
    ap.add_argument("--lang", default=None,
                    help="按 pm3.toml 取该盘默认分配表/字体/输出目录")
    ap.add_argument("--all-chars", action="store_true",
                    help="写入分配表全部字（冻结集全量重制），默认只写 borrow")
    ap.add_argument("--font", default=None)
    ap.add_argument("--fallback-font", default=None,
                    help="主字体缺字时的后备字体（缺字为日文专用形时用）")
    ap.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD)
    ap.add_argument("--only-chars", default="",
                    help="只处理这些字符（调试用），如 '妳爸說'")
    ap.add_argument("--sheet", default="work/fontcmp/borrow_sheet.png")
    ap.add_argument("--sheet-limit", type=int, default=480)
    args = ap.parse_args()

    font_path = args.font
    fallback_path = args.fallback_font
    if args.lang:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from config import load_config
        cfg = load_config()
        lang = cfg.lang(args.lang)
        args.allocation = str(cfg.path(lang.allocation))
        args.out_dir = str(cfg.path(lang.font_patch_dir))
        args.font_dir = str(cfg.path(cfg.font_dir))
        font_path = font_path or str(cfg.path(cfg.font_tc))
        if fallback_path is None and lang.code == "zht":
            sc = cfg.path(cfg.font_sc)
            fallback_path = str(sc) if sc.exists() else None
    font_path = font_path or DEFAULT_FONT

    entries = load_allocation(Path(args.allocation), args.all_chars)
    if args.only_chars:
        keep = set(args.only_chars)
        entries = [e for e in entries if e.char in keep]

    zn1, zn2 = build_book_index()
    font_dir = Path(args.font_dir)
    out_dir = Path(args.out_dir)

    # 分配表 index 与码位序列必须同代：索引若按旧枚举（漏 NEC-IBM 区
    # 兼容表意字/EEED/EEEE）计算会整体前移，写入错误字形（009 §9.5）。
    for e in entries:
        expect = zn1.get(e.code, zn2.get(e.code))
        if expect is None:
            raise SystemExit(f"{e.char!r}: 码 {e.code:04x} 不在字库序列")
        if expect != e.index_h24:
            raise SystemExit(
                f"{e.char!r} 码 {e.code:04x}: 分配表 glyph_index="
                f"{e.index_h24}，字库序列为 {expect}；分配表与枚举不同代，"
                f"请重跑 tools/alloc_full.py")

    # 1. 渲染（按 cell 高度各渲染一份）
    rendered: Dict[Tuple[str, int], bytes] = {}
    ink_stats: Dict[int, List[float]] = {24: [], 22: [], 32: []}
    problems: List[str] = []
    preserved: List[str] = []      # 主字体缺字且为原生字：保留原版日文字形
    preserve_blank: List[str] = [] # 保留原版但原版字形也为空（与改动前一致）
    fallback_used: List[str] = []  # 主字体缺字：用后备字体渲染
    for e in entries:
        use_font = font_path
        proto = None
        try:
            proto = render_char(e.char, font_path, 24, args.threshold)
        except ValueError as exc:
            problems.append(f"{e.char!r}: {exc}")
            continue
        if is_tofu(proto, font_path, 24, args.threshold):
            if e.kind != "borrow":
                # 原生字缺字 = 日文专用形；保留原版字形，避免日文残留显示空框
                preserved.append(e.char)
                idx = zn1.get(e.code, zn2.get(e.code))
                if idx is not None:
                    book = font_dir / f"H24{'ZN1' if e.code in zn1 else 'ZN2'}.GFT"
                    with open(book, "rb") as fh:
                        fh.seek(16 + idx * 72)
                        if not any(fh.read(72)):
                            preserve_blank.append(e.char)
                continue
            fb = None
            if fallback_path:
                try:
                    candidate = render_char(e.char, fallback_path, 24, args.threshold)
                    if not is_tofu(candidate, fallback_path, 24, args.threshold):
                        fb = candidate
                except ValueError:
                    pass
            if fb is None:
                problems.append(f"{e.char!r}: 主/后备字体均缺字，借字无法渲染")
                continue
            use_font = fallback_path
            fallback_used.append(e.char)
        for cell_h in (24, 22, 32):
            try:
                g = render_char(e.char, use_font, cell_h, args.threshold)
            except ValueError as exc:
                problems.append(f"{e.char!r}: {exc}")
                continue
            if not any(g):
                problems.append(f"{e.char!r}: 渲染结果全空 (cell_h={cell_h})")
                continue
            if is_tofu(g, use_font, cell_h, args.threshold):
                problems.append(f"{e.char!r}: 后备字体仍缺字 (cell_h={cell_h})")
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
    print("\n=== 字形来源 ===")
    print(f"  主字体   : {font_path}")
    print(f"  后备字体 : {fallback_path}")
    print(f"  渲染字数 : {len({c for c, _ in rendered})}")
    print(f"  保留原版 : {len(preserved)} 字 {'（日文专用形）' if preserved else ''}"
          f"{'：' + ''.join(preserved[:60]) if preserved else ''}")
    print(f"  后备渲染 : {len(fallback_used)} 字"
          f"{'：' + ''.join(fallback_used) if fallback_used else ''}")
    if preserve_blank:
        print(f"  原版即空 : {len(preserve_blank)} 字 {''.join(preserve_blank)}"
              "（未改动，与原盘一致）")
    print("\n=== 渲染墨占比 ===")
    for cell_h, rs in ink_stats.items():
        if rs:
            print(f"  {cell_h}px: n={len(rs)} mean={sum(rs)/len(rs):.3f} "
                  f"min={min(rs):.3f} max={max(rs):.3f}")

    if args.sheet and not args.only_chars:
        chars = [e.char for e in entries if (e.char, 24) in rendered]
        if args.sheet_limit and len(chars) > args.sheet_limit:
            borrows = [e.char for e in entries if e.kind == "borrow"
                       and (e.char, 24) in rendered]
            rest = [c for c in chars if c not in set(borrows)]
            keep = borrows[:args.sheet_limit]
            keep += rest[:max(0, args.sheet_limit - len(keep))]
            chars = keep
        save_sheet(chars, {ch: rendered[(ch, 24)] for ch in chars},
                   Path(args.sheet))
        print(f"样张: {args.sheet}（{len(chars)} 字）")

    if problems:
        print("\n=== 问题清单 ===")
        for p in problems:
            print(f"  [!] {p}")
    print(f"\n结论: {'PASS' if all_ok and not problems else 'FAIL'}")
    sys.exit(0 if all_ok and not problems else 1)


if __name__ == "__main__":
    main()
