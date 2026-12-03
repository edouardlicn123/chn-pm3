#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""槽位/字形/文本码位一致性审计（devdocs/009 §9.5 事故后的常驻门禁）。

覆盖与「GFT 槽位映射错位」同类的问题面：
  1. 10 册 GFT（5 字号 × ZN1/ZN2）头 count 与文件长度自洽；
  2. 分配表每行：码在 cp932 序列中、book 与 glyph_index 与序列一致、
     不占 0xEEED/0xEEEE 空位、不落 0xEF00+（字库无单元）；
  3. 补丁字库：每个分配槽在 5 个字号下都非空（否则该字号下显示空白）；
  4. 三个 24px 分册（H24/M24/N24）同一槽字形逐字节一致；
  5. 原始字库的 H24 空白集是其余字号的超集 —— 这是编码器只查 H24
     空字形仍然安全的前提，若原盘变化该不变量会失败；
  6. 已应用文本（EVX 匹配单元、TALK、隐藏区 applied、UI/EXE 标签）
     的编码结果全部落在“有单元且有字形”的码位上。

用法::

    python3 tools/audit/font_slot_audit.py            # 默认 active_lang
    python3 tools/audit/font_slot_audit.py --lang zht

失败时退出码非 0，并打印计数与样例。
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from charset_lib import load_manifest  # noqa: E402
from config import load_config  # noqa: E402
from gft_slots import (EXT_HOLE_CODES, SlotMap,  # noqa: E402
                       enumerate_cp932_kanji_codes, read_gft_header, _is_kanji)
from patch_evx_text import SjisEncoder, code_to_znn_index, code_to_zng_index  # noqa: E402

PREFIXES = ("G32", "H24", "M22", "M24", "N24")
SUFFIX_COUNT = {"ZN1": 2965, "ZN2": 3766, "ZNN": 690, "ZNG": 92, "HAN": 273}
TALK_XP = {"_TALK0.EVX", "_TALK1.EVX", "_TALK2.EVX", "_NAMEIN.EVX"}


class Audit:
    def __init__(self) -> None:
        self.fail: List[str] = []
        self.warn: List[str] = []
        self.stats: Dict[str, int] = Counter()

    def check(self, ok: bool, msg: str) -> None:
        if not ok:
            self.fail.append(msg)

    def info(self, key: str, n: int = 1) -> None:
        self.stats[key] += n


def blank_set(path: Path, header: Optional[dict] = None) -> Set[int]:
    data = path.read_bytes()
    h = header or read_gft_header(str(path))
    gb, off = h["glyph_bytes"], h["data_offset"]
    return {i for i in range(h["count"])
            if not any(data[off + i * gb:off + (i + 1) * gb])}


def cell(data: bytes, header: dict, index: int) -> bytes:
    off = header["data_offset"] + index * header["glyph_bytes"]
    return data[off:off + header["glyph_bytes"]]


def load_alloc(path: Path) -> List[dict]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def audit_books(a: Audit, ref: Path, pat: Path) -> Dict[Tuple[str, str], dict]:
    """头信息/自洽性 + 补丁尺寸。返回补丁册的 header。

    ZNN/ZNG/HAN 不重制，补丁目录允许缺册（视为沿用参考册）。
    """
    headers: Dict[Tuple[str, str], dict] = {}
    for p in PREFIXES:
        for s, n in SUFFIX_COUNT.items():
            fr = ref / f"{p}{s}.GFT"
            fp = pat / f"{p}{s}.GFT"
            if not fr.exists():
                a.fail.append(f"缺参考字库 {fr}")
                continue
            hr = read_gft_header(str(fr))
            a.check(hr["count"] == n, f"{p}{s} 参考 count={hr['count']} != {n}")
            if not fp.exists():
                if s in ("ZN1", "ZN2"):
                    a.fail.append(f"缺补丁字库 {fp}")
                else:
                    a.info(f"books.reuse-{s}")
                headers[(p, s)] = hr
                continue
            hp = read_gft_header(str(fp))
            a.check(hp["count"] == n, f"{p}{s} 补丁 count={hp['count']} != {n}")
            a.check(hr["glyph_bytes"] == hp["glyph_bytes"],
                    f"{p}{s} glyph_bytes 不一致")
            a.check(fr.stat().st_size == fp.stat().st_size,
                    f"{p}{s} 补丁与参考大小不同")
            headers[(p, s)] = hp
            a.info(f"books.{s}")
    return headers


def audit_blank_dominance(a: Audit, ref: Path) -> None:
    """H24 空白 ⊇ 其余字号：编码器只查 H24 空字形的前提。"""
    for s in SUFFIX_COUNT:
        base = blank_set(ref / f"H24{s}.GFT")
        for p in PREFIXES:
            if p == "H24":
                continue
            other = blank_set(ref / f"{p}{s}.GFT")
            extra = other - base
            a.check(not extra,
                    f"原始 {p}{s} 存在 H24 之外的空字形 {len(extra)} 个 "
                    f"(H24 空校验不再安全): {sorted(extra)[:8]}")
        a.info(f"ref-blanks.{s}", len(base))


