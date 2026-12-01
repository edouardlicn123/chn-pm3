#!/usr/bin/env python3
"""修复宏错位配对（dc_translation 中 method 为 dp_monotone/seq_equal 的条目）。

原理：EVX 脚本每行的 %宏（%hight、%kihin、%frstname…）是该行的唯一签名，
正确译文必然包含相同宏集合。DP 对齐在数值屏等模板区发生整体偏移时，
配对双方的宏集合不一致。本脚本在 XP 侧同文件内按宏签名重新配对。

规则：
  1. 仅处理「matched 且日文宏集合 ⊄ 译文宏集合」的原始配对（不含 duplicate_reuse）。
  2. 候选 = XP 同文件、日文宏集合 ⊆ 译文宏集合、且位于当前配对 ±WINDOW 内的单元；
     宏集合完全相等者优先。
  3. 同文件内候选目标必须互不相同（保持单射）；冲突则该文件放弃自动修复。
  4. 无候选 → 回退 no_match 并清空译文；有唯一候选 → 重配（method=macro_repair）。

用法：python3 repair_macro_mismatch.py [--apply]
  默认干跑只打印提案；--apply 才写库。
"""
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data/text/pm_text.sqlite3"
TOK = re.compile(r"%[A-Za-z_][A-Za-z_0-9]*")
WINDOW = 8  # 允许的候选窗口（相对当前 source_seq）

APPLY = "--apply" in sys.argv

db = sqlite3.connect(DB)
db.row_factory = sqlite3.Row

flagged = db.execute(
    """
    SELECT t.unit_id, f.rel_path AS dc_file, u.seq, t.source_file, t.source_seq,
           u.text_display AS ja, u.zh_hant AS zh, t.confidence
    FROM dc_translation t
    JOIN units u ON u.unit_id = t.unit_id
    JOIN files f ON f.file_id = u.file_id
    WHERE t.status='matched' AND t.method != 'duplicate_reuse'
      AND t.source_file IS NOT NULL
    """
).fetchall()

# 按来源文件分组 XP 单元
xp_cache: dict[str, list] = {}
def xp_units(fname: str):
    if fname not in xp_cache:
        xp_cache[fname] = db.execute(
            """
            SELECT u.seq, u.text_display AS text FROM units u
            JOIN files f ON f.file_id = u.file_id
            WHERE f.source_id = 3 AND f.rel_path = ?
            ORDER BY u.seq
            """,
            (fname,),
        ).fetchall()
    return xp_cache[fname]

bad = []
for r in flagged:
    ja_set = set(TOK.findall(r["ja"] or ""))
    zh_set = set(TOK.findall(r["zh"] or ""))
    if ja_set - zh_set:
        bad.append(r)

by_file = defaultdict(list)
for r in bad:
    by_file[r["source_file"]].append(r)

repairs, reverts, unresolved = [], [], []

for fname, rows in sorted(by_file.items()):
    pool = xp_units(fname)
    proposals = {}
    ok = True
    for r in rows:
        ja_set = set(TOK.findall(r["ja"] or ""))
        cands = []
        for p in pool:
            zset = set(TOK.findall(p["text"] or ""))
            if not ja_set or not (ja_set <= zset):
                continue
            exact = ja_set == zset
            dist = abs((p["seq"] or 0) - (r["source_seq"] or 0))
            if dist > WINDOW:
                continue
            cands.append((0 if exact else 1, dist, p["seq"], p["text"]))
        cands.sort(key=lambda c: (c[0], c[1]))
        if not cands:
            reverts.append((r, fname, "无宏一致候选"))
            continue
        best = cands[0]
        # 平局（同分多候选）→ 不动
        if len(cands) > 1 and cands[1][:2] == best[:2]:
            unresolved.append((r, fname, f"候选歧义 {len(cands)} 个"))
            ok = False
            continue
        proposals[r["unit_id"]] = best
    # 单射校验：目标 XP seq 不得重复
    targets = defaultdict(list)
    for uid, (rank, dist, seq, text) in proposals.items():
        targets[seq].append(uid)
    for seq, uids in targets.items():
        if len(uids) > 1:
            ok = False
            for uid in uids:
                r = next(x for x in rows if x["unit_id"] == uid)
                unresolved.append((r, fname, f"多单元争抢 XP#{seq}"))
            proposals = {k: v for k, v in proposals.items()
                         if v[2] != seq}
    for uid, (rank, dist, seq, text) in proposals.items():
        r = next(x for x in rows if x["unit_id"] == uid)
        repairs.append((r, fname, seq, text))

print(f"标记错位 {len(bad)} 条 / 涉及 {len(by_file)} 文件")
print(f"可自动修复 {len(repairs)} | 回退搁置 {len(reverts)} | 人工 {len(unresolved)}\n")

for r, fname, seq, text in repairs:
    print(f"[修复] {r['dc_file']}#{r['seq']}  {r['source_file']}#{r['source_seq']} -> {fname}#{seq}")
    print(f"   ja: {r['ja'][:52]!r}")
    print(f"   旧zh: {r['zh'][:52]!r}")
    print(f"   新zh: {text[:52]!r}")

for r, fname, why in reverts:
    print(f"[回退] {r['dc_file']}#{r['seq']} <- {fname}#{r['source_seq']}  ({why})")
    print(f"   ja: {r['ja'][:60]!r}")

for r, fname, why in unresolved:
    print(f"[人工] {r['dc_file']}#{r['seq']} <- {fname}#{r['source_seq']}  ({why})")

if APPLY:
    print("\n--apply: 写库...")
    for r, fname, seq, text in repairs:
        db.execute("UPDATE units SET zh_hant=? WHERE unit_id=?", (text, r["unit_id"]))
        db.execute(
            """UPDATE dc_translation SET source_file=?, source_seq=?,
               method='macro_repair',
               note='宏签名重配: '||?||'#'||?||' (原 '||?||'#'||?||' 宏错位)'
               WHERE unit_id=?""",
            (fname, seq, fname, seq, r["source_file"], r["source_seq"], r["unit_id"]),
        )
    for r, fname, why in reverts:
        db.execute("UPDATE units SET zh_hant=NULL WHERE unit_id=?", (r["unit_id"],))
        db.execute(
            """UPDATE dc_translation SET status='no_match', method=NULL, confidence=NULL,
               source_code=NULL, source_file=NULL, source_seq=NULL,
               note='宏校验失败且文件内无宏一致候选，回退搁置' WHERE unit_id=?""",
            (r["unit_id"],),
        )
    db.commit()
    n = db.execute("SELECT COUNT(*) FROM dc_translation WHERE method='macro_repair'").fetchone()[0]
    print(f"完成: macro_repair {n} 条, 回退 {len(reverts)} 条")
else:
    print("\n(干跑，未写库。加 --apply 执行)")
