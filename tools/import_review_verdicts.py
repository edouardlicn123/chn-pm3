#!/usr/bin/env python3
"""把 review.html 导出的判定 JSON 导入 review_verdicts 表。

导出 JSON 形如 [{"k":"low-1","v":"ok","ja":"...","zh":"..."}]，其中 ja/zh 是
清单显示文本（已剥 ESC 控制码；ps 行 zh 末尾带「配对可能错位」chip 文本）。
导入时按显示文本反查 hidden_seg_map 的原始行（去 ESC 后精确匹配，空白归一
兜底），把判定展开到所有匹配行。

用法：python tools/import_review_verdicts.py work/hidden-align/verify/review_verdicts_round2.json
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data/text/pm_text.sqlite3"

ESC_RE = re.compile(r"\x1b(?:\[\d*|\]|#[0-9A-Fa-f]{0,2}|%[A-Za-z0-9_]*|[A-Za-z][0-9,;.\-]*)")
CHIP = "配对可能错位"

REASON_BY_KIND = {
    "low": ("low-score", "unverified"),
    "ef": ("encode-fail%",),
    "ov": ("overlong",),
}


def display(t: str) -> str:
    return ESC_RE.sub("", t or "")


def norm(t: str) -> str:
    return re.sub(r"\s+", "", display(t))


def main() -> None:
    src = Path(sys.argv[1])
    entries = json.loads(src.read_text(encoding="utf-8"))
    con = sqlite3.connect(DB)
    rows = con.execute(
        "SELECT id, container_idx, kept_idx, skip_reason, ja_text, zh_hant "
        "FROM hidden_seg_map").fetchall()

    # 预建显示文本索引
    exact: dict[tuple[str, str], list] = defaultdict(list)
    loose: dict[tuple[str, str], list] = defaultdict(list)
    for r in rows:
        rid, ci, ki, reason, ja, zh = r
        exact[(display(ja), display(zh))].append(r)
        loose[(norm(ja), norm(zh))].append(r)

    inserts = []
    seen_rids = set()
    unmatched = []
    for e in entries:
        kind = e["k"].rsplit("-", 2)[0] if e["k"].startswith("ps-") else e["k"].rsplit("-", 1)[0]
        verdict, ja, zh = e["v"], e["ja"], e["zh"]
        if kind == "ps" and zh.endswith(CHIP):
            zh = zh[: -len(CHIP)]
        key = (ja, zh)
        cands = exact.get(key) or loose.get((norm(ja), norm(zh))) or []
        if kind in REASON_BY_KIND:
            pats = tuple(REASON_BY_KIND[kind])
            cands = [c for c in cands if any(c[3].startswith(p.rstrip("%")) or c[3] == p for p in pats)]
        if not cands:
            unmatched.append(e)
            continue
        if kind == "ps":
            # ps 清单只列 pair-suspect 容器；同一文本在已填容器有 identical 副本，
            # 先收紧到 pair-suspect 行消歧
            ps_cands = [c for c in cands if c[3] == "pair-suspect"]
            if ps_cands:
                cands = ps_cands
            cis = sorted({c[1] for c in cands})
            if len(cis) != 1:
                unmatched.append({**e, "err": f"跨容器 {cis}"})
                continue
            ci = cis[0]
            inserts.append(("ps", ci, None, verdict, ja, zh, e["k"]))
        else:
            for rid, ci, ki, reason, dja, dzh in cands:
                if rid in seen_rids:
                    continue
                seen_rids.add(rid)
                inserts.append((kind, ci, ki, verdict, ja, zh, e["k"]))

    con.executemany(
        "INSERT OR REPLACE INTO review_verdicts"
        "(kind, container_idx, kept_idx, verdict, ja_text, zh_hant) VALUES (?,?,?,?,?,?)",
        [t[:6] for t in inserts])
    con.commit()
    kinds = defaultdict(int)
    verdicts = defaultdict(int)
    for k, _, _, v, _, _, _ in inserts:
        kinds[k] += 1
        verdicts[v] += 1
    print(f"导入 {len(inserts)} 行：kind={dict(kinds)} verdict={dict(verdicts)}")
    if unmatched:
        print("未匹配：")
        for e in unmatched:
            print(" ", e["k"], e["v"], repr(e["ja"][:40]), repr(e["zh"][:40]))
        sys.exit(1)


if __name__ == "__main__":
    main()
