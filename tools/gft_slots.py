#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DC GFT 字库槽位映射解析器。

GFT 是 16 字节头 + 定长 1bit 位图，字形按 JIS X 0208 / CP932 码顺序排列，
无独立码表。本模块把「字形 index」与「文本里的双字节码」精确对应起来。

实证依据（见 docs/font-coverage.md / font-solutions.md）：
  * H24ZN1 glyph 0..4 = 仝亜唖娃阿，对应 CP932 0x8157/0x889f/0x88a0/0x88a1/0x88a2
  * H24ZN2 glyph 0..1 = 腕/弌，对应 0x9872/0x989f
  * 因此 ZN1 = 全部主区(0x81-0x9f)汉字码的前 2965 个，
    ZN2 = 主区剩余 + 扩展区(0xe0-0xfc)汉字码，共 3766 个。

用法（作为库导入）::

    from gft_slots import SlotMap
    sm = SlotMap('reference/dc-game-extracted/FONT')
    sm.char_to_slot('夢')      # -> Slot(code=0x8ca4, book='H24ZN1', index=...)
    sm.slot_to_char(0x8141)    # -> '亜'
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Set, Tuple


HEADER_SIZE = 16
KANJI = ("\u4e00", "\u9fff")


def _is_kanji(ch: str) -> bool:
    return KANJI[0] <= ch <= KANJI[1]


@dataclass(frozen=True)
class Slot:
    """一个 GFT 字形槽位。"""

    code: int          # 双字节 Shift-JIS / CP932 码 (e.g. 0x8157)
    book: str          # 字库分册名，如 H24ZN1
    index: int         # 该字形在分册内的 0-based 序号
    char: str          # 该槽位原本代表的 Unicode 字符

    @property
    def code_hex(self) -> str:
        return f"{self.code:04x}"

    @property
    def bytes(self) -> bytes:
        return bytes((self.code >> 8, self.code & 0xFF))


#: MS cp932 未定义、但 DC 字库仍各占一个单元的 NEC 原版字符（按码序插回）
EXT_HOLE_CODES = (0xEEED, 0xEEEE)


def enumerate_cp932_kanji_codes() -> Tuple[List[int], List[int]]:
    """返回 (ZN1 区, ZN2 区) 的码位，按码位序排列。

    2026-11-30 实证修正：GFT 分册只收 JIS X 0208 汉字行（lead 0x88-0x9F + 0xE0-0xFC），
    符号区的拟汉字（如 0x8157「仝」）与 IBM 扩展尾段（0xFA40+）不在字库内。
    旧版把 0x81-0xA0 全域的汉字码混入，导致全部槽位映射 +1 漂移。

    2026-12-03 实证修正（状态栏「道檔 / 信嚙度」事故）：ext 区并非只收汉字。
    NEC-IBM 扩展区里的 48 个兼容表意字（U+FA0E 﨎、U+FA11 﨑、U+2170 ⅰ 等）
    与 0xEEED/0xEEEE 这两个空位在字库里都占单元；过滤它们会让其后全部槽位
    前移（德 0xED9E 前移 4、賴 0xEE92 前移 22），字形写到错误单元。
    实证：ZN2 count=3766 = 主区剩余 1410 + ext 2356；ext 末 4 单元
    3762..3765 的字形依次为 ￢ ￤ ＇ ＂，即 0xEEF9..0xEEFC。
    """
    main: List[int] = []
    ext: List[int] = list(EXT_HOLE_CODES)
    for b1 in range(0x88, 0xA0):
        for b2 in range(0x40, 0xFD):
            if b2 == 0x7F:
                continue
            code = (b1 << 8) | b2
            try:
                ch = bytes((b1, b2)).decode("shift_jis")
            except UnicodeDecodeError:
                continue
            if _is_kanji(ch):
                main.append(code)
    for b1 in range(0xE0, 0xEF):
        for b2 in range(0x40, 0xFD):
            if b2 == 0x7F:
                continue
            code = (b1 << 8) | b2
            if code in EXT_HOLE_CODES:
                continue
            try:
                bytes((b1, b2)).decode("cp932")
            except UnicodeDecodeError:
                continue
            ext.append(code)
    ext.sort()
    return main, ext


