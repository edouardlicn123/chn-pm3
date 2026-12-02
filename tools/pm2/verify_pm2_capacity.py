#!/usr/bin/env python3
"""P0-10 capacity gate: compare required characters with the 1,834-slot cap.

The PM2 character tables have exactly 1,834 reachable codes and no empty
slots.  A Chinese translation therefore passes only if the union of:

  * distinct table-bound characters used by the translation,
  * original Japanese characters that must remain (untranslated text / baked
    images / menus), and
  * other table-bound characters (full-width punctuation, symbols, kana ...)

fits in 1,834 slots.  ASCII and half-width katakana use the single-byte
renderer and are excluded from the table requirement by default.

Usage:
  python3 tools/pm2/verify_pm2_capacity.py --text translation.txt
  python3 tools/pm2/verify_pm2_capacity.py --chars "公主" --keep-chars "樣"
  python3 tools/pm2/verify_pm2_capacity.py --jsonl trans.jsonl --field zh_hant
  python3 tools/pm2/verify_pm2_capacity.py \
      --sqlite data/text/pm2_text.sqlite3 \
      --sqlite-table pm2_translation --sqlite-column zh_hant
  python3 tools/pm2/verify_pm2_capacity.py --text zh.txt --list-missing \
      --json-out /tmp/pm2_capacity.json

Exit codes: 0 = PASS, 1 = FAIL (over capacity), 2 = usage/input error.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import (  # noqa: E402
    DEFAULT_EXE,
    PM2Error,
    PEImage,
    classify_char,
    is_ascii,
    is_halfwidth_kana,
    is_han,
    load_charset,
)

IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
CAPACITY = 1834
CATEGORY_ORDER = (
    "han",
    "kana",
    "fullwidth",
    "symbol",
    "ascii",
    "halfwidth",
)


def category(char: str) -> str:
    if is_han(char):
        return "han"
    if is_ascii(char):
        return "ascii"
    if is_halfwidth_kana(char):
        return "halfwidth"
    klass = classify_char(char)
    if klass in ("hiragana", "katakana", "cyrillic", "greek"):
        return "kana"
    if klass in ("fullwidth", "cjk_punct"):
        return "fullwidth"
    return "symbol"


def ignorable(char: str) -> bool:
    # U+3000 IDEOGRAPHIC SPACE is a real table glyph (the single blank cell),
    # so only ASCII whitespace / controls are ignored for capacity purposes.
    return ord(char) < 0x20 or ord(char) == 0x7F or char in " \t\r\n"


def table_bound(
    char: str, *, include_ascii: bool, include_halfwidth: bool
) -> bool:
    if ignorable(char):
        return False
    if is_ascii(char):
        return include_ascii
    if is_halfwidth_kana(char):
        return include_halfwidth
    return True


def read_text_sources(
    paths: list[Path], *, encoding: str = "utf-8-sig"
) -> list[tuple[str, str]]:
    sources = []
    for path in paths:
        sources.append((str(path), path.read_text(encoding=encoding)))
    return sources


def _coerce_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "".join(_coerce_text(item) for item in value)
    if isinstance(value, dict):
        return "".join(_coerce_text(item) for item in value.values())
    return str(value)


def read_jsonl_sources(
    paths: list[Path], fields: list[str]
) -> list[tuple[str, str]]:
    sources = []
    for path in paths:
        parts = []
        with path.open("r", encoding="utf-8") as fh:
            for line_no, line in enumerate(fh, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise PM2Error(f"{path}:{line_no}: invalid JSON: {exc}") from exc
                for field in fields:
                    parts.append(_coerce_text(row.get(field)))
        sources.append((f"{path}[{','.join(fields)}]", "".join(parts)))
    return sources


def read_sqlite_sources(
    path: Path,
    table: str,
    columns: list[str],
    *,
    where: str | None = None,
) -> list[tuple[str, str]]:
    if not IDENT_RE.match(table):
        raise PM2Error(f"invalid SQLite table name: {table!r}")
    for column in columns:
        if not IDENT_RE.match(column):
            raise PM2Error(f"invalid SQLite column name: {column!r}")
    if not path.exists():
        raise PM2Error(f"SQLite database not found: {path}")
    uri = f"file:{quote(str(path.resolve()))}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        sql = f"SELECT {', '.join(columns)} FROM {table}"
        if where:
            sql += f" WHERE {where}"
        try:
            rows = conn.execute(sql).fetchall()
        except sqlite3.Error as exc:
            raise PM2Error(f"{path}:{table}: {exc}") from exc
    finally:
        conn.close()
    text = "".join(_coerce_text(value) for row in rows for value in row)
    return [(f"{path}:{table}[{','.join(columns)}]", text)]


def analyze_capacity(
    texts: list[tuple[str, str]],
    *,
    charset_chars: set[str],
    keep_texts: list[tuple[str, str]] | None = None,
    include_ascii: bool = False,
    include_halfwidth: bool = False,
    capacity: int = CAPACITY,
) -> dict:
    keep_texts = keep_texts or []
    translation_chars: Counter[str] = Counter()
    for _, text in texts:
        translation_chars.update(text)
    keep_chars: Counter[str] = Counter()
    for _, text in keep_texts:
        keep_chars.update(text)

    all_chars = set(translation_chars) | set(keep_chars)
    required = {
        char
        for char in all_chars
        if table_bound(
            char,
            include_ascii=include_ascii,
            include_halfwidth=include_halfwidth,
        )
    }
    outside = required - charset_chars
    inside = required & charset_chars

    def category_counts(counter: Counter[str]) -> dict[str, int]:
        counts = Counter(category(char) for char in counter if not ignorable(char))
        return {name: counts.get(name, 0) for name in CATEGORY_ORDER}

    required_counts = category_counts(Counter(required))
    translation_categories = category_counts(translation_chars)
    keep_categories = category_counts(keep_chars)
    all_counts = Counter()
    for char in required:
        all_counts[char] = translation_chars.get(char, 0) + keep_chars.get(char, 0)

    headroom = capacity - len(required)
    verdict = "PASS" if headroom >= 0 else "FAIL"
    return {
        "capacity": capacity,
        "verdict": verdict,
        "headroom": headroom,
        "required_table_chars": len(required),
        "required_han": required_counts["han"],
        "required_non_han": len(required) - required_counts["han"],
        "required_category_counts": required_counts,
        "translation_unique_total": len(
            [c for c in translation_chars if not ignorable(c)]
        ),
        "translation_category_counts": translation_categories,
        "keep_unique_total": len([c for c in keep_chars if not ignorable(c)]),
        "keep_category_counts": keep_categories,
        "already_in_charset": len(inside),
        "outside_charset": len(outside),
        "new_slots_needed": len(outside),
        "outside_chars_top": [
            {
                "char": char,
                "codepoint": f"U+{ord(char):04X}",
                "count": count,
                "category": category(char),
            }
            for char, count in sorted(
                ((c, all_counts[c]) for c in outside),
                key=lambda kv: (-kv[1], ord(kv[0])),
            )
        ],
        "inside_chars": sorted(inside, key=ord),
        "sources": [name for name, _ in texts],
        "keep_sources": [name for name, _ in keep_texts],
        "include_ascii": include_ascii,
        "include_halfwidth": include_halfwidth,
    }


def print_report(report: dict, *, list_missing: bool) -> None:
    print(f"capacity: {report['capacity']:,}")
    print(f"required table-bound characters: {report['required_table_chars']:,}")
    print(
        f"  Han {report['required_han']:,}, "
        f"non-Han {report['required_non_han']:,}"
    )
    counts = report["required_category_counts"]
    print(
        "  categories: "
        + ", ".join(f"{name} {counts[name]}" for name in CATEGORY_ORDER if counts[name])
    )
    print(
        f"translation: {report['translation_unique_total']:,} distinct; "
        f"keep: {report['keep_unique_total']:,} distinct"
    )
    print(
        f"already in charset: {report['already_in_charset']:,}; "
        f"outside charset: {report['outside_charset']:,}"
    )
    print(f"headroom: {report['headroom']:,}")
    print(f"VERDICT: {report['verdict']}")
    if list_missing and report["outside_chars_top"]:
        print("characters outside the 1,834-entry table:")
        for item in report["outside_chars_top"]:
            print(
                f"  {item['char']} {item['codepoint']} "
                f"{item['category']:<10} {item['count']:,}"
            )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="PM2 P0-10 capacity gate (1,834 character hard limit).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--exe", type=Path, default=DEFAULT_EXE, help="PRIMA2.EXE for charset"
    )
    parser.add_argument(
        "text", nargs="*", type=Path, help="UTF-8 plain-text translation files"
    )
    parser.add_argument(
        "--text",
        action="append",
        default=[],
        dest="text_option",
        type=Path,
        help="UTF-8 plain-text translation file (repeatable)",
    )
    parser.add_argument("--chars", help="translation text supplied directly")
    parser.add_argument(
        "--jsonl", type=Path, action="append", default=[], help="translation JSONL"
    )
    parser.add_argument(
        "--field",
        action="append",
        default=[],
        help="JSONL field(s), default zh_hant and zh_hans",
    )
    parser.add_argument("--sqlite", type=Path, help="translation SQLite database")
    parser.add_argument("--sqlite-table", default="pm2_translation")
    parser.add_argument(
        "--sqlite-column",
        action="append",
        default=[],
        help="SQLite text column(s), default zh_hant and zh_hans",
    )
    parser.add_argument("--sqlite-where", help="optional read-only WHERE clause")
    parser.add_argument(
        "--keep-chars",
        default="",
        help="original characters that must remain available",
    )
    parser.add_argument(
        "--keep-text",
        type=Path,
        action="append",
        default=[],
        help="UTF-8 text containing characters that must remain available",
    )
    parser.add_argument(
        "--include-ascii",
        action="store_true",
        help="count printable ASCII as consuming table slots",
    )
    parser.add_argument(
        "--include-halfwidth",
        action="store_true",
        help="count half-width katakana as consuming table slots",
    )
    parser.add_argument(
        "--list-missing", action="store_true", help="print characters outside the table"
    )
    parser.add_argument("--json-out", type=Path, help="write full report as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        sources: list[tuple[str, str]] = []
        if args.chars:
            sources.append(("<--chars>", args.chars))
        text_paths = list(args.text) + list(args.text_option)
        sources += read_text_sources(text_paths)
        jsonl_fields = args.field or ["zh_hant", "zh_hans"]
        if args.jsonl:
            sources += read_jsonl_sources(args.jsonl, jsonl_fields)
        sqlite_columns = args.sqlite_column or ["zh_hant", "zh_hans"]
        if args.sqlite:
            sources += read_sqlite_sources(
                args.sqlite,
                args.sqlite_table,
                sqlite_columns,
                where=args.sqlite_where,
            )
        if not sources:
            raise PM2Error(
                "no translation input; use --chars, --text, --jsonl, or --sqlite"
            )
        if not any(text.strip() for _, text in sources):
            raise PM2Error("translation input is empty")

        keep_sources = read_text_sources(args.keep_text) if args.keep_text else []
        if args.keep_chars:
            keep_sources.append(("<--keep-chars>", args.keep_chars))

        exe = PEImage.from_path(args.exe)
        charset = load_charset(exe, "A")
        report = analyze_capacity(
            sources,
            charset_chars=set(charset.chars),
            keep_texts=keep_sources,
            include_ascii=args.include_ascii,
            include_halfwidth=args.include_halfwidth,
        )
        report["exe"] = str(args.exe)
        print_report(report, list_missing=args.list_missing)

        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"wrote report -> {args.json_out}")
        return 0 if report["verdict"] == "PASS" else 1
    except (PM2Error, OSError, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
