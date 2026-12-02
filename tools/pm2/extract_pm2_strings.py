#!/usr/bin/env python3
"""Extract PM2 Shift-JIS strings from PRIMA2.EXE .data.

The default P0-8 rule is:

  * take the file-backed part of .data (raw 0xE3000..0x145A00),
  * split on NUL bytes,
  * keep runs of length >= 4 whose bytes form a complete, control-free
    Shift-JIS sequence (ASCII and half-width katakana allowed),
  * decode with Python's strict shift_jis codec.

Expected default totals for the Japanese EXE:

  8,682 candidates / 8,680 decoded (2 binary false positives)
  353,060 candidate bytes / 353,046 decoded bytes
  1,935 distinct characters, of which 1,834 are in character table A/B
  8,674 candidates start at a 4-byte aligned offset

Outputs are opt-in; the tool does not write into data/ unless asked.

Usage:
  python3 tools/pm2/extract_pm2_strings.py
  python3 tools/pm2/extract_pm2_strings.py --stats-json /tmp/pm2_string_stats.json
  python3 tools/pm2/extract_pm2_strings.py --jsonl /tmp/pm2_text.jsonl
  python3 tools/pm2/extract_pm2_strings.py --sqlite /tmp/pm2.sqlite3 --replace
  python3 tools/pm2/extract_pm2_strings.py --sqlite data/text/pm2_text.sqlite3 --replace
  python3 tools/pm2/extract_pm2_strings.py --sweep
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
    PM2Error,
    PEImage,
    extract_strings,
    load_charset,
    string_stats,
)

TABLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS {table} (
    seq            INTEGER PRIMARY KEY,
    raw_offset     INTEGER NOT NULL,
    raw_len        INTEGER NOT NULL,
    end_offset     INTEGER NOT NULL,
    sjis_hex       TEXT    NOT NULL,
    text           TEXT,
    decode_ok      INTEGER NOT NULL,
    start_aligned  INTEGER NOT NULL,
    placeholders   TEXT    NOT NULL DEFAULT '[]',
    zh_hant        TEXT,
    zh_hans        TEXT,
    status         TEXT    NOT NULL DEFAULT 'todo'
)
"""

IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="PRIMA2.EXE")
    parser.add_argument(
        "--min-len", type=int, default=4, help="minimum byte length (default 4)"
    )
    parser.add_argument("--section", default=".data", help="PE section (default .data)")
    parser.add_argument(
        "--exclude-ascii", action="store_true", help="reject runs containing ASCII"
    )
    parser.add_argument(
        "--exclude-halfwidth",
        action="store_true",
        help="reject runs containing half-width katakana",
    )


def make_records(args: argparse.Namespace, image: PEImage):
    return extract_strings(
        image,
        min_len=args.min_len,
        section=args.section,
        allow_ascii=not args.exclude_ascii,
        allow_halfwidth=not args.exclude_halfwidth,
    )


