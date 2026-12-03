#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""字符集门禁（devdocs/007 Step 6）。

校验某个语言盘的冻结字符集与全部产出物是否同代一致，任一越界即退出 1：

  1. manifest 自洽：chars 数量与 counts.total 一致；
  2. 分配表：字 ⊆ 冻结集、SJIS 码不重复、kind 合法；
  3. 译文文本：units / hidden_seg_map 对应语言列、exe 标签、ui 标签、
     词条修复值，全部汉字 ∈ 冻结集；
  4. 字形覆盖：分配表每个字在其 H24 分册（优先 patches/FONT-<lang>，
     否则原版字库）有非空字形。

用法::

  python3 tools/gate_charset.py                 # 按 pm3.toml active_lang
  python3 tools/gate_charset.py --lang zht
  python3 tools/gate_charset.py --lang zht --font-dir patches/FONT-zht
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from pathlib import Path
from typing import Dict, List, Set

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from charset_lib import load_manifest  # noqa: E402
from config import load_config  # noqa: E402
from gft_slots import SlotMap, _is_kanji  # noqa: E402


def iter_texts(db: Path, zh_col: str):
    with sqlite3.connect(db) as con:
        for (text,) in con.execute(
                f"SELECT {zh_col} FROM units WHERE {zh_col} IS NOT NULL"):
            yield "units", text
        for (text,) in con.execute(
                f"SELECT {zh_col} FROM hidden_seg_map "
                f"WHERE {zh_col} IS NOT NULL"):
            yield "hidden", text


def iter_labels(root: Path, labels_path: Path):
    data = json.loads(labels_path.read_text(encoding="utf-8"))
    for value in data.get("labels", {}).values():
        yield labels_path.name, value
    for value in data.get("placeholder_fixes", {}).values():
        yield labels_path.name, value
    ui = root / "data/text/ui_labels.json"
    if ui.exists():
        ud = json.loads(ui.read_text(encoding="utf-8"))
        for value in ud.get("labels", {}).values():
            yield ui.name, value


def glyph_blank(font_dir: Path, book: str, index: int, glyph_bytes: int = 72) -> bool:
    path = font_dir / f"{book}.GFT"
    with open(path, "rb") as fh:
        fh.seek(16 + index * glyph_bytes)
        return not any(fh.read(glyph_bytes))


def glyph_bytes_at(font_dir: Path, book: str, index: int,
                   glyph_bytes: int = 72) -> bytes:
    path = font_dir / f"{book}.GFT"
    with open(path, "rb") as fh:
        fh.seek(16 + index * glyph_bytes)
        return fh.read(glyph_bytes)


def main() -> int:
    ap = argparse.ArgumentParser(description="字符集门禁")
    ap.add_argument("--lang", default=None, help="语言盘（默认 pm3.toml active_lang）")
    ap.add_argument("--db", default=None)
    ap.add_argument("--font-dir", default=None,
                    help="字形来源（默认优先 patches/FONT-<lang>，其次原版字库）")
    args = ap.parse_args()

    cfg = load_config()
    lang = cfg.lang(args.lang) if args.lang else cfg.lang()
    db = Path(args.db) if args.db else cfg.path(cfg.db)
    manifest_path = cfg.path(lang.charset)
    alloc_path = cfg.path(lang.allocation)

    problems: List[str] = []
    if not manifest_path.exists():
        print(f"[FAIL] manifest 缺失: {manifest_path}")
        return 1
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    frozen: Set[str] = set(raw["chars"])
    total = raw.get("counts", {}).get("total", len(frozen))
    if total != len(frozen):
        problems.append(f"manifest counts.total={total} 与 chars={len(frozen)} 不符")

    # 2. 分配表
    seen_code: Dict[int, str] = {}
    alloc_chars: Dict[str, int] = {}
    with open(alloc_path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            ch = row["char"]
            alloc_chars[ch] = int(row["sjis_code"], 16)
            if ch not in frozen:
                problems.append(f"分配表字 {ch!r} 不在冻结集")
            if row["kind"] not in ("native", "borrow"):
                problems.append(f"分配表 {ch!r} kind 非法: {row['kind']}")
            code = int(row["sjis_code"], 16)
            if code in seen_code:
                problems.append(f"SJIS 码 {code:#06x} 重复: {seen_code[code]!r}/{ch!r}")
            seen_code[code] = ch
    missing = frozen - set(alloc_chars)
    if missing:
        problems.append(f"冻结集有 {len(missing)} 字未进分配表: "
                        f"{''.join(sorted(missing))[:40]}")

    # 3. 文本
    bad: Dict[str, Set[str]] = {}
    zh_col = lang.text_column
    for field, text in iter_texts(db, zh_col):
        for ch in text or "":
            if _is_kanji(ch) and ch not in frozen:
                bad.setdefault(ch, set()).add(field)
    labels_path = cfg.path(lang.labels)
    if labels_path.exists():
        for field, text in iter_labels(cfg.root, labels_path):
            for ch in text or "":
                if _is_kanji(ch) and ch not in frozen:
                    bad.setdefault(ch, set()).add(field)
    for ch, fields in sorted(bad.items()):
        problems.append(f"文本字 {ch!r} 越界: {sorted(fields)}")

    # 4. 字形覆盖
    cand = [Path(args.font_dir)] if args.font_dir else []
    cand.append(cfg.path(lang.font_patch_dir))
    cand.append(cfg.path(cfg.font_dir))
    font_dir = next((p for p in cand if p and (p / "H24ZN1.GFT").exists()), None)
    notes: List[str] = []
    if font_dir is None:
        problems.append("找不到可用 H24ZN1.GFT 字库目录")
    else:
        sm = SlotMap(str(cfg.path(cfg.font_dir)))
        ref_dir = cfg.path(cfg.font_dir)
        tofu24 = None
        try:
            from write_gft_glyphs import is_tofu, render_char
            tc = cfg.path(cfg.font_tc)
            if tc.exists() and lang.code == "zht":
                tofu24 = render_char(chr(0xE000), str(tc), 24, 110)
        except Exception:
            pass
        blank, tofu_chars = [], []
        for ch, code in sorted(alloc_chars.items()):
            slot = sm.code_to_slot.get(code)
            if slot is None:
                problems.append(f"{ch!r} 码 {code:#06x} 不在原生槽表")
                continue
            data = glyph_bytes_at(font_dir, slot.book, slot.index)
            if not any(data):
                if not glyph_blank(ref_dir, slot.book, slot.index):
                    blank.append(ch)
                else:
                    notes.append(f"{ch!r}: 原版字形即空（未改动）")
                continue
            if tofu24 is not None and data == tofu24:
                tofu_chars.append(ch)
        if blank:
            problems.append(f"{len(blank)} 字字形为空: {''.join(blank[:40])}")
        if tofu_chars:
            problems.append(
                f"{len(tofu_chars)} 字为字体缺字空框: {''.join(tofu_chars[:40])}")

    print(f"门禁语言   : {lang.code} ({manifest_path.name})")
    print(f"冻结集     : {len(frozen)} 字")
    print(f"分配表     : {len(alloc_chars)} 字 / {len(seen_code)} 码")
    print(f"字形来源   : {font_dir}")
    print(f"文本越界   : {len(bad)} 种")
    print(f"结论       : {'PASS' if not problems else 'FAIL'}（{len(problems)} 条）")
    for p in problems[:40]:
        print(f"  [!] {p}")
    for n in notes[:10]:
        print(f"  [note] {n}")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
