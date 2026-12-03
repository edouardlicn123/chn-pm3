#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""繁盘冻结字符集 manifest 生成（devdocs/007 Step 2）。

输出 data/text/charset_zht.json：
  * chars: 逐字来源标签（ja-units / ja-hidden / ja-labels / ja-exe /
    edu-standard / exception）；
  * capacity: 原生槽、需借位、可捐槽位与空白槽统计；
  * gate: 译文与标签用字必须全部落在冻结集内。

用法::

  python3 tools/build_charset.py            # 繁盘
  python3 tools/build_charset.py --lang zhs # 简盘（标准已定，延后执行）
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from charset_lib import EXCEPTIONS, build_charset, write_manifest  # noqa: E402
from config import load_config  # noqa: E402
from gft_slots import SlotMap, _is_kanji  # noqa: E402


def iter_translated_texts(root: Path, db: Path):
    with sqlite3.connect(db) as con:
        for (text,) in con.execute(
                "SELECT zh_hant FROM units WHERE zh_hant IS NOT NULL"):
            yield "units", text
        for (text,) in con.execute(
                "SELECT zh_hant FROM hidden_seg_map WHERE zh_hant IS NOT NULL"):
            yield "hidden", text
    for name in ("exe_labels_zht.json", "ui_labels.json"):
        data = json.loads((root / "data/text" / name)
                          .read_text(encoding="utf-8"))
        for value in data.get("labels", {}).values():
            yield name, value
        for value in data.get("placeholder_fixes", {}).values():
            yield name, value


def _blank(font_dir: Path, slot) -> bool:
    with open(font_dir / f"{slot.book}.GFT", "rb") as fh:
        fh.seek(16 + slot.index * 72)
        return not any(fh.read(72))


def main() -> None:
    ap = argparse.ArgumentParser(description="生成冻结字符集 manifest")
    ap.add_argument("--lang", default="zht")
    ap.add_argument("--db", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cfg = load_config()
    lang = cfg.lang(args.lang)
    db = Path(args.db) if args.db else cfg.path(cfg.db)
    out = Path(args.out) if args.out else cfg.path(lang.charset)
    font_dir = cfg.path(cfg.font_dir)

    cs = build_charset(cfg.root, db,
                       cfg.root / "data/text/refs/tc_zhangyong1979.txt",
                       cfg.root / "data/text/reserved_chars.txt")
    if lang.code == "zht":
        allowed = cs.char_set
    else:
        edu2 = set()
        for line in (cfg.root / "data/text/refs/edu_standard_2.txt") \
                .read_text(encoding="utf-8").splitlines():
            for token in line.split("\t"):
                edu2.update(c for c in token if _is_kanji(c))
        # 简盘标准（延后执行）：日语残留 ∪ GB2312 一级 ∪ 共用字，此处仅预留
        allowed = cs.char_set | edu2

    sm = SlotMap(str(font_dir))
    native = allowed & sm.chars
    borrow = allowed - sm.chars

    kept_codes = set()
    dup_slots = []
    for ch in sorted(native):
        slot = sm.char_to_slot(ch)
        kept_codes.add(slot.code)
    for code, slot in sm.code_to_slot.items():
        if code in kept_codes:
            continue
        if slot.char in allowed:
            dup_slots.append(slot)
    donor_slots = [s for code, s in sm.code_to_slot.items()
                   if code not in kept_codes and s.char not in allowed]
    blank_donors = [s for s in donor_slots if _blank(font_dir, s)]

    # gate：译文用字必须全部在冻结集内
    gate_bad = {}
    for field, text in iter_translated_texts(cfg.root, db):
        for ch in text or "":
            if _is_kanji(ch) and ch not in allowed:
                gate_bad.setdefault(ch, set()).add(field)

    capacity = {
        "slots_total": len(sm.code_to_slot),
        "native_chars": len(native),
        "borrow_chars": len(borrow),
        "kept_codes": len(kept_codes),
        "donor_slots": len(donor_slots),
        "donor_blank": len(blank_donors),
        "dup_native_slots": len(dup_slots),
        "surplus": len(donor_slots) - len(borrow),
        "font_covers_all": None,
    }
    extra = {
        "gate": {
            "translated_chars_outside": {
                ch: sorted(fields) for ch, fields in gate_bad.items()},
            "verdict": "PASS" if not gate_bad else "FAIL",
        },
    }

    payload = write_manifest(cs, out, lang.code, extra=extra)
    payload["capacity"] = capacity
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                   encoding="utf-8")

    print(f"manifest: {out}")
    print(f"  全集          : {len(allowed)}")
    print(f"  来源统计      : {cs.counts()}")
    print(f"  原生字 / 借位 : {len(native)} / {len(borrow)}")
    print(f"  槽位总数      : {len(sm.code_to_slot)}")
    print(f"  可捐槽位      : {len(donor_slots)}（其中空白 {len(blank_donors)}）")
    print(f"  重复原生槽    : {len(dup_slots)}")
    print(f"  富余          : {capacity['surplus']}")
    print(f"  gate          : {extra['gate']['verdict']}")
    if gate_bad:
        for ch, fields in gate_bad.items():
            print(f"    [!] {ch!r} 不在冻结集: {sorted(fields)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
