#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""繁盘全量槽位预分配（devdocs/007 Step 3）。

与旧分配器（按译文反推、只借不迁）不同，本工具面向**冻结字符集**：
  * 原生槽优先：字符在 cp932/GFT 中有原生码 → 固定沿用（每个字只保留一个码）；
  * 借位：无原生码的字符 → 从 donor 槽位分配，原字 ∉ 冻结集；
  * donor 排序：H24 空白槽优先，其次码序（确定性输出）；
  * 断言：一槽一字、一字符一码、donor 原字 ∉ 冻结集。

输出（pm3.toml langs.zht）：
  data/text/alloc_zht.json   分配 + 校验 + 与旧表对比
  data/text/alloc_zht.csv    逐字明细

用法::

  python3 tools/alloc_full.py
  python3 tools/alloc_full.py --lang zhs --dry-run
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from charset_lib import load_manifest  # noqa: E402
from config import load_config  # noqa: E402
from gft_slots import EXT_HOLE_CODES, Slot, SlotMap, _is_kanji  # noqa: E402


@dataclass
class Assignment:
    char: str
    kind: str                 # native / borrow
    code: int
    code_hex: str
    book: str
    index: int
    original_char: str
    glyph_source: str
    frequency: int
    sources: List[str] = field(default_factory=list)


def collect_frequency(db: Path) -> Counter:
    freq: Counter = Counter()
    with sqlite3.connect(db) as con:
        for (text,) in con.execute(
                "SELECT zh_hant FROM units WHERE zh_hant IS NOT NULL"):
            freq.update(c for c in text or "" if _is_kanji(c))
        for (text,) in con.execute(
                "SELECT zh_hant FROM hidden_seg_map WHERE zh_hant IS NOT NULL"):
            freq.update(c for c in text or "" if _is_kanji(c))
    return freq


def _blank(font_dir: Path, slot: Slot) -> bool:
    with open(font_dir / f"{slot.book}.GFT", "rb") as fh:
        fh.seek(16 + slot.index * 72)
        return not any(fh.read(72))


def allocate(frozen: Set[str], sm: SlotMap, freq: Counter,
             font_dir: Path) -> Tuple[List[Assignment], List[str]]:
    issues: List[str] = []
    assignments: List[Assignment] = []

    used_codes: Set[int] = set()
    native_chars: List[str] = []
    borrow_chars: List[str] = []

    for ch in sorted(frozen):
        slots = sm.char_to_slots.get(ch)
        if slots:
            slot = min(slots, key=lambda s: s.code)
            native_chars.append(ch)
            used_codes.add(slot.code)
            assignments.append(Assignment(
                char=ch, kind="native", code=slot.code,
                code_hex=slot.code_hex, book=slot.book, index=slot.index,
                original_char=ch, glyph_source="ttf:tc", frequency=freq[ch]))
        else:
            borrow_chars.append(ch)

    borrow_chars.sort(key=lambda c: (-freq[c], c))

    donors: List[Tuple[int, Slot]] = []
    for code, slot in sm.code_to_slot.items():
        if code in used_codes or code in EXT_HOLE_CODES:
            # 0xEEED/0xEEEE 字库占位但 cp932 无编码，文本永远发不出该码
            continue
        if slot.char in frozen:
            # 同一字符的重复原生码：为保持"donor 原字∉冻结集"的硬断言，不借用
            issues.append(f"skip dup-native donor {slot.code_hex}({slot.char})")
            continue
        donors.append((0 if _blank(font_dir, slot) else 1, slot))
    donors.sort(key=lambda t: (t[0], t[1].code))

    if len(donors) < len(borrow_chars):
        issues.append(f"ERROR donor 不足: 需 {len(borrow_chars)} 仅 {len(donors)}")
    for ch, (_, slot) in zip(borrow_chars, donors):
        assignments.append(Assignment(
            char=ch, kind="borrow", code=slot.code, code_hex=slot.code_hex,
            book=slot.book, index=slot.index, original_char=slot.char,
            glyph_source="ttf:tc", frequency=freq[ch]))

    assignments.sort(key=lambda a: (-a.frequency, a.char))
    return assignments, issues


