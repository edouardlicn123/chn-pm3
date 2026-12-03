#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EVX 文本回填：把 DB 里的繁/简译文重编码为 SJIS 并重建 EVX0。

结构实证（2026-12-01，见 docs/text-backfill.md）：
  * EVX0 解压后 = 头部 16 字节 + 扁平 NUL 分隔段表（字符串与二进制记录混排）；
  * 头 +4 u32 = 解压长度 - 8；头 +8 u32 = 0x100000 + 字节码区某个入口偏移；
  * 全部 44 个文件中，可译单元均在 +8 锚点之前；字节码内无数据指针
    （DC/XP 双版本对照证明 0x0c 记录与文本长度无关）；
  * 因此变长替换后只需重算 f4 = len-8，并把 f8 锚点平移 delta。

编码映射（tools/gft_slots.py + docs/font-coverage.md 实证）：
  * 汉字 keep/borrow → slot_allocation.csv 的 SJIS 码（ZN1/ZN2）；
  * JIS 记号/假名（lead 0x81-0x84）→ ZNN，槽位 = (区-1)*94 + (列-1)，
    8 区截断到 32 列；NEC 记号（lead 0x87, 0x8740-0x879C）→ ZNG；
  * ASCII 与控制字节（\x1b、\n 等）原样单字节保留。

用法::

  python3 tools/patch_evx_text.py --version hant   # 繁体
  python3 tools/patch_evx_text.py --version hans   # 简体
  python3 tools/patch_evx_text.py --version hant --only 2EVENT --dry-run