def read_gft_header(path: str) -> dict:
    """读取 GFT 头，返回 count/glyph_bytes/width/height 与数据偏移。"""
    with open(path, "rb") as fh:
        head = fh.read(HEADER_SIZE)
    if len(head) < HEADER_SIZE:
        raise ValueError(f"GFT 头不足 16 字节: {path}")
    magic, count, glyph_bytes, width, height = struct.unpack_from("<5H", head, 0)
    if magic != 0x10:
        raise ValueError(f"非 GFT 文件 (magic={magic:#x}): {path}")
    size = os.path.getsize(path)
    expected = HEADER_SIZE + count * glyph_bytes
    if size != expected:
        raise ValueError(f"GFT 大小不符: {path} size={size} expected={expected}")
    return {
        "count": count,
        "glyph_bytes": glyph_bytes,
        "width": width,
        "height": height,
        "data_offset": HEADER_SIZE,
        "size": size,
    }


def render_glyph(path: str, index: int, width: int = 24, height: int = 24) -> List[str]:
    """把第 index 个字形渲染成字符画（调试用）。"""
    info = read_gft_header(path)
    stride = (width + 7) // 8
    if info["glyph_bytes"] < stride * height:
        raise ValueError("glyph_bytes 与 width/height 不一致")
    with open(path, "rb") as fh:
        fh.seek(info["data_offset"] + index * info["glyph_bytes"])
        data = fh.read(info["glyph_bytes"])
    rows = []
    for y in range(height):
        row = data[y * stride:(y + 1) * stride]
        bits = "".join(f"{b:08b}" for b in row)
        rows.append("".join("██" if c == "1" else "  " for c in bits[:width]))
    return rows


class SlotMap:
    """DC 字库的全部汉字槽位映射。"""

    #: 各字号前缀 -> (ZN1 槽位数, ZN2 槽位数)。由 GFT 头实际读出，这里仅作 sanity check。
    EXPECTED = {"H24": (2965, 3766), "M22": (2965, 3766),
                "M24": (2965, 3766), "N24": (2965, 3766),
                "G32": (2965, 3766)}

    def __init__(self, font_dir: str, prefixes: Iterable[str] = ("H24",)):
        self.font_dir = font_dir
        self.prefixes = tuple(prefixes)
        self.slots: List[Slot] = []                 # 全部槽位，按 code 顺序
        self.code_to_slot: Dict[int, Slot] = {}
        self.char_to_slots: Dict[str, List[Slot]] = {}
        self.books: Dict[str, dict] = {}
        self._build()

    def _build(self) -> None:
        main, ext = enumerate_cp932_kanji_codes()
        sequence = main + ext                       # 6731? 实际 7008，取前 2965+3766
        zn1_codes = sequence[:2965]
        zn2_codes = sequence[2965:2965 + 3766]
        if len(zn2_codes) != 3766:
            raise RuntimeError("CP932 汉字码不足 6731 个，无法建立 GFT 映射")

        for prefix in self.prefixes:
            for book_suffix, codes in (("ZN1", zn1_codes), ("ZN2", zn2_codes)):
                book = prefix + book_suffix
                path = os.path.join(self.font_dir, book + ".GFT")
                info = read_gft_header(path)
                self.books[book] = info
                exp = self.EXPECTED.get(prefix)
                if exp and (book_suffix == "ZN1" and info["count"] != exp[0] or
                            book_suffix == "ZN2" and info["count"] != exp[1]):
                    raise RuntimeError(
                        f"{book} count={info['count']} 与预期 {exp} 不符")
                for idx, code in enumerate(codes):
                    try:
                        ch = bytes((code >> 8, code & 0xFF)).decode(
                            "shift_jis" if code < 0xE000 else "cp932")
                    except UnicodeDecodeError:
                        # 0xEEED/0xEEEE：字库占位但 cp932 无对应字符
                        ch = "\ufffd"
                    slot = Slot(code=code, book=book, index=idx, char=ch)
                    self.slots.append(slot)
                    # 同一字号内码唯一；跨字号共享同一 code，只登记一次映射
                    if code not in self.code_to_slot:
                        self.code_to_slot[code] = slot
                    if prefix == self.prefixes[0] and ch != "\ufffd":
                        self.char_to_slots.setdefault(ch, []).append(slot)

        self.slots.sort(key=lambda s: s.code)

    # ------------------------------------------------------------------
    def char_to_slot(self, ch: str) -> Optional[Slot]:
        """查找字符在 DC 字库中的槽位（多码时取第一个）。"""
        slots = self.char_to_slots.get(ch)
        return slots[0] if slots else None

    def slot_to_char(self, code: int) -> Optional[str]:
        slot = self.code_to_slot.get(code)
        return slot.char if slot else None

    def encode_char(self, ch: str) -> Optional[int]:
        """字符 -> GFT 槽位码；不在日文字库返回 None。"""
        slot = self.char_to_slot(ch)
        return slot.code if slot else None

    @property
    def codes(self) -> Set[int]:
        return set(self.code_to_slot)

    @property
    def chars(self) -> Set[str]:
        return set(self.char_to_slots)

    def summary(self) -> str:
        lines = [f"SlotMap prefixes={self.prefixes}",
                 f"  槽位码总数 (去重): {len(self.code_to_slot)}",
                 f"  不同字符数      : {len(self.char_to_slots)}"]
        for book, info in sorted(self.books.items()):
            lines.append(f"  {book:10} count={info['count']:<5} "
                         f"glyph_bytes={info['glyph_bytes']:<4} "
                         f"{info['width']}x{info['height']}")
        return "\n".join(lines)


