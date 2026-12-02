#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GFT 槽位分配表自动生成与冲突校验。

核心思路（见 docs/font-solutions.md 路径 1）：

  DC 引擎按 Shift-JIS 双字节码直接索引 GFT 字形，没有独立码表。
  因此「显示中文缺字」不需要改引擎或重编码文本——只要：
    1. 同形字：沿用原 SJIS 码位，字形不动；
    2. 缺字：挑一个「译文中不再出现的日文汉字」的 SJIS 码位，
       把该码位对应的 GFT 字形换成缺字的字形（取自 XP K0CHIN），
       译文里这个缺字就写那个 SJIS 码。

  被借用槽位的原字必须保证在最终译文中 0 出现，否则会显示成错字。
  本工具从译文字符集自动生成这张分配表，并做全局冲突校验。

输入译文字符集的方式（任选其一，可叠加）:
  --text FILE        纯文本文件，逐行读取
  --jsonl FILE       JSONL，取每行 "text" 字段
  --db PATH          SQLite，从 units.text 读取（可 --source 限定）
  --chars STRING     直接给出字符串

用法::

  python3 tools/alloc_gft_slots.py \\
      --jsonl data/text/pm3xp_text.jsonl \\
      --out data/text/slot_allocation.json \\
      --csv  data/text/slot_allocation.csv

输出:
  slot_allocation.json  分配表 + 校验报告 + 统计
  slot_allocation.csv   逐字分配明细（可人工复核）

冲突校验项:
  E1 一字多槽       同一字符被分配到两个不同 SJIS 码
  E2 一槽多字       同一 SJIS 码被分配给两个不同字符
  E3 借用槽位未空闲 被借槽位的原字在译文中仍出现
  E4 非汉字槽位     借用了假名/标点/HAN 区槽位（应只借 ZN1/ZN2 汉字槽）
  E5 字形源缺失     缺字在 XP K0CHIN 中找不到字形
  E6 槽位越界       分配的码不在 DC 字库 ZN1/ZN2 范围内
  E7 控制字符       译文含控制符(0x00-0x1f)未单独处理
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
from typing import Dict, Iterable, List, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gft_slots import Slot, SlotMap, XpFontMap, _is_kanji  # noqa: E402


# ---------------------------------------------------------------------------
# 译文字符收集
# ---------------------------------------------------------------------------

def collect_chars(args) -> Tuple[Counter, Dict[str, Set[str]]]:
    """返回 (字符计数, 字符 -> 来源集合)。"""
    counter: Counter = Counter()
    origins: Dict[str, Set[str]] = defaultdict(set)

    def add(text: str, origin: str) -> None:
        for ch in text:
            if _is_kanji(ch):
                counter[ch] += 1
                origins[ch].add(origin)

    for spec in args.text or []:
        path, _, label = spec.partition("=")
        add(Path(path).read_text(encoding="utf-8"), label or path)

    for spec in args.jsonl or []:
        path, _, label = spec.partition("=")
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                obj = json.loads(line)
                add(obj.get("text", ""), label or path)

    if args.db:
        con = sqlite3.connect(args.db)
        try:
            col = args.db_column
            sql = f"SELECT u.{col}, f.rel_path FROM units u " \
                  "JOIN files f ON f.file_id=u.file_id"
            params: List = []
            if args.source:
                sql += " JOIN sources s ON s.source_id=f.source_id " \
                       "WHERE s.code=?"
                params.append(args.source)
            if col != "text":
                sql += " AND " if params else " WHERE "
                sql += f"u.{col} IS NOT NULL AND u.{col} != ''"
            for text, rel in con.execute(sql, params):
                add(text, f"db:{rel}")
        finally:
            con.close()

    if args.chars:
        add(args.chars, "cli")

    return counter, dict(origins)


# ---------------------------------------------------------------------------
# 分配算法
# ---------------------------------------------------------------------------

@dataclass
class Assignment:
    char: str
    code: int
    code_hex: str
    book: str
    index: int
    kind: str                 # keep / borrow
    original_char: str        # 该槽位原本的字
    glyph_source: str         # original / xp:K0CHIN:<idx> / ttf:...
    frequency: int
    origins: List[str] = field(default_factory=list)