def write_jsonl(path: Path, records) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for record in records:
            row = {
                "seq": record.seq,
                "raw_offset": record.raw_offset,
                "raw_offset_hex": f"0x{record.raw_offset:06x}",
                "raw_len": record.raw_len,
                "end_offset": record.end_offset,
                "sjis_hex": record.sjis_hex,
                "text": record.text,
                "decode_ok": record.decode_ok,
                "decode_error": record.decode_error,
                "start_aligned": record.start_aligned,
                "placeholders": list(record.placeholders),
            }
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_stats(path: Path, stats: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def write_sqlite(path: Path, table: str, records, *, replace: bool) -> None:
    if not IDENT_RE.match(table):
        raise PM2Error(f"invalid SQLite table name: {table!r}")
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.execute(TABLE_SCHEMA.format(table=table))
        existing = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        if existing and not replace:
            raise PM2Error(
                f"{path}: table {table} already has {existing} rows; "
                f"pass --replace to rewrite them"
            )
        with conn:
            if replace:
                conn.execute(f"DELETE FROM {table}")
            conn.executemany(
                f"""
                INSERT OR REPLACE INTO {table}
                    (seq, raw_offset, raw_len, end_offset, sjis_hex, text,
                     decode_ok, start_aligned, placeholders)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        record.seq,
                        record.raw_offset,
                        record.raw_len,
                        record.end_offset,
                        record.sjis_hex,
                        record.text,
                        1 if record.decode_ok else 0,
                        1 if record.start_aligned else 0,
                        json.dumps(list(record.placeholders), ensure_ascii=False),
                    )
                    for record in records
                ],
            )
    finally:
        conn.close()


def print_summary(stats: dict) -> None:
    print(f"min_len={stats['min_len']}")
    if stats["data_raw_range"]:
        print(
            f".data raw {stats['data_raw_range'][0]}-{stats['data_raw_range'][1]}"
        )
    print(
        f"candidates: {stats['candidate_count']:,} "
        f"({stats['candidate_bytes']:,} bytes)"
    )
    print(
        f"decoded:    {stats['decoded_count']:,} "
        f"({stats['decoded_bytes']:,} bytes), "
        f"decode errors: {stats['decode_error_count']}"
    )
    print(
        f"aligned:    {stats['aligned_start_count']:,} "
        f"({stats['aligned_ratio'] * 100:.2f}% start at offset % 4 == 0)"
    )
    print(
        f"characters: {stats['unique_chars']:,} distinct; "
        f"{stats['non_charset_unique_chars']} outside character table"
    )
    print(f"placeholders: {stats['placeholder_total']:,} total")
    for placeholder, count in list(stats["placeholder_counts"].items())[:12]:
        print(f"  {placeholder:>7} {count:,}")
    if stats["non_charset_top"]:
        preview = " ".join(
            f"{item['char']}({item['codepoint']})"
            for item in stats["non_charset_top"][:15]
        )
        print(f"outside table (top): {preview}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract PM2 Shift-JIS strings from PRIMA2.EXE.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    add_common(parser)
    parser.add_argument("--jsonl", type=Path, help="write one JSON object per string")
    parser.add_argument("--stats-json", type=Path, help="write statistics as JSON")
    parser.add_argument("--sqlite", type=Path, help="write/update PM2 SQLite table")
    parser.add_argument(
        "--table", default="pm2_units", help="SQLite table name (default pm2_units)"
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="delete existing rows in the target SQLite table first",
    )
    parser.add_argument(
        "--sweep",
        action="store_true",
        help="also print stats for min-len 3/4/5",
    )
    parser.add_argument(
        "--limit", type=int, default=0, help="write only the first N JSONL records"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        image = PEImage.from_path(args.exe)
        charset = load_charset(image, "A")
        records = make_records(args, image)
        stats = string_stats(
            records,
            charset=charset,
            min_len=args.min_len,
            data_range=image.file_backed_range(args.section),
        )
        stats["exe"] = str(args.exe)
        stats["section"] = args.section
        stats["allow_ascii"] = not args.exclude_ascii
        stats["allow_halfwidth"] = not args.exclude_halfwidth

        if args.sweep:
            print("min_len  candidates  bytes    decoded  decode_err  uniq")
            for min_len in (3, 4, 5):
                sweep_args = argparse.Namespace(**vars(args))
                sweep_args.min_len = min_len
                sweep_records = make_records(sweep_args, image)
                s = string_stats(
                    sweep_records,
                    charset=charset,
                    min_len=min_len,
                    data_range=image.file_backed_range(args.section),
                )
                print(
                    f"{min_len:>7}  {s['candidate_count']:>10,}  "
                    f"{s['candidate_bytes']:>7,}  {s['decoded_count']:>7,}  "
                    f"{s['decode_error_count']:>10}  {s['unique_chars']:>4,}"
                )
            print()

        print_summary(stats)

        records_to_write = records[: args.limit] if args.limit else records
        if args.jsonl:
            write_jsonl(args.jsonl, records_to_write)
            print(f"wrote {len(records_to_write):,} records -> {args.jsonl}")
        if args.stats_json:
            write_stats(args.stats_json, stats)
            print(f"wrote stats -> {args.stats_json}")
        if args.sqlite:
            write_sqlite(args.sqlite, args.table, records, replace=args.replace)
            print(f"wrote {len(records):,} rows -> {args.sqlite}:{args.table}")
        return 0
    except (PM2Error, OSError, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