def audit_alloc(a: Audit, rows: List[dict], frozen: Set[str],
                sequence: List[int]) -> Dict[int, dict]:
    idx = {c: i for i, c in enumerate(sequence)}
    by_char: Dict[str, int] = {}
    by_code: Dict[int, str] = {}
    for r in rows:
        ch, code = r["char"], int(r["sjis_code"], 16)
        gi, book = int(r["glyph_index"]), r["book"]
        if ch in by_char:
            a.fail.append(f"字符 {ch!r} 重复分配")
        by_char[ch] = code
        if code in by_code:
            a.fail.append(f"码 {code:04x} 重复分配")
        by_code[code] = ch
        if code in EXT_HOLE_CODES:
            a.fail.append(f"{ch} 落在字库空位 {code:04x}")
        i = idx.get(code)
        if i is None:
            a.fail.append(f"{ch} 码 {code:04x} 不在 cp932 汉字序列")
            continue
        expect_book = "ZN1" if i < 2965 else "ZN2"
        expect_idx = i if i < 2965 else i - 2965
        a.check(book[-3:] == expect_book,
                f"{ch} book={book} 应为 {expect_book}")
        a.check(gi == expect_idx,
                f"{ch} glyph_index={gi} 应为 {expect_idx} ({code:04x})")
        if r["kind"] == "borrow":
            a.check(r["original_char"] not in frozen,
                    f"借位 {code:04x} 原字 {r['original_char']!r} 在冻结集")
            a.check(book[-3:] in ("ZN1", "ZN2"), f"{ch} 借位非 ZN 册 {book}")
        a.info(f"alloc.{r['kind']}")
    missing = frozen - set(by_char)
    a.check(not missing, f"冻结集未分配 {len(missing)}: {''.join(sorted(missing)[:16])}")
    a.info("alloc.frozen", len(frozen))
    return {int(r["sjis_code"], 16): r for r in rows}


def audit_patched_cells(a: Audit, rows: List[dict], ref: Path, pat: Path,
                        headers: Dict[Tuple[str, str], dict],
                        used: Set[str]) -> None:
    data = {k: (pat / f"{k[0]}{k[1]}.GFT").read_bytes()
            if (pat / f"{k[0]}{k[1]}.GFT").exists()
            else (ref / f"{k[0]}{k[1]}.GFT").read_bytes()
            for k in headers}
    refdata = {k: (ref / f"{k[0]}{k[1]}.GFT").read_bytes() for k in headers}
    for r in rows:
        suffix = r["book"][-3:]
        gi = int(r["glyph_index"])
        for p in PREFIXES:
            h = headers.get((p, suffix))
            if h is None:
                continue
            if not any(cell(data[(p, suffix)], h, gi)):
                if r["char"] in used:
                    a.fail.append(f"{r['char']} 槽 {p}{suffix}#{gi} "
                                  f"空白字形（文本在用）")
                else:
                    a.warn.append(f"{r['char']} 槽 {p}{suffix}#{gi} 空白字形"
                                  f"（无显示文本引用，源于源文本噪声）")
        a.info("patched.cells")
    # 24px 三册一致性：仅对「合成字形」要求相同；保留原版日文字形的
    # items 各字号本来就不同（H24/M24/N24 是三套独立原版字形）。
    for r in rows:
        suffix, gi = r["book"][-3:], int(r["glyph_index"])
        gs = {p: cell(data[(p, suffix)], headers[(p, suffix)], gi)
              for p in ("H24", "M24", "N24")}
        rs = {p: cell(refdata[(p, suffix)], headers[(p, suffix)], gi)
              for p in ("H24", "M24", "N24")}
        same_ref = [gs[p] == rs[p] for p in gs]
        if all(same_ref):
            a.info("patched.preserved")
            continue
        if any(same_ref):
            a.fail.append(f"{r['char']} 仅部分字号重写 ({suffix}#{gi})")
            continue
        if len(set(gs.values())) != 1:
            a.fail.append(f"{r['char']} 24px 三册字形不一致 ({suffix}#{gi})")
        a.info("patched.eq24")


class TextChecker:
    def __init__(self, a: Audit, enc: SjisEncoder, sm: SlotMap,
                 alloc_codes: Set[int]) -> None:
        self.a, self.enc, self.sm = a, enc, sm
        self.alloc_codes = alloc_codes
        self.chars: Set[str] = set()

    def feed(self, text: str, src: str) -> None:
        for ch in text or "":
            o = ord(ch)
            if o < 0x20 or o == 0x7F or o < 0x80:
                continue
            if _is_kanji(ch):
                code = self.enc.alloc.get(ch)
                slot = self.sm.code_to_slot.get(code) if code else None
                if code is None or slot is None or code not in self.alloc_codes:
                    self.a.fail.append(f"{src}: 汉字 {ch!r} 无分配/无单元")
                    continue
                self.chars.add(ch)
                self.a.info("text.kanji")
                continue
            try:
                b = ch.encode("cp932")
            except UnicodeEncodeError:
                self.a.fail.append(f"{src}: {ch!r} (U+{o:04X}) cp932 不可编码")
                continue
            if len(b) == 1:
                self.a.fail.append(
                    f"{src}: 单字节半角 {ch!r} (0x{o:04x}) 引擎映射未验证")
                continue
            code = b[0] << 8 | b[1]
            if code_to_znn_index(code) is None and code_to_zng_index(code) is None:
                self.a.fail.append(f"{src}: 记号 {ch!r} ({code:04x}) 无分册")
                continue
            self.a.info("text.symbol")