@dataclass
class Issue:
    level: str                # ERROR / WARNING
    code: str                 # E1..E7 / W1..
    message: str


def _glyph_blank(font_dir: str, slot: Slot) -> bool:
    """读 H24 分册该槽位字形是否全空白（真空闲槽的判据）。"""
    path = Path(font_dir) / f"{slot.book}.GFT"
    gb = 72
    try:
        with open(path, "rb") as fh:
            fh.seek(16 + slot.index * gb)
            data = fh.read(gb)
    except OSError:
        return False
    return not any(data)


def allocate(counter: Counter, origins: Dict[str, Set[str]],
             sm: SlotMap, xp: Optional[XpFontMap],
             reserve: Set[str], strategy: str = "rare-first",
             font_dir: str = "reference/dc-game-extracted/FONT"
             ) -> Tuple[List[Assignment], List[Issue]]:
    """生成分配表。reserve = 即使译文中不出现也必须保留原字形的字符集合。

    重要：reserve 必须包含游戏主程序硬编码文本用字（EXE 字符串不走 EVX，
    但同样经字库渲染），否则借用槽会覆盖这些字形导致画面乱码。
    候选槽优先选 H24 字形全空白的真空闲槽，其次按码序。
    """
    issues: List[Issue] = []
    assignments: List[Assignment] = []

    keep_chars: Set[str] = set()
    need_slots: List[str] = []

    for ch, freq in counter.most_common():
        slot = sm.char_to_slot(ch)
        if slot and slot.code not in reserve:
            keep_chars.add(ch)
            assignments.append(Assignment(
                char=ch, code=slot.code, code_hex=slot.code_hex,
                book=slot.book, index=slot.index, kind="keep",
                original_char=ch, glyph_source="original",
                frequency=freq, origins=sorted(origins.get(ch, ()))))
        else:
            need_slots.append(ch)

    # 空闲槽：原字不在译文、不在 reserve、且未被 keep 使用
    keep_codes = {a.code for a in assignments}
    reserved_codes = {sm.char_to_slot(ch).code for ch in reserve
                      if sm.char_to_slot(ch)} if sm else set()

    candidates: List[Tuple[int, Slot]] = []
    for code, slot in sm.code_to_slot.items():
        if code in keep_codes or code in reserved_codes:
            continue
        if slot.char in counter or slot.char in reserve:
            continue
        if not (slot.book.endswith("ZN1") or slot.book.endswith("ZN2")):
            continue  # E4 防护：只借汉字槽
        candidates.append((code, slot))

    if strategy == "rare-first":
        # 真空白槽最安全（零风险），其余按码序（配合 reserve 已排除硬编码用字）
        candidates.sort(key=lambda t: (0 if _glyph_blank(font_dir, t[1]) else 1, t[0]))
    elif strategy == "low-code-first":
        candidates.sort(key=lambda t: t[0])
    else:
        candidates.sort(key=lambda t: t[0])

    if len(candidates) < len(need_slots):
        issues.append(Issue(
            "ERROR", "E6",
            f"空闲汉字槽位不足: 需要 {len(need_slots)} 个，仅 {len(candidates)} 个可用"))

    for ch, (code, slot) in zip(need_slots, candidates):
        if xp and xp.glyph_index(ch) is not None:
            src = f"xp:K0CHIN:{xp.glyph_index(ch)}"
        else:
            src = "ttf:required"
            issues.append(Issue(
                "WARNING", "W2",
                f"缺字 {ch!r} 在 XP K0CHIN 无字形，需 TTF 渲染后写入槽位 "
                f"{slot.book}#{slot.index}"))
        assignments.append(Assignment(
            char=ch, code=code, code_hex=f"{code:04x}",
            book=slot.book, index=slot.index, kind="borrow",
            original_char=slot.char, glyph_source=src,
            frequency=counter[ch], origins=sorted(origins.get(ch, ()))))

    assignments.sort(key=lambda a: (-a.frequency, a.char))
    return assignments, issues


