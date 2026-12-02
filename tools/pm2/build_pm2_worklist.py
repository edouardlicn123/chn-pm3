#!/usr/bin/env python3
"""Build the Phase 2 translation worklist from PM2 text + alignment proposals.

The worklist is the hand-off between extraction and translation.  It contains
only translatable unit classes (`japanese_text`, `placeholder`), keeps the
original Japanese text and ordered placeholders, and attaches any DOS Chinese
candidate proposed by align_pm2_text.py.  Translation columns are left empty.

This tool does not translate, does not call an LLM, and does not write to any
database.  Default output is stdout summary; use --csv-out/--jsonl-out to save.

Usage:
  python3 tools/pm2/build_pm2_worklist.py
  python3 tools/pm2/build_pm2_worklist.py --csv-out data/text/pm2_worklist.csv
  python3 tools/pm2/build_pm2_worklist.py \
      --align-jsonl data/text/pm2_align.jsonl \
      --jsonl-out data/text/pm2_worklist.jsonl
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import PM2Error  # noqa: E402
from inventory_pm2_controls import classify_unit  # noqa: E402
from align_pm2_text import is_translatable_pm2  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PM2_JSONL = ROOT / "data/text/pm2_text.jsonl"
DEFAULT_ALIGN_JSONL = ROOT / "data/text/pm2_align.jsonl"

FIELDS = [
    "seq",
    "raw_offset",
    "class",
    "text_ja",
    "placeholders",
    "dos_file",
    "dos_seq",
    "text_zh",
    "align_score",
    "align_confidence",
    "zh_hant",
    "zh_hans",
    "status",
    "note",
]


def load_jsonl(path: Path, *, optional: bool = False) -> list[dict]:
    if not path.exists():
        if optional:
            return []
        raise PM2Error(f"JSONL not found: {path}")
    rows = []
    with path.open(encoding="utf-8") as fh:
        for no, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise PM2Error(f"{path}:{no}: {exc}") from exc
    return rows


def build(units: list[dict], alignments: list[dict]) -> list[dict]:
    by_seq = {row["pm2_seq"]: row for row in alignments}
    worklist = []
    for unit in units:
        kind = classify_unit(unit)
        if kind not in ("japanese_text", "placeholder"):
            continue
        match = by_seq.get(unit.get("seq"))
        note = ""
        status = "todo"
        if kind == "placeholder":
            note = "non-CJK placeholder-only unit; verify tokens/order"
            status = "keep"
        elif not is_translatable_pm2(unit):
            note = "no Han/kana; likely UI label or symbol - verify before translating"
            status = "keep"
        worklist.append(
            {
                "seq": unit.get("seq"),
                "raw_offset": f"0x{unit['raw_offset']:x}",
                "class": kind,
                "text_ja": unit.get("text") or "",
                "placeholders": "|".join(unit.get("placeholders") or []),
                "dos_file": match.get("dos_file") if match else "",
                "dos_seq": match.get("dos_seq") if match else "",
                "text_zh": match.get("text_zh") if match else "",
                "align_score": match.get("score") if match else "",
                "align_confidence": match.get("confidence") if match else "",
                "zh_hant": "",
                "zh_hans": "",
                "status": status,
                "note": note,
            }
        )
    return worklist


def print_summary(worklist: list[dict]) -> None:
    classes = Counter(row["class"] for row in worklist)
    statuses = Counter(row["status"] for row in worklist)
    aligned = sum(1 for row in worklist if row["dos_seq"] != "")
    translatable = statuses.get("todo", 0)
    print(f"worklist units: {len(worklist):,}")
    print("classes: " + ", ".join(f"{k} {v:,}" for k, v in classes.items()))
    print("status: " + ", ".join(f"{k} {v:,}" for k, v in statuses.items()))
    print(
        f"with DOS candidate: {aligned:,} "
        f"({100.0 * aligned / translatable:.2f}% of translatable)"
        if translatable
        else "with DOS candidate: 0"
    )
    print("no translation performed; zh_hant/zh_hans are empty")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build the PM2 Phase 2 translation worklist (no translation).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--pm2-jsonl", type=Path, default=DEFAULT_PM2_JSONL)
    parser.add_argument("--align-jsonl", type=Path, default=DEFAULT_ALIGN_JSONL)
    parser.add_argument("--csv-out", type=Path)
    parser.add_argument("--jsonl-out", type=Path)
    args = parser.parse_args(argv)
    try:
        units = load_jsonl(args.pm2_jsonl)
        alignments = load_jsonl(args.align_jsonl, optional=True)
        worklist = build(units, alignments)
        print_summary(worklist)
        if args.csv_out:
            args.csv_out.parent.mkdir(parents=True, exist_ok=True)
            with args.csv_out.open("w", newline="", encoding="utf-8-sig") as fh:
                writer = csv.DictWriter(fh, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(worklist)
            print(f"wrote {len(worklist):,} rows -> {args.csv_out}")
        if args.jsonl_out:
            args.jsonl_out.parent.mkdir(parents=True, exist_ok=True)
            with args.jsonl_out.open("w", encoding="utf-8") as fh:
                for row in worklist:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"wrote {len(worklist):,} rows -> {args.jsonl_out}")
        return 0
    except (PM2Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
