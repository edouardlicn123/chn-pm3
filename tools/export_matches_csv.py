#!/usr/bin/env python3
"""从数据库导出 translation_matches.csv 与 translation_stats.json。

背景：match_translations.py 会重算并覆盖译文字段，因此复用回填等手工
修正后不能用其重跑导出；本脚本只做只读导出，保证 CSV/统计与库内数据一致。

review=Y 规则（在原工具基础上扩充）：
  1. dp_monotone 且 confidence < 0.60（原规则）
  2. 日文侧的 %宏（如 %frstname）在译文中缺失 —— 疑似系统性错位配对
"""
import csv
import json
import re
import sqlite3
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data/text/pm_text.sqlite3"
CSV = ROOT / "data/text/translation_matches.csv"
STATS = ROOT / "data/text/translation_stats.json"

TOK = re.compile(r"%[A-Za-z_][A-Za-z_0-9]*")


def main() -> None:
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row

    rows = db.execute(
        """
        SELECT u.unit_id, f.rel_path AS dc_file, u.seq, u.text AS text_ja,
               u.zh_hant, u.zh_hans, t.source_code, t.source_file, t.source_seq,
               t.method, t.confidence, t.status, t.note
        FROM units u
        JOIN files f ON f.file_id = u.file_id
        LEFT JOIN dc_translation t ON t.unit_id = u.unit_id
        WHERE u.has_cjk = 1 AND f.source_id = 1
        ORDER BY u.unit_id
        """
    ).fetchall()

    macro_bad_ids = {
        r["unit_id"]
        for r in rows
        if r["status"] == "matched" and r["zh_hant"]
        and set(TOK.findall(r["text_ja"] or "")) - set(TOK.findall(r["zh_hant"]))
    }

    out = []
    for r in rows:
        review = "Y" if (
            r["unit_id"] in macro_bad_ids
            or (r["status"] == "matched" and r["method"] == "manual_ai")
            or (r["status"] == "matched" and r["method"] in ("dp_monotone", "dp_banded", "dp_aligned")
                and r["confidence"] is not None and r["confidence"] < 0.60)
        ) else ""
        out.append([
            r["unit_id"], r["dc_file"], r["seq"], r["text_ja"],
            r["zh_hant"] or "", r["zh_hans"] or "",
            r["source_code"] or "", r["source_file"] or "", r["source_seq"] if r["source_seq"] is not None else "",
            r["method"] or "", r["confidence"] if r["confidence"] is not None else "",
            r["status"], review, r["note"] or "",
        ])

    with CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["unit_id", "dc_file", "seq", "text_ja", "zh_hant", "zh_hans",
                    "source_code", "source_file", "source_seq", "method",
                    "confidence", "status", "review", "note"])
        w.writerows(out)

    matched = [r for r in rows if r["status"] == "matched"]
    cjk = len(rows)
    status_counts = Counter(r["status"] for r in rows)
    method_counts = Counter(r["method"] for r in matched if r["method"])
    review_flagged = sum(
        1 for r in rows
        if r["status"] == "matched" and (
            r["unit_id"] in macro_bad_ids
            or r["method"] == "manual_ai"
            or (r["method"] in ("dp_monotone", "dp_banded", "dp_aligned")
                and r["confidence"] is not None and r["confidence"] < 0.60)
        )
    )

    stats = {
        "stats": {
            "dc_units_total": db.execute(
                "SELECT COUNT(*) FROM units u JOIN files f ON f.file_id=u.file_id"
                " WHERE f.source_id=1").fetchone()[0],
            "dc_units_cjk": cjk,
            "translatable_candidates": cjk - status_counts.get("garbled_ja", 0),
            "matched_total": len(matched),
            "coverage_of_cjk": round(100.0 * len(matched) / cjk, 2),
            "coverage_of_candidates": round(
                100.0 * len(matched) / (cjk - status_counts.get("garbled_ja", 0)), 2),
            "by_source": dict(Counter(
                r["source_code"] for r in matched if r["source_code"])),
            "by_method": dict(method_counts),
            "status_counts": {
                **dict(status_counts),
                "skip_non_cjk": db.execute(
                    "SELECT COUNT(*) FROM units u JOIN files f ON f.file_id=u.file_id"
                    " WHERE f.source_id=1 AND u.has_cjk=0").fetchone()[0],
            },
            "review_flagged": review_flagged,
            "macro_mismatch_flagged": len(macro_bad_ids),
            "zh_hans_filled": sum(1 for r in rows if r["zh_hans"]),
        },
        "_note": "由 tools/export_matches_csv.py 从数据库只读导出；"
                 "勿用 match_translations.py 重跑（会覆盖库内译文）。",
    }
    STATS.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"CSV rows={len(out)}  matched={len(matched)}  review=Y {review_flagged}"
          f"  (宏错配 {len(macro_bad_ids)})")


if __name__ == "__main__":
    main()