# ---------------------------------------------------------------------------
# 冲突校验
# ---------------------------------------------------------------------------

def validate(assignments: List[Assignment], counter: Counter,
             sm: SlotMap) -> List[Issue]:
    issues: List[Issue] = []

    # E1 一字多槽
    by_char: Dict[str, Set[int]] = defaultdict(set)
    for a in assignments:
        by_char[a.char].add(a.code)
    for ch, codes in by_char.items():
        if len(codes) > 1:
            issues.append(Issue(
                "ERROR", "E1",
                f"字符 {ch!r} 被分配到多个槽位: {[hex(c) for c in sorted(codes)]}"))

    # E2 一槽多字
    by_code: Dict[int, Set[str]] = defaultdict(set)
    for a in assignments:
        by_code[a.code].add(a.char)
    for code, chars in by_code.items():
        if len(chars) > 1:
            issues.append(Issue(
                "ERROR", "E2",
                f"槽位 {code:#06x} 被分配给多个字符: {sorted(chars)}"))

    # E3 借用槽位未空闲：原字仍出现在译文
    for a in assignments:
        if a.kind == "borrow" and a.original_char in counter:
            issues.append(Issue(
                "ERROR", "E3",
                f"借用槽位 {a.code:#06x}({a.book}#{a.index}) 的原字 "
                f"{a.original_char!r} 仍出现在译文中 "
                f"({counter[a.original_char]} 次)，会显示成 {a.char!r}"))

    # E4 非汉字槽位
    for a in assignments:
        if a.kind != "borrow":
            continue
        slot = sm.code_to_slot.get(a.code)
        if not slot or not (slot.book.endswith("ZN1") or slot.book.endswith("ZN2")):
            issues.append(Issue(
                "ERROR", "E4",
                f"借用槽位 {a.code:#06x} 不在汉字区 ZN1/ZN2"))

    # E5 字形源缺失：K0CHIN 是可选字形源，未收录时走 TTF 渲染即可，
    # 只记录警告供后续字形补绘清单使用，不阻断分配表。
    for a in assignments:
        if a.kind == "borrow" and a.glyph_source == "ttf:required":
            issues.append(Issue(
                "WARNING", "E5",
                f"缺字 {a.char!r} 不在 XP K0CHIN，需用 TTF 渲染写入 "
                f"{a.book}#{a.index}"))

    # E6 槽位越界 / 未分配
    assigned_codes = set(by_code)
    for ch in counter:
        if ch not in by_char:
            issues.append(Issue(
                "ERROR", "E6", f"译文字符 {ch!r} 未被分配槽位"))
    for code in assigned_codes:
        if code not in sm.code_to_slot:
            issues.append(Issue(
                "ERROR", "E6", f"分配码 {code:#06x} 不在 DC 字库"))

    # E7 控制字符残留（由调用方检查，这里只校验字符本身）
    for ch in counter:
        if ord(ch) < 0x20:
            issues.append(Issue(
                "ERROR", "E7", f"译文含控制字符 U+{ord(ch):04X}"))

    return issues


# ---------------------------------------------------------------------------
# 输出
# ---------------------------------------------------------------------------

def write_outputs(assignments: List[Assignment], issues: List[Issue],
                  counter: Counter, sm: SlotMap,
                  json_path: Path, csv_path: Path) -> dict:
    errors = [i for i in issues if i.level == "ERROR"]
    warnings = [i for i in issues if i.level == "WARNING"]
    keeps = [a for a in assignments if a.kind == "keep"]
    borrows = [a for a in assignments if a.kind == "borrow"]

    report = {
        "summary": {
            "target_chars": len(counter),
            "target_occurrences": sum(counter.values()),
            "dc_slot_codes": len(sm.code_to_slot),
            "dc_distinct_chars": len(sm.char_to_slots),
            "keep_slots": len(keeps),
            "borrow_slots": len(borrows),
            "free_slots_after": len(sm.code_to_slot) - len(keeps) - len(borrows),
            "errors": len(errors),
            "warnings": len(warnings),
            "verdict": "PASS" if not errors else "FAIL",
        },
        "assignments": [asdict(a) for a in assignments],
        "issues": [asdict(i) for i in issues],
    }

    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                         encoding="utf-8")

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["char", "kind", "sjis_code", "book", "glyph_index",
                    "original_char", "glyph_source", "frequency", "origins"])
        for a in assignments:
            w.writerow([a.char, a.kind, a.code_hex, a.book, a.index,
                        a.original_char, a.glyph_source, a.frequency,
                        "|".join(a.origins)])

    return report