class XpFontMap:
    """XP 繁中版 K*CHIN.GFT 字形源映射。

    实证：K0CHIN 有 13094 个 24×24 1bit 字形，glyph 0/1/2 = 一/乙/丁。
    索引 = 该字符 Big5 码在所有 Big5 汉字（从 0xA440 起，按字节序、跳过
    无效码位）中的密集序号。已渲染验证：夢=3396、學=4157、妳=828、
    爸=1006、說=3651、您=2086、嗎=2930、她=359，字形与字符一致。
    """

    def __init__(self, gft_path: str):
        self.path = gft_path
        self.info = read_gft_header(gft_path)
        with open(gft_path, "rb") as fh:
            self.data = fh.read()
        self.chars: List[str] = []
        self.code_to_index: Dict[bytes, int] = {}
        self.char_to_index: Dict[str, int] = {}
        # 字形索引实证（2026-11-30）：含 0xFE 尾字节时 glyph 833 = 妳、1012 = 爸、
        # 3417 = 夢、glyph 0-5 = 一乙丁七乃九，全部吻合。旧版排除 0xFE 的结论
        # 系实证方法有误（渲染对比时把「妳」看成了「你」），已纠正。
        for b1 in range(0xA4, 0xFA):
            for b2 in range(0x40, 0xFF):
                if b2 == 0x7F:
                    continue
                code = bytes((b1, b2))
                try:
                    ch = code.decode("big5")
                except UnicodeDecodeError:
                    continue
                if not _is_kanji(ch):
                    continue
                idx = len(self.chars)
                self.chars.append(ch)
                self.code_to_index[code] = idx
                self.char_to_index.setdefault(ch, idx)
        # 标准 Big5 汉字数略少于字体收字数（XP 字体另含 HKSCS/扩展字符），
        # 只要密集序号落在字体范围内即可；实测常用字索引全部正确。
        if len(self.chars) > self.info["count"]:
            raise RuntimeError(
                f"{gft_path}: Big5 汉字数 {len(self.chars)} > GFT count "
                f"{self.info['count']}")

    def glyph_index(self, ch: str) -> Optional[int]:
        return self.char_to_index.get(ch)

    def glyph(self, ch: str) -> Optional[bytes]:
        idx = self.glyph_index(ch)
        if idx is None or idx >= self.info["count"]:
            return None
        size = self.info["glyph_bytes"]
        off = self.info["data_offset"] + idx * size
        return self.data[off:off + size]

    def render(self, ch: str) -> List[str]:
        idx = self.glyph_index(ch)
        if idx is None:
            return []
        g = self.glyph(ch)
        width, height = self.info["width"] * 8, self.info["height"]
        stride = (width + 7) // 8
        rows = []
        for y in range(height):
            row = g[y * stride:(y + 1) * stride]
            bits = "".join(f"{b:08b}" for b in row)
            rows.append("".join("██" if c == "1" else "  "
                                for c in bits[:width]))
        return rows


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="检查 DC GFT 槽位映射")
    ap.add_argument("font_dir", nargs="?",
                    default="reference/dc-game-extracted/FONT")
    ap.add_argument("--char", action="append", default=[],
                    help="查询字符对应槽位，可重复")
    ap.add_argument("--code", action="append", default=[],
                    help="查询槽位码对应字符，如 8157")
    ap.add_argument("--xp-gft", default=None,
                    help="同时检查 XP K0CHIN.GFT 字形源")
    args = ap.parse_args()
    sm = SlotMap(args.font_dir)
    print(sm.summary())
    for ch in args.char:
        s = sm.char_to_slot(ch)
        print(f"  {ch!r} -> {s}")
    for h in args.code:
        code = int(h, 16)
        print(f"  0x{code:04x} -> {sm.slot_to_char(code)!r}")
    if args.xp_gft:
        xp = XpFontMap(args.xp_gft)
        print(f"\nXP 字形源: {xp.path} count={xp.info['count']}")
        for ch in args.char:
            print(f"  {ch!r} -> glyph index {xp.glyph_index(ch)}")
