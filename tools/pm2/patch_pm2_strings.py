#!/usr/bin/env python3
"""Phase 4: write the Chinese translation back into PRIMA2.EXE.

PM2 stores its text as plain NUL terminated Shift-JIS strings inside the
.data section of PRIMA2.EXE (devdocs/005 §3.1).  There is no relocation table
for the strings, so a translation must not move any string:

  * equal or shorter  -> write the new bytes, a NUL terminator and fill the
                         rest of the original field with 0x20 spaces;
  * longer            -> the surplus may eat into the NUL gap that follows
                         the string (the gap belongs to the string's tail, so
                         no other string moves), up to --max-extension bytes.

Every character of the translation is encoded with the code it will be
displayed with: a character that already exists in the EXE character table
keeps its own code, a character that does not exist borrows the code of the
slot assigned to it by build_pm2_slot_allocation.py.  The character tables in
the EXE are never touched.

Usage:
  python3 tools/pm2/patch_pm2_strings.py --dry-run
  python3 tools/pm2/patch_pm2_strings.py --out out/pm2/PRIMA2.EXE

The tool only writes a new file; the disc image is never modified.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import (  # noqa: E402
    DEFAULT_EXE,
    PEImage,
    encode_sjis,
    extract_strings,
    is_ascii,
    is_halfwidth_kana,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = PROJECT_ROOT / "data/text/pm2_text.sqlite3"
DEFAULT_TABLE = "pm2_translation"
DEFAULT_ALLOCATION = PROJECT_ROOT / "data/text/pm2_slot_allocation.csv"
DEFAULT_OUT = PROJECT_ROOT / "out/pm2/PRIMA2.EXE"

PLACEHOLDER_RE = re.compile(r"%[-+ #0-9.]*[sdicuoxXfFeEgGp%]")


def load_codes(allocation: Path) -> dict[str, bytes]:
    """char -> SJIS code, for every character that has a table slot."""
    import csv

    codes: dict[str, bytes] = {}
    if not allocation.exists():
        return codes
    with allocation.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            code = row.get("sjis_code")
            char = row.get("char")
            if not code or not char:
                continue
            codes[char] = bytes.fromhex(code)
    return codes


def encode_translation(text: str, codes: dict[str, bytes]) -> tuple[bytes | None, str]:
    """Encode a translation into the codes the game will look up."""
    out = bytearray()
    for char in text:
        if is_ascii(char):
            out.append(ord(char))
            continue
        if is_halfwidth_kana(char):
            out += encode_sjis(char)
            continue
        code = codes.get(char)
        if code is None:
            return None, f"character {char!r} has no code slot"
        out += code
    return bytes(out), ""


def placeholders(text: str) -> list[str]:
    return PLACEHOLDER_RE.findall(text)


def load_rows(db: Path, table: str, units_table: str) -> list[dict]:
    """Translated rows with the byte layout taken from the unit table."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            f"SELECT t.seq AS seq, t.raw_offset AS raw_offset, "
            f"       u.raw_len AS raw_len, t.text_ja AS text_ja, "
            f"       t.zh_hant AS zh_hant, t.placeholders AS placeholders "
            f"FROM {table} t JOIN {units_table} u ON u.seq = t.seq "
            f"WHERE t.zh_hant IS NOT NULL AND t.zh_hant <> '' "
            f"ORDER BY t.seq"
        ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def gap_after(data: bytes, offset: int, length: int, limit: int) -> int:
    """Number of NUL bytes that follow the string and stay inside the field."""
    pos = offset + length + 1
    gap = 0
    while pos + gap < limit and data[pos + gap] == 0:
        gap += 1
    return gap


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--exe", type=Path, default=DEFAULT_EXE)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--table", default=DEFAULT_TABLE)
    ap.add_argument("--units-table", default="pm2_units")
    ap.add_argument("--allocation", type=Path, default=DEFAULT_ALLOCATION)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--max-extension", type=int, default=3,
                    help="how many bytes a string may grow into its NUL gap")
    ap.add_argument("--no-extension", action="store_true",
                    help="only write translations that fit into the original field")
    ap.add_argument("--pad", type=int, default=0x20, choices=[0x00, 0x20],
                    help="fill byte for the rest of the original field "
                         "(0x20 = spaces, 0x00 = keep the original NUL run)")
    ap.add_argument("--report", type=Path, default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    image = PEImage.from_path(args.exe)
    data = bytearray(Path(args.exe).read_bytes())
    section = image.section(".data")
    limit = section.raw_offset + section.raw_size

    codes = load_codes(args.allocation)
    rows = load_rows(args.db, args.table, args.units_table)

    applied = 0
    extended = 0
    skipped: list[dict] = []
    changed_ranges: list[tuple[int, int]] = []
    written_bytes = 0
    expected: list[tuple[int, bytes, str]] = []

    for row in rows:
        seq = row["seq"]
        offset = int(row["raw_offset"])
        length = int(row["raw_len"])
        zh = row["zh_hant"]

        want = placeholders(zh)
        have = placeholders(row["text_ja"] or "")
        if sorted(want) != sorted(have):
            skipped.append({"seq": seq, "reason": "placeholder mismatch",
                            "ja": row["text_ja"], "zh": zh})
            continue

        encoded, error = encode_translation(zh, codes)
        if encoded is None:
            skipped.append({"seq": seq, "reason": error, "zh": zh})
            continue

        # The field of the string is raw_len bytes plus its NUL terminator.
        # Writing must never change the field size, otherwise every string
        # behind it would move.
        gap = gap_after(data, offset, length, limit)
        if len(encoded) + 1 <= length:
            # new bytes + NUL + padding, the field keeps its original size.
            pad = bytes([args.pad]) * (length - len(encoded) - 1)
            field = encoded + b"\x00" + pad
            assert len(field) == length
            data[offset:offset + length] = field
            changed_ranges.append((offset, offset + length))
            written_bytes += length
            expected.append((offset, encoded, zh))
            applied += 1
            continue

        surplus = len(encoded) + 1 - length
        if args.no_extension or surplus > args.max_extension:
            skipped.append({"seq": seq, "reason": "too long",
                            "need": len(encoded) + 1, "have": length, "zh": zh})
            continue
        if gap < surplus:
            skipped.append({"seq": seq, "reason": "no room",
                            "need": len(encoded) + 1, "have": length + gap,
                            "zh": zh})
            continue
        # The surplus eats into the NUL gap; the string itself keeps its slot.
        data[offset:offset + len(encoded)] = encoded
        data[offset + len(encoded)] = 0
        changed_ranges.append((offset, offset + len(encoded) + 1))
        written_bytes += len(encoded) + 1
        expected.append((offset, encoded, zh))
        applied += 1
        extended += 1

    # Verify: read the patched bytes back and compare them with the intended
    # encoding.  The bytes cannot be compared with the Chinese text: a
    # borrowed slot decodes back to the original character.
    patched = bytes(data)
    mismatched = [
        {"offset": offset}
        for offset, encoded, zh in expected
        if patched[offset:offset + len(encoded)] != encoded
    ]
    before = len(extract_strings(image, min_len=4))
    after = len(extract_strings(PEImage.from_bytes(patched), min_len=4))

    report = {
        "exe": str(args.exe),
        "out": str(args.out),
        "pad": args.pad,
        "note": "strings_after counts the space padded fields as separate "
                "strings; the game itself stops at the NUL terminator",
        "rows_total": len(rows),
        "applied": applied,
        "extended": extended,
        "skipped": len(skipped),
        "mismatched": len(mismatched),
        "mismatched_detail": mismatched[:50],
        "strings_before": before,
        "strings_after": after,
        "written_bytes": written_bytes,
        "file_size_before": len(data),
        "changed_ranges": len(changed_ranges),
        "skipped_detail": skipped[:200],
    }

    if args.dry_run:
        print(f"dry-run: {applied} applied ({extended} extended), {len(skipped)} skipped")
        for item in skipped[:10]:
            print("  ", item)
        return 0

    if mismatched:
        print(f"ERROR: {len(mismatched)} rows did not read back correctly")
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(patched)
    report_path = args.report or args.out.with_suffix(".patch-report.json")
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"applied {applied} ({extended} extended), skipped {len(skipped)}; "
        f"wrote {args.out}"
    )
    print(f"wrote {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