def print_report(report: dict, json_path: Path, csv_path: Path) -> None:
    s = report["summary"]
    print("=== 槽位分配结果 ===")
    print(f"  译文不同汉字      : {s['target_chars']}")
    print(f"  译文汉字出现次数  : {s['target_occurrences']}")
    print(f"  DC 可用槽位码     : {s['dc_slot_codes']}")
    print(f"  同形沿用 (keep)   : {s['keep_slots']}")
    print(f"  缺字借用 (borrow) : {s['borrow_slots']}")
    print(f"  分配后剩余空槽    : {s['free_slots_after']}")
    print(f"  错误 {s['errors']} / 警告 {s['warnings']}  -> {s['verdict']}")
    for issue in report["issues"]:
        print(f"  [{issue['level']} {issue['code']}] {issue['message']}")
    print(f"\nJSON: {json_path}")
    print(f"CSV : {csv_path}")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="GFT 槽位分配表自动生成与冲突校验")
    ap.add_argument("--font-dir", default="reference/dc-game-extracted/FONT")
    ap.add_argument("--xp-gft", default="reference/pm3xp-gft/K0CHIN.GFT",
                    help="XP 繁中字形源；留空或 --no-xp 则只分配不取字形")
    ap.add_argument("--no-xp", action="store_true")
    ap.add_argument("--text", action="append", default=[],
                    metavar="FILE[=LABEL]", help="纯文本译文")
    ap.add_argument("--jsonl", action="append", default=[],
                    metavar="FILE[=LABEL]", help="JSONL 译文（取 text 字段）")
    ap.add_argument("--db", default=None, help="SQLite 数据库")
    ap.add_argument("--db-column", default="text", choices=["text", "zh_hant", "zh_hans"],
                    help="读取的 units 列：text=日文原文（默认）/ zh_hant=繁体译文")
    ap.add_argument("--source", default=None,
                    help="限定数据库来源 code: dc / dos / pm3xp")
    ap.add_argument("--chars", default=None, help="直接指定字符集合")
    ap.add_argument("--reserve", default="",
                    help="必须保留原字形的字符（如日文人名用字）")
    ap.add_argument("--reserve-file", default=None,
                    help="保留字文件（每行一个字符；EXE 硬编码用字等）")
    ap.add_argument("--strategy", default="rare-first",
                    choices=("rare-first", "low-code-first"))
    ap.add_argument("--out", default="data/text/slot_allocation.json")
    ap.add_argument("--csv", default="data/text/slot_allocation.csv")
    args = ap.parse_args()

    counter, origins = collect_chars(args)
    if not counter:
        print("错误: 未收集到任何汉字，请检查 --text/--jsonl/--db 参数",
              file=sys.stderr)
        return

    sm = SlotMap(args.font_dir)
    xp = None
    if not args.no_xp and args.xp_gft and Path(args.xp_gft).exists():
        xp = XpFontMap(args.xp_gft)
    else:
        print("注意: 未加载 XP 字形源，缺字标记为 ttf:required", file=sys.stderr)

    reserve = set(args.reserve)
    if args.reserve_file:
        with open(args.reserve_file, encoding="utf-8") as fh:
            reserve |= {c for line in fh for c in line.strip() if c}
    assignments, issues = allocate(counter, origins, sm, xp, reserve,
                                   args.strategy, args.font_dir)
    issues.extend(validate(assignments, counter, sm))
    report = write_outputs(assignments, issues, counter, sm,
                           Path(args.out), Path(args.csv))
    print_report(report, Path(args.out), Path(args.csv))

    if report["summary"]["errors"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
