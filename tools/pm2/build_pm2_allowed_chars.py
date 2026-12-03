#!/usr/bin/env python3
"""Build the PM2 character allow list (P0-10 用字收敛).

The two character tables of PM2 hold 1,834 slots each and have no empty
slot, so every distinct character of the translation consumes a slot.  The
translation therefore needs an explicit character budget.

The allow list is built from three sources:

  1. the characters that are already used by the accepted translations and by
     the rows that stay Japanese (they are unavoidable),
  2. the DOS Chinese edition of the same game (data/text/dos_text.jsonl) -
     it is the best predictor of which characters this script needs; the
     characters are ranked by their frequency in that text,
  3. the XP Chinese PM3 translation (data/text/pm3xp_text.jsonl) - only as a
     tie breaker, for terms the DOS edition does not cover.

Usage:
  python3 tools/pm2/build_pm2_allowed_chars.py --budget 1600
  python3 tools/pm2/build_pm2_allowed_chars.py --budget 1600 --report-only
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import is_han  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = PROJECT_ROOT / "data/text/pm2_text.sqlite3"
DEFAULT_OUT = PROJECT_ROOT / "data/text/pm2_allowed_chars.txt"
DEFAULT_DOS = PROJECT_ROOT / "data/text/dos_text.jsonl"
DEFAULT_XP = PROJECT_ROOT / "data/text/pm3xp_text.jsonl"


def used_chars(db: Path) -> set[str]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        chars: set[str] = set()
        for (text,) in con.execute(
            "SELECT zh_hant FROM pm2_translation WHERE zh_hant IS NOT NULL AND zh_hant <> ''"
        ):
            chars |= {ch for ch in text if is_han(ch)}
        for (text,) in con.execute(
            "SELECT text_ja FROM pm2_translation WHERE status = 'keep'"
        ):
            chars |= {ch for ch in (text or "") if is_han(ch)}
        return chars
    finally:
        con.close()


def corpus_freq(path: Path, source: str | None) -> Counter:
    freq: Counter = Counter()
    if not path.exists():
        return freq
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if source and obj.get("source") != source:
                continue
            for ch in obj.get("text") or "":
                if is_han(ch):
                    freq[ch] += 1
    return freq


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--dos", type=Path, default=DEFAULT_DOS)
    ap.add_argument("--xp", type=Path, default=DEFAULT_XP)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--budget", type=int, default=1600,
                    help="maximum number of Han characters in the allow list")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    used = used_chars(args.db)
    dos = corpus_freq(args.dos, "dos")
    xp = corpus_freq(args.xp, "pm3xp")

    pool: list[str] = []
    seen: set[str] = set()
    for ch, _count in sorted(dos.items(), key=lambda kv: (-kv[1], kv[0])):
        if ch in used or ch in seen:
            continue
        seen.add(ch)
        pool.append(ch)
    for ch, _count in sorted(xp.items(), key=lambda kv: (-kv[1], kv[0])):
        if ch in used or ch in seen:
            continue
        seen.add(ch)
        pool.append(ch)

    room = max(0, args.budget - len(used))
    allowed = sorted(used) + pool[:room]

    print(f"already used      : {len(used)}")
    print(f"DOS candidate pool: {len(dos)}")
    print(f"budget            : {args.budget} -> room {room}")
    print(f"allow list size   : {len(allowed)}")
    if args.report_only:
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# PM2 允许用字（白名单）\n"
        f"# 由 tools/pm2/build_pm2_allowed_chars.py 生成：预算 {args.budget} 个汉字\n"
        f"# 已用 {len(used)} + 候选 {min(room, len(pool))}（按 DOS 中文版字频排序）\n"
        "# 译文必须只使用本表中的汉字\n"
    )
    text = header + "".join(allowed) + "\n"
    args.out.write_text(text, encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