"""

from __future__ import annotations

import argparse
import csv
import sqlite3
import struct
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gft_slots import _is_kanji, SlotMap  # noqa: E402
from pack_dc_evx import pack_evx  # noqa: E402

BINS = Path("reference/dc-text")
OUT_EVX = Path("patches/EVX")
ALLOC = Path("data/text/slot_allocation.csv")


# ---------------------------------------------------------------------------
# SJIS 编码
# ---------------------------------------------------------------------------

def _charset_for_allocation(alloc_path: Path) -> Optional[set]:
    """分配表若登记在 pm3.toml 的某分盘下，返回该盘冻结字符集（门禁用）。"""
    try:
        from charset_lib import load_manifest
        from config import load_config
        cfg = load_config()
        target = Path(alloc_path).resolve()
        for code in cfg.languages:
            lang = cfg.lang(code)
            if cfg.path(lang.allocation).resolve() != target:
                continue
            manifest = cfg.path(lang.charset)
            if manifest.exists():
                return set(load_manifest(manifest))
    except Exception:
        pass
    return None


def code_to_znn_index(code: int) -> Optional[int]:
    """lead 0x81-0x84（JIS 1-8 区）→ ZNN 槽位，非法返回 None。"""
    b1, b2 = code >> 8, code & 0xFF
    if not (0x81 <= b1 <= 0x84):
        return None
    rp = b1 - 0x81
    if b2 < 0x9F:
        r = rp * 2 + 1
        c = b2 - 0x3F if b2 < 0x7F else b2 - 0x3E
    else:
        r = rp * 2 + 2
        c = b2 - 0x9E
    if r > 8 or (r == 8 and c > 32):
        return None
    return (r - 1) * 94 + (c - 1)


def code_to_zng_index(code: int) -> Optional[int]:
    """NEC 记号区 0x8740-0x879C → ZNG 槽位。"""
    b1, b2 = code >> 8, code & 0xFF
    if b1 != 0x87 or not (0x8740 <= code <= 0x879C):
        return None
    return sum(1 for b in range(0x40, b2) if b != 0x7F)


class SjisEncoder:
    """译文 Unicode → DC 引擎 SJIS 字节。"""

    def __init__(self, alloc_path: Path, font_dir: Path,
                 charset: Optional[set] = None):
        self.alloc: Dict[str, int] = {}
        with open(alloc_path, encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                self.alloc[row["char"]] = int(row["sjis_code"], 16)
        # 字形非空缓存（全角空格为合法空白）
        self._nonblank: Dict[Tuple[str, int], bool] = {}
        self.font_dir = font_dir
        self.unk: Dict[str, int] = {}
        self._native_map: Optional[SlotMap] = None   # 惰性构建：仅 alloc 缺字回退时用
        # 冻结集门禁（devdocs/007 Step 6）：分配表属某分盘时自动加载其 manifest
        self.charset: Optional[set] = charset
        if self.charset is None:
            self.charset = _charset_for_allocation(alloc_path)

    def _native_kanji_code(self, ch: str) -> Optional[int]:
        """汉字不在借字表时，回退到 cp932 原生码（若字库有非空字形）。

        背景（2026-12-02）：「攻/防/禦/頁/錄」等日文 JIS 汉字在游戏原版
        H24ZN1 字库里本就有字形，无需借字。旧编码器只查 alloc 表，查不到
        就填 0x8181 占位符 → 显示为「記＝日期」这类缺字乱码。这里回退到
        原生 cp932 码并用 SlotMap 校验字形非空，避免误用空白槽。
        返回原生码 int，或 None（不可回退，仍按缺字处理）。
        """
        try:
            b = ch.encode("cp932")
        except UnicodeEncodeError:
            return None
        code = b[0] << 8 | b[1]
        if self._native_map is None:
            self._native_map = SlotMap(str(self.font_dir))
        slot = self._native_map.code_to_slot.get(code)
        if slot is None:
            return None
        # 复用现有字形缓存机制，key 用 (book, index)
        if self._glyph_blank(slot.book.replace("H24", ""), slot.index):
            return None
        return code

    def _glyph_blank(self, book: str, index: int) -> bool:
        key = (book, index)
        if key not in self._nonblank:
            path = self.font_dir / f"H24{book}.GFT"
            with open(path, "rb") as fh:
                fh.seek(16 + index * 72)
                data = fh.read(72)
            self._nonblank[key] = not any(data)
        return self._nonblank[key]

    def encode_char(self, ch: str) -> bytes:
        o = ord(ch)
        if o < 0x20 or o == 0x7F:
            return bytes((o,))          # 控制字节（\x1b 等）由引擎解析
        if o < 0x7F:
            return bytes((o,))          # ASCII
        if self.charset is not None and _is_kanji(ch) and ch not in self.charset:
            raise ValueError(f"{ch!r} 不在冻结字符集")
        if _is_kanji(ch):
            code = self.alloc.get(ch)
            if code is None:
                # 借字表未收录：先回退 cp932 原生码（字库已有字形则直接用）
                native = self._native_kanji_code(ch)
                if native is not None:
                    return bytes((native >> 8, native & 0xFF))
                self.unk[ch] = self.unk.get(ch, 0) + 1
                return b"\x81\x81"      # 占位，最后统一报错
            return bytes((code >> 8, code & 0xFF))
        b = ch.encode("cp932")
        code = b[0] << 8 | b[1]
        zn = code_to_znn_index(code)
        if zn is not None:
            if ch != "\u3000" and self._glyph_blank("ZNN", zn):
                raise ValueError(f"{ch!r} ({code:#06x}) ZNN[{zn}] 为空字形")
            return b
        zg = code_to_zng_index(code)
        if zg is not None:
            if self._glyph_blank("ZNG", zg):
                raise ValueError(f"{ch!r} ({code:#06x}) ZNG[{zg}] 为空字形")
            return b
        raise ValueError(f"{ch!r} ({code:#06x}) 不在任何字库分册")

    def encode(self, text: str) -> bytes:
        return b"".join(self.encode_char(c) for c in text)


# ---------------------------------------------------------------------------
# EVX0 重建
# ---------------------------------------------------------------------------

def split_segments(raw: bytes) -> List[Tuple[int, bytes]]:
    out = []
    off = 0
    for seg in raw.split(b"\x00"):
        out.append((off, seg))
        off += len(seg) + 1
    return out


def patch_file(name: str, enc: SjisEncoder, con: sqlite3.Connection,
               zh_col: str, out_dir: Path, dry_run: bool) -> dict:
    rel = f"EVX/{name}.EVX"
    raw = (BINS / f"{name}.EVX.bin").read_bytes()
    if raw[:4] != b"EVX0":
        raise SystemExit(f"{name}: 非 EVX0")
    f4, f8 = struct.unpack_from("<II", raw, 4)
    f8off = f8 - 0x100000
    assert f4 == len(raw) - 8, f"{name}: f4 与长度不符"
    assert raw[12:16] == b"\x00" * 4, f"{name}: 头部 12-16 非零"

    HEADER = 16
    payload = raw[HEADER:]

    rows = con.execute(
        "SELECT u.seq, u.byte_offset, u.raw_hex, u.has_cjk, t.status, "
        f"u.{zh_col} FROM units u "
        "JOIN files f ON f.file_id=u.file_id "
        "JOIN sources s ON s.source_id=f.source_id "
        "JOIN dc_translation t ON t.unit_id=u.unit_id "
        "WHERE s.code='dc' AND f.rel_path=? ORDER BY u.seq", (rel,)).fetchall()

    # 载荷分段；DB 的 byte_offset 含 16 字节头
    segs = split_segments(payload)
    off_to_seg = {off: i for i, (off, _) in enumerate(segs)}
    delta = 0            # f8 锚点之前的总长度变化
    n_replaced = 0
    problems: List[str] = []

    new_segs: Dict[int, bytes] = {}
    for seq, boff, raw_hex, has_cjk, status, zh in rows:
        if boff < HEADER:
            # 导出器把 EVX0 头部 16 字节误收的垃圾单元，zh 恒为空，跳过
            if status == "matched" and zh:
                problems.append(f"seq{seq}: 头部区域出现待译单元，异常")
            continue
        si = off_to_seg.get(boff - HEADER)
        if si is None:
            problems.append(f"seq{seq}: byte_offset {boff} 不在段表")
            continue
        seg = segs[si][1]
        if seg.hex() != raw_hex:
            problems.append(f"seq{seq}: 段内容与 raw_hex 不符")
            continue
        if status == "matched" and zh:
            if boff >= f8off:
                problems.append(f"seq{seq}: 替换段在 f8 锚点之后，拒绝")
                continue
            try:
                new = enc.encode(zh)
            except ValueError as exc:
                problems.append(f"seq{seq}: 编码失败 {exc}")
                continue
            new_segs[si] = new
            delta += len(new) - len(seg)
            n_replaced += 1

    if problems:
        return {"name": name, "ok": False, "problems": problems}

    # 重建载荷（\x00 连接与 split 精确互逆，包括末段是否为空）
    out = bytearray()
    for i, (off, seg) in enumerate(segs):
        if i:
            out += b"\x00"
        out += new_segs.get(i, seg)
    new_payload = bytes(out)

    # 头部重算：f4 = 总长-8；f8 锚点内容未变，平移 delta 并用内容指纹验证
    anchor = payload[f8off - HEADER:f8off - HEADER + 32]
    expect = f8off + delta
    if new_payload[expect - HEADER:expect - HEADER + 32] != anchor:
        problems.append(f"f8 锚点平移验证失败 (expect {expect})")
        return {"name": name, "ok": False, "problems": problems}

    new_raw = (b"EVX0"
               + struct.pack("<I", len(new_payload) + HEADER - 8)
               + struct.pack("<I", 0x100000 + expect)
               + b"\x00" * 4
               + new_payload)

    # 回读验证（对载荷分段）：段数不变，未替换段逐字节一致
    new_segs2 = split_segments(new_payload)
    if len(new_segs2) != len(segs):
        problems.append(f"重建后段数变化 {len(segs)} -> {len(new_segs2)}")
    for i, (off, seg) in enumerate(segs):
        if i in new_segs:
            continue
        if new_segs2[i][1] != seg:
            problems.append(f"段{i} 意外变化")
    # 解码验证：替换段能解回译文
    for si, zh in ((off_to_seg[boff - HEADER], zh)
                   for seq, boff, raw_hex, has_cjk, status, zh in rows
                   if status == "matched" and zh
                   and boff - HEADER in off_to_seg):
        back = decode_sjis(new_segs2[si][1], enc)
        if back != zh:
            problems.append(f"段{si}: 解码回读不一致")

    if problems:
        return {"name": name, "ok": False, "problems": problems}

    # 压缩写出
    orig = Path(f"reference/dc-game-extracted/EVX/{name}.EVX")
    orig_size = orig.stat().st_size if orig.exists() else -1
    comp_size = None
    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        blob = pack_evx(orig.read_bytes(), new_raw)
        (out_dir / f"{name}.EVX").write_bytes(blob)
        comp_size = (out_dir / f"{name}.EVX").stat().st_size
    return {"name": name, "ok": True, "replaced": n_replaced,
            "raw_old": len(raw), "raw_new": len(new_raw), "delta": delta,
            "orig_evx": orig_size, "comp_evx": comp_size}


def decode_sjis(seg: bytes, enc: SjisEncoder) -> str:
    """用分配表+cp932 把 SJIS 段解回 Unicode（用于回读校验）。"""
    rev_alloc = {v: k for k, v in enc.alloc.items()}
    out = []
    i = 0
    while i < len(seg):
        b = seg[i]
        if b < 0x20 or b == 0x7F or b < 0x7F:
            if b < 0x80:
                out.append(chr(b))
                i += 1
                continue
        if i + 1 >= len(seg):
            out.append(chr(b))
            break
        code = b << 8 | seg[i + 1]
        if code in rev_alloc:
            out.append(rev_alloc[code])
            i += 2
            continue
        try:
            out.append(bytes(seg[i:i + 2]).decode("cp932"))
        except UnicodeDecodeError:
            out.append(f"\ufffd{code:04x}")
        i += 2
    return "".join(out)


def main() -> None:
    global BINS, ALLOC, OUT_EVX
    ap = argparse.ArgumentParser(description="EVX 译文回填 + 重压缩")
    ap.add_argument("--version", choices=("hant", "hans"), required=True)
    ap.add_argument("--db", default="data/text/pm_text.sqlite3")
    ap.add_argument("--bins", default=str(BINS))
    ap.add_argument("--allocation", default=str(ALLOC))
    ap.add_argument("--font-dir", default="reference/dc-game-extracted/FONT")
    ap.add_argument("--out-dir", default=str(OUT_EVX))
    ap.add_argument("--only", default="", help="只处理这些文件（逗号分隔，不含扩展名）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    BINS = Path(args.bins)

    zh_col = "zh_hant" if args.version == "hant" else "zh_hans"
    enc = SjisEncoder(Path(args.allocation), Path(args.font_dir))
    con = sqlite3.connect(args.db)

    names = sorted(p.name.replace(".EVX.bin", "")
                   for p in BINS.glob("*.EVX.bin"))
    if args.only:
        keep = set(args.only.split(","))
        names = [n for n in names if n in keep]

    results = []
    for name in names:
        r = patch_file(name, enc, con, zh_col, Path(args.out_dir), args.dry_run)
        results.append(r)

    # 汇总
    print(f"\n=== 回填结果 ({zh_col}, {'dry-run' if args.dry_run else '写盘'}) ===")
    ok = [r for r in results if r["ok"]]
    fail = [r for r in results if not r["ok"]]
    for r in ok:
        comp = f" comp={r['comp_evx']}" if r["comp_evx"] else ""
        fit = ""
        if r["comp_evx"] is not None and r["orig_evx"] > 0:
            fit = "  FIT" if r["comp_evx"] <= r["orig_evx"] else "  OVERFLOW!"
        print(f"  {r['name']:<12} 替换{r['replaced']:>4} 段  "
              f"raw {r['raw_old']}->{r['raw_new']} ({r['delta']:+d}){comp}{fit}")
    for r in fail:
        print(f"  {r['name']:<12} FAIL")
        for p in r["problems"][:10]:
            print(f"      [!] {p}")
    if enc.unk:
        print(f"\n[!] 未分配槽位的汉字: {len(enc.unk)} 种 "
              f"{dict(list(enc.unk.items())[:20])}")
    total_comp = sum(r["comp_evx"] for r in ok if r["comp_evx"] is not None)
    total_orig = sum(r["orig_evx"] for r in ok if r["orig_evx"] > 0)
    if not args.dry_run and total_orig:
        print(f"\n压缩总量: {total_orig} -> {total_comp} "
              f"({'全部 FIT' if total_comp <= total_orig else '有 OVERFLOW'})")
    con.close()
    sys.exit(1 if fail or enc.unk else 0)


if __name__ == "__main__":
    main()
