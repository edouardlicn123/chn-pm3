#!/usr/bin/env python3
"""Phase 3 helper: build the PM2 borrow-slot allocation table (devdocs/005 §4.4).

PM2 has two character tables (A: 16x16 -> PM2FONT.BMP, B: 20x20 -> PM2FONT3.BMP)
with 1,834 reachable slots each and *no* empty slot.  A Chinese translation
therefore cannot add new codes without either

  * borrowing a slot whose original glyph is no longer needed anywhere, or
  * extending the tables (§4.5, which changes the file size and forces an
    ISO rebuild).

This tool performs the borrowing analysis:

  1. collect the characters the translation needs (zh_hant of translated rows),
  2. collect the characters that must stay available (untranslated rows, the
     "keep" rows and characters baked into bitmaps),
  3. decide which original glyphs become free (their every occurrence lives
     in a row that is already translated),
  4. hand out those slots to the new characters, most frequent first.

Output:
  * CSV  -- one row per required character (kind = keep | borrow),
  * JSON -- the same data plus the char -> SJIS code map used by
            patch_pm2_strings.py and the audit counters.

Usage:
  python3 tools/pm2/build_pm2_slot_allocation.py --dry-run
  python3 tools/pm2/build_pm2_slot_allocation.py \
      --assume-todo-translated \
      --out-csv data/text/pm2_slot_allocation.csv \
      --json-out data/text/pm2_slot_allocation.json
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import (  # noqa: E402
    CHARSET_A,
    CHARSET_B,
    DEFAULT_EXE,
    PEImage,
    is_ascii,
    is_halfwidth_kana,
    load_charsets,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = PROJECT_ROOT / "data/text/pm2_text.sqlite3"
DEFAULT_TABLE = "pm2_translation"
DEFAULT_CSV = PROJECT_ROOT / "data/text/pm2_slot_allocation.csv"
DEFAULT_JSON = PROJECT_ROOT / "data/text/pm2_slot_allocation.json"

# Characters that are baked into bitmaps (devdocs/005 §5).  Their glyphs are
# drawn from the same font atlases, so their codes must never be borrowed.
DEFAULT_RESERVED_TEXT = (
    "あなたの名前を教えて下さい"
    "地上に都あり、王は威を誇り、民は富に驕る。"
    "最初から始める時を戻す"
    "年月日"
)

CSV_FIELDS = [
    "char",
    "kind",
    "sjis_code",
    "index",
    "block",
    "column",
    "original_char",
    "a_x",
    "a_y",
    "b_x",
    "b_y",
    "freq",
    "origins",
    "note",
]


def needs_slot(char: str) -> bool:
    """ASCII and half-width kana use the single-byte renderer, not the tables."""
    return not (is_ascii(char) or is_halfwidth_kana(char))


def load_rows(db: Path, table: str) -> list[dict]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            f"SELECT seq, status, text_ja, zh_hant, placeholders FROM {table}"
        ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def analyse(
    rows: list[dict],
    table_chars: tuple[str, ...],
    *,
    assume_todo_translated: bool,
    reserved_text: str,
) -> dict:
    char_to_index = {ch: i for i, ch in enumerate(table_chars)}

    translated: list[dict] = []
    untranslated: list[dict] = []
    keep_rows: list[dict] = []
    for row in rows:
        if row["status"] == "keep":
            keep_rows.append(row)
        elif row["zh_hant"]:
            translated.append(row)
        else:
            untranslated.append(row)

    # Where does every original character still appear?
    occurrences: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for row in rows:
        for ch in row["text_ja"] or "":
            occurrences[ch].append((row["seq"], row["status"] or "todo"))

    # Characters that must remain renderable: the rows that stay Japanese.
    required_japanese: set[str] = set()
    for row in keep_rows:
        required_japanese.update(row["text_ja"] or "")
    for row in untranslated:
        if not assume_todo_translated:
            required_japanese.update(row["text_ja"] or "")
    required_japanese.update(reserved_text)

    # Translation side.
    translation_chars: Counter[str] = Counter()
    translation_origins: dict[str, list[int]] = defaultdict(list)
    for row in translated:
        for ch in row["zh_hant"]:
            if not needs_slot(ch):
                continue
            translation_chars[ch] += 1
            if len(translation_origins[ch]) < 8:
                translation_origins[ch].append(row["seq"])

    required = set(translation_chars) | required_japanese
    new_chars = {
        ch for ch in required if ch not in char_to_index and needs_slot(ch)
    }

    # A slot is freeable when every occurrence of its original glyph lives in
    # a row that is already translated.  Baked/reserved characters never free.
    freeable: list[str] = []
    blocked: list[str] = []
    for ch, occ in occurrences.items():
        if ch not in char_to_index:
            continue
        if ch in required_japanese:
            continue
        if assume_todo_translated:
            # Every untranslated row is assumed to be translated, so a glyph
            # is free as soon as no kept row still needs it.
            freeable.append(ch)
        elif all(status != "todo" for _seq, status in occ):
            freeable.append(ch)
        else:
            blocked.append(ch)

    # Prefer the least common original glyphs: they break the fewest visible
    # strings, and a rare kanji is unlikely to appear in a baked bitmap.
    # Rare glyphs first: they break the fewest visible strings.
    freeable.sort(key=lambda ch: len(occurrences[ch]))

    assign: dict[str, str] = {}
    for ch in sorted(new_chars, key=lambda c: (-translation_chars[c], c)):
        if not freeable:
            break
        original = freeable.pop(0)
        assign[ch] = original

    unassigned = sorted(new_chars - set(assign))

    # Safety audit: a borrowed slot must not be needed anywhere else.
    conflicts: list[dict] = []
    for ch, original in assign.items():
        bad = [
            {"seq": seq, "status": status}
            for seq, status in occurrences.get(original, [])
            if status == "todo" and not assume_todo_translated
        ]
        if bad:
            conflicts.append({"char": ch, "original_char": original, "occurrences": bad})
        if original in required_japanese:
            conflicts.append(
                {"char": ch, "original_char": original, "reason": "reserved_or_needed"}
            )

    return {
        "rows_total": len(rows),
        "rows_translated": len(translated),
        "rows_untranslated": len(untranslated),
        "rows_keep": len(keep_rows),
        "assume_todo_translated": assume_todo_translated,
        "translation_chars": translation_chars,
        "translation_origins": translation_origins,
        "required_japanese": required_japanese,
        "new_chars": new_chars,
        "freeable": freeable,
        "assign": assign,
        "unassigned": unassigned,
        "conflicts": conflicts,
        "occurrences": occurrences,
        "table_chars": table_chars,
    }


def build_rows(result: dict, table_a, table_b) -> list[dict]:
    rows: list[dict] = []
    translation_chars: Counter[str] = result["translation_chars"]
    translation_origins = result["translation_origins"]
    assign = result["assign"]

    for ch in result["required_japanese"] | set(translation_chars):
        if not needs_slot(ch):
            continue
        entry_a = table_a.entry_for_char(ch)
        if entry_a is not None:
            kind = "keep"
            original = ch
            entry = entry_a
            note = "own slot"
        else:
            original = assign.get(ch)
            if original is None:
                continue
            kind = "borrow"
            entry = table_a.entry_for_char(original)
            note = "borrowed slot"
        if entry is None:
            continue
        # The A and B tables have a different number of columns per block,
        # so the cell coordinates are derived from the table index (the two
        # tables carry the same sequence) instead of from the A entry.
        coord_a = (entry.index % CHARSET_A.columns * CHARSET_A.cell_size,
                   entry.index // CHARSET_A.columns * CHARSET_A.cell_size)
        coord_b = (entry.index % CHARSET_B.columns * CHARSET_B.cell_size,
                   entry.index // CHARSET_B.columns * CHARSET_B.cell_size)
        rows.append(
            {
                "char": ch,
                "kind": kind,
                "sjis_code": entry.sjis.hex(),
                "index": entry.index,
                "block": entry.block,
                "column": entry.column,
                "original_char": original,
                "a_x": coord_a[0],
                "a_y": coord_a[1],
                "b_x": coord_b[0],
                "b_y": coord_b[1],
                "freq": translation_chars.get(ch, 0),
                "origins": "|".join(str(s) for s in translation_origins.get(ch, [])),
                "note": note,
            }
        )
    rows.sort(key=lambda r: (r["kind"] != "borrow", -int(r["freq"]), r["char"]))
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--exe", type=Path, default=DEFAULT_EXE)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--table", default=DEFAULT_TABLE)
    ap.add_argument(
        "--assume-todo-translated",
        action="store_true",
        help="treat not-yet-translated rows as translated (end-state planning view)",
    )
    ap.add_argument(
        "--reserve-text",
        action="append",
        default=[],
        help="extra characters that must stay available (repeatable)",
    )
    ap.add_argument(
        "--no-default-reserve",
        action="store_true",
        help="do not reserve the built-in baked-bitmap characters",
    )
    ap.add_argument("--out-csv", type=Path, default=DEFAULT_CSV)
    ap.add_argument("--json-out", type=Path, default=DEFAULT_JSON)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    image = PEImage.from_path(args.exe)
    tables = load_charsets(image)
    table_a, table_b = tables["A"], tables["B"]
    if table_a.chars != table_b.chars:
        raise SystemExit("table A and B differ; refusing to allocate")

    rows = load_rows(args.db, args.table)
    reserved = "" if args.no_default_reserve else DEFAULT_RESERVED_TEXT
    reserved += "".join(args.reserve_text)

    result = analyse(
        rows,
        table_a.chars,
        assume_todo_translated=args.assume_todo_translated,
        reserved_text=reserved,
    )
    out_rows = build_rows(result, table_a, table_b)

    borrow = [r for r in out_rows if r["kind"] == "borrow"]
    keep = [r for r in out_rows if r["kind"] == "keep"]
    used_indices = {int(r["index"]) for r in borrow}

    print(f"rows: {result['rows_total']} total, {result['rows_translated']} translated, "
          f"{result['rows_untranslated']} todo, {result['rows_keep']} keep")
    print(f"translation characters needing a slot: {len(result['translation_chars'])}")
    print(f"characters already in the tables      : {len(keep)}")
    print(f"characters needing a borrowed slot    : {len(result['new_chars'])}")
    print(f"freeable original glyphs (end state)  : {len(result['freeable']) + len(borrow)}")
    print(f"assigned borrow slots                 : {len(borrow)}")
    if result["unassigned"]:
        print(f"UNASSIGNED (no free slot)             : {len(result['unassigned'])}")
        print("   " + "".join(result["unassigned"][:60]))
    if result["conflicts"]:
        print(f"CONFLICTS                             : {len(result['conflicts'])}")
        for c in result["conflicts"][:10]:
            print("   ", c)
    if len(used_indices) != len(borrow):
        print("ERROR: duplicate slot index in allocation")
        return 1

    if args.dry_run:
        print("dry-run: nothing written")
        return 0

    args.out_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.out_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(out_rows)

    payload = {
        "generated_by": "tools/pm2/build_pm2_slot_allocation.py",
        "assume_todo_translated": args.assume_todo_translated,
        "capacity": len(table_a.chars),
        "counts": {
            "rows_total": result["rows_total"],
            "rows_translated": result["rows_translated"],
            "rows_untranslated": result["rows_untranslated"],
            "rows_keep": result["rows_keep"],
            "translation_chars": len(result["translation_chars"]),
            "required_japanese": len(result["required_japanese"]),
            "new_chars": len(result["new_chars"]),
            "assigned_borrow": len(borrow),
            "unassigned": len(result["unassigned"]),
        },
        "unassigned": result["unassigned"],
        "conflicts": result["conflicts"],
        # char -> SJIS byte string to encode the translation with.
        "codes": {
            r["char"]: r["sjis_code"] for r in out_rows if r["kind"] in ("keep", "borrow")
        },
        "rows": out_rows,
    }
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"wrote {args.out_csv}")
    print(f"wrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