def audit_texts(a: Audit, cfg, lang, enc: SjisEncoder, sm: SlotMap,
                alloc_codes: Set[int]) -> Set[str]:
    from patch_hidden_fill import (CHAR_OVERRIDES, PUNCT, ZH_OVERRIDES)
    from patch_hidden_talk import CHAR_NORM

    con = sqlite3.connect(cfg.path(cfg.db))
    checker = TextChecker(a, enc, sm, alloc_codes)

    # 1) EVX：dc 源、已匹配、有译文（工具按同一条件替换）
    col = lang.text_column
    for (t,) in con.execute(
            "SELECT u.{c} FROM units u JOIN files f ON f.file_id=u.file_id "
            "JOIN sources s ON s.source_id=f.source_id "
            "JOIN dc_translation d ON d.unit_id=u.unit_id "
            "WHERE s.code='dc' AND d.status='matched' AND u.{c} IS NOT NULL "
            "AND u.{c} != ''".format(c=col)):
        checker.feed(t, "EVX")
    # 2) TALK：pm3xp 源译文（工具只消费 4 个 XP 文件，全量写入）
    for (t,) in con.execute(
            "SELECT u.text FROM units u JOIN files f ON f.file_id=u.file_id "
            "JOIN sources s ON s.source_id=f.source_id "
            "WHERE s.code='pm3xp' AND u.has_cjk=1 "
            "AND f.rel_path IN ('_TALK0.EVX','_TALK1.EVX','_TALK2.EVX',"
            "'_NAMEIN.EVX')"):
        t = "".join(CHAR_NORM.get(c, c) for c in t or "")
        checker.feed(t, "TALK")
    # 3) 隐藏区：已应用（applied=1）的行，按 fill 工具归一化
    for (t,) in con.execute(
            "SELECT zh_hant FROM hidden_seg_map "
            "WHERE applied=1 AND zh_hant IS NOT NULL"):
        for k, v in PUNCT.items():
            t = t.replace(k, v)
        for k, v in CHAR_OVERRIDES.items():
            t = t.replace(k, v)
        checker.feed(t, "hidden")
    # 4) 隐藏区 UI 标签
    ui = cfg.root / "data/text/ui_labels.json"
    if ui.exists():
        for zh in json.loads(ui.read_text(encoding="utf-8")).get("labels", {}).values():
            checker.feed(zh, "ui")
    # 5) EXE 标签
    if lang.labels.exists():
        for zh in json.loads(lang.labels.read_text(encoding="utf-8")).get("labels", {}).values():
            checker.feed(zh, "exe")
    a.info("text.distinct-kanji", len(checker.chars))
    return checker.chars


def main() -> int:
    ap = argparse.ArgumentParser(description="槽位/字形/文本码位一致性审计")
    ap.add_argument("--lang", default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    cfg = load_config()
    lang = cfg.lang(args.lang)
    ref = cfg.path(cfg.font_dir)
    pat = cfg.path(lang.font_patch_dir)
    a = Audit()

    manifest = cfg.path(lang.charset)
    if not manifest.exists():
        print(f"FAIL: 缺字符集 {manifest}")
        return 1
    frozen = set(load_manifest(manifest))
    main_codes, ext_codes = enumerate_cp932_kanji_codes()
    sequence = main_codes + ext_codes

    headers = audit_books(a, ref, pat)
    audit_blank_dominance(a, ref)

    rows = load_alloc(cfg.path(lang.allocation))
    audit_alloc(a, rows, frozen, sequence)

    sm = SlotMap(str(ref))
    enc = SjisEncoder(cfg.path(lang.allocation), ref, charset=frozen)
    used = audit_texts(a, cfg, lang, enc, sm, set(sm.code_to_slot))
    audit_patched_cells(a, rows, ref, pat, headers, used)

    print(f"=== font_slot_audit ({lang.code}) ===")
    for k in sorted(a.stats):
        print(f"  {k:26}: {a.stats[k]}")
    for w in a.warn[:20]:
        print(f"  [WARN] {w}")
    for m in a.fail[:20]:
        print(f"  [FAIL] {m}")
    print(f"  verdict: {'PASS' if not a.fail else 'FAIL'} "
          f"({len(a.fail)} fail)")
    return 0 if not a.fail else 1


if __name__ == "__main__":
    sys.exit(main())
