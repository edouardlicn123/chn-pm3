#!/usr/bin/env python3
"""把 locate-v4.csv 的定位结果作为提案写入 hidden_seg_map。

只更新 applied=0 的行（已写盘行不动）；DB 缺行时按 CSV 的 raw_idx 插入。
不改镜像。之后由 patch_hidden_fill 的门禁决定能否写盘。
"""
import argparse
import csv
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=str(ROOT / "work/hidden-align/locate-v4.csv"))
    ap.add_argument("--db", default=str(ROOT / "data/text/pm_text.sqlite3"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    con = sqlite3.connect(args.db)
    existing = {}
    for rid, ci, ki, applied in con.execute(
            "SELECT id, container_idx, kept_idx, coalesce(applied,0) FROM hidden_seg_map"):
        existing[(ci, ki)] = (rid, applied)

    upd = ins = skip = 0
    with open(args.csv, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["method"] == "none":
                continue
            ci, ki = int(r["container"]), int(r["kept_idx"])
            score = float(r["sim"])
            matched = r["method"] in ("direct", "dup", "dup_x") and score >= 0.55
            status = "matched" if matched else "fuzzy"
            cur = existing.get((ci, ki))
            if cur and cur[1] == 1:
                skip += 1
                continue
            if cur:
                upd += 1
                if not args.dry_run:
                    con.execute(
                        "UPDATE hidden_seg_map SET xp_file=?, xp_seq=?, zh_hant=?, "
                        "score=?, status=?, applied=0, skip_reason=NULL WHERE id=?",
                        (r["xp_file"], int(r["xp_seq"]), r["zh"], score, status, cur[0]))
            else:
                ins += 1
                if not args.dry_run:
                    con.execute(
                        "INSERT INTO hidden_seg_map (container_idx, kept_idx, raw_idx, "
                        "ja_text, xp_file, xp_seq, zh_hant, score, status, applied, skip_reason) "
                        "VALUES (?,?,?,?,?,?,?,?,?,0,NULL)",
                        (ci, ki, int(r["raw_idx"]), r["ja"], r["xp_file"],
                         int(r["xp_seq"]), r["zh"], score, status))
    if not args.dry_run:
        con.commit()
    con.close()
    print(f"update={upd} insert={ins} keep-applied={skip}"
          f"{' (dry-run)' if args.dry_run else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