def validate(assignments: List[Assignment], frozen: Set[str],
             sm: SlotMap) -> List[str]:
    errors: List[str] = []
    by_char: Dict[str, int] = {}
    by_code: Dict[int, str] = {}
    for a in assignments:
        if a.char in by_char:
            errors.append(f"E1 字符 {a.char!r} 重复分配")
        by_char[a.char] = a.code
        if a.code in by_code:
            errors.append(f"E2 槽位 {a.code_hex} 重复分配")
        by_code[a.code] = a.char
        if a.code not in sm.code_to_slot:
            errors.append(f"E6 码 {a.code_hex} 不在字库")
        if a.code in EXT_HOLE_CODES:
            errors.append(f"E7 码 {a.code_hex} 为字库空位，cp932 不可编码")
        if a.kind == "borrow":
            if a.original_char in frozen:
                errors.append(
                    f"E3 donor {a.code_hex} 原字 {a.original_char!r} 在冻结集")
            if not (a.book.endswith("ZN1") or a.book.endswith("ZN2")):
                errors.append(f"E4 非汉字槽 {a.book}")
    missing = frozen - set(by_char)
    if missing:
        errors.append(f"E6 冻结集未分配: {len(missing)} 字 "
                      f"{''.join(sorted(missing)[:20])}")
    return errors


def load_old_allocation(path: Path) -> List[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def compare_old(old: List[dict], assignments: List[Assignment],
                frozen: Set[str]) -> dict:
    old_borrow = [r for r in old if r["kind"] == "borrow"]
    new_bcode = {a.char: a for a in assignments if a.kind == "borrow"}
    new_native = {a.char: a for a in assignments if a.kind == "native"}

    conflict = [r for r in old_borrow if r["original_char"] in frozen]
    retired = [r for r in old_borrow if r["char"] not in frozen]
    became_native = [r for r in old_borrow if r["char"] in new_native]
    moved = [r for r in old_borrow
             if r["char"] in new_bcode
             and new_bcode[r["char"]].code_hex != r["sjis_code"]]
    same = [r for r in old_borrow
            if r["char"] in new_bcode
            and new_bcode[r["char"]].code_hex == r["sjis_code"]]
    return {
        "old_rows": len(old),
        "old_borrow": len(old_borrow),
        "old_slots_with_original_in_charset": len(conflict),
        "conflict_original_chars": sorted({r["original_char"] for r in conflict}),
        "retired_borrow_chars": sorted({r["char"] for r in retired}),
        "retired_count": len(retired),
        "borrow_became_native": len(became_native),
        "borrow_moved_slot": len(moved),
        "borrow_same_slot": len(same),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="冻结字符集全量槽位分配")
    ap.add_argument("--lang", default="zht")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg = load_config()
    lang = cfg.lang(args.lang)
    manifest = cfg.path(lang.charset)
    if not manifest.exists():
        raise SystemExit(f"缺少 manifest: {manifest}（先跑 tools/build_charset.py）")
    frozen = set(load_manifest(manifest))
    sm = SlotMap(str(cfg.path(cfg.font_dir)))
    font_dir = cfg.path(cfg.font_dir)
    freq = collect_frequency(cfg.path(cfg.db))

    assignments, issues = allocate(frozen, sm, freq, font_dir)
    errors = validate(assignments, frozen, sm)

    native = [a for a in assignments if a.kind == "native"]
    borrow = [a for a in assignments if a.kind == "borrow"]
    report = {
        "summary": {
            "charset": len(frozen),
            "native": len(native),
            "borrow": len(borrow),
            "slots_total": len(sm.code_to_slot),
            "free_after": len(sm.code_to_slot) - len(assignments),
            "errors": len(errors),
            "verdict": "PASS" if not errors else "FAIL",
        },
        "resolve": compare_old(
            load_old_allocation(cfg.path("data/text/slot_allocation.csv")),
            assignments, frozen),
        "assignments": [asdict(a) for a in assignments],
        "issues": issues,
        "errors": errors,
    }

    print(f"=== 全量分配 ({lang.code}) ===")
    for k, v in report["summary"].items():
        print(f"  {k:12}: {v}")
    print(f"  冲突借位原字: {report['resolve']['old_slots_with_original_in_charset']}"
          f"  {''.join(report['resolve']['conflict_original_chars'][:20])}")
    print(f"  回收废借字  : {report['resolve']['retired_count']}"
          f"  {''.join(report['resolve']['retired_borrow_chars'][:20])}")
    for msg in issues:
        print(f"  [note] {msg}")
    for err in errors[:20]:
        print(f"  [ERROR] {err}")
    if errors:
        sys.exit(1)
    if args.dry_run:
        return

    out_json = cfg.path(lang.allocation_json)
    out_csv = cfg.path(lang.allocation)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    with open(out_csv, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["char", "kind", "sjis_code", "book", "glyph_index",
                    "original_char", "glyph_source", "frequency"])
        for a in assignments:
            w.writerow([a.char, a.kind, a.code_hex, a.book, a.index,
                        a.original_char, a.glyph_source, a.frequency])
    print(f"\n写出: {out_json}\n      {out_csv}")


if __name__ == "__main__":
    main()
