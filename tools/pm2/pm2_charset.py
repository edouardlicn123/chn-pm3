#!/usr/bin/env python3
"""Inspect and verify the two PM2 character tables embedded in PRIMA2.EXE.

Table A -> PM2FONT.BMP    (16x16 cells, 64 columns)
Table B -> PM2FONT3.BMP   (20x20 cells, 42 columns)

The tables are NULL terminated arrays of block pointers.  Each block contains
NUL terminated 2-byte Shift-JIS codes and is scanned linearly by the game.
Both tables contain the same 1,834 codes; the entry index is also the glyph
cell index (A: i%64 / i//64, B: i%42 / i//42).

Usage:
  python3 tools/pm2/pm2_charset.py summary
  python3 tools/pm2/pm2_charset.py check
  python3 tools/pm2/pm2_charset.py list --table A --limit 20
  python3 tools/pm2/pm2_charset.py lookup 前 戻 る
  python3 tools/pm2/pm2_charset.py export --format csv -o /tmp/pm2_charset.csv
  python3 tools/pm2/pm2_charset.py export --format json --table B
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import (  # noqa: E402
    CHARSET_A,
    CHARSET_B,
    CHARSET_SPECS,
    DEFAULT_EXE,
    PM2Error,
    PEImage,
    charset_composition,
    charset_stats,
    load_charset,
    load_charsets,
)

EXPECTED_COMPOSITION = {
    "kanji": 1588,
    "katakana": 84,
    "hiragana": 82,
    "fullwidth": 44,
    "greek": 17,
    "cyrillic": 6,
    "cjk_punct": 10,
    "symbol": 3,
}


def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="PRIMA2.EXE")


def open_image(args: argparse.Namespace) -> PEImage:
    return PEImage.from_path(args.exe)


def selected_tables(name: str) -> list[str]:
    return ["A", "B"] if name == "both" else [name.upper()]


def cell_coords(index: int) -> tuple[int, int, int, int]:
    """Cell coordinates of a table index in both atlases.

    Table A holds 64 characters per block, table B holds 42, so the block of
    a character differs between the two tables even though the sequence is
    identical.  The coordinates are therefore derived from the index.
    """
    ax = index % CHARSET_A.columns * CHARSET_A.cell_size
    ay = index // CHARSET_A.columns * CHARSET_A.cell_size
    bx = index % CHARSET_B.columns * CHARSET_B.cell_size
    by = index // CHARSET_B.columns * CHARSET_B.cell_size
    return ax, ay, bx, by


def entry_rows(tables: dict) -> list[dict]:
    rows = []
    for table in tables.values():
        for entry in table.entries:
            ax, ay, bx, by = cell_coords(entry.index)
            rows.append(
                {
                    "table": table.name,
                    "index": entry.index,
                    "block": entry.block,
                    "column": entry.column,
                    "char": entry.char,
                    "codepoint": f"U+{entry.codepoint:04X}",
                    "sjis": entry.sjis.hex(" ").upper(),
                    "a_x": ax,
                    "a_y": ay,
                    "b_x": bx,
                    "b_y": by,
                }
            )
    return rows


def cmd_summary(args: argparse.Namespace) -> int:
    image = open_image(args)
    tables = load_charsets(image)
    print(f"EXE: {image.path}")
    print(
        f"PE: {image.machine_name}, ImageBase 0x{image.image_base:x}, "
        f"entry 0x{image.entry_va:x}"
    )
    start, end = image.file_backed_range(".data")
    print(f".data file-backed: 0x{start:x}-0x{end:x} ({end - start:,} bytes)")
    for name in ("A", "B"):
        table = tables[name]
        stats = charset_stats(table)
        comp = stats["composition"]
        comp_text = ", ".join(f"{k} {v}" for k, v in comp.items() if v)
        print(
            f"Table {name}: {stats['block_count']} blocks, "
            f"{stats['entry_count']:,} entries, duplicates {stats['duplicate_count']}"
        )
        print(f"  pointer array raw {stats['pointer_array_raw']} / "
              f"VA {stats['pointer_array_va']}, "
              f"NULL at raw {stats['pointer_terminator_raw']}")
        print(f"  block sizes: {stats['block_sizes']}")
        print(f"  composition: {comp_text}")
        print(
            f"  cells: {table.spec.cell_size}x{table.spec.cell_size}, "
            f"{table.spec.columns} columns, -> {table.spec.bmp_name}"
        )
    a, b = tables["A"], tables["B"]
    print(f"A == B: {a.chars == b.chars}")
    print(f"hard capacity: {len(a.entries):,} unique codes (no empty slots)")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    image = open_image(args)
    tables = {
        name: load_charset(image, CHARSET_SPECS[name])
        for name in selected_tables(args.table)
    }
    rows = entry_rows(tables)
    if args.limit:
        rows = rows[: args.limit]
    if args.format == "json":
        json.dump(rows, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    elif args.format == "csv":
        writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]) if rows else [])
        writer.writeheader()
        writer.writerows(rows)
    else:
        print("table\tindex\tblock\tcolumn\tchar\tcodepoint\tsjis\ta_x\ta_y\tb_x\tb_y")
        for row in rows:
            print(
                f"{row['table']}\t{row['index']}\t{row['block']}\t{row['column']}\t"
                f"{row['char']}\t{row['codepoint']}\t{row['sjis']}\t"
                f"{row['a_x']}\t{row['a_y']}\t{row['b_x']}\t{row['b_y']}"
            )
    return 0


def cmd_lookup(args: argparse.Namespace) -> int:
    image = open_image(args)
    tables = {
        name: load_charset(image, CHARSET_SPECS[name])
        for name in selected_tables(args.table)
    }
    missing = []
    for text in args.chars:
        for char in text:
            found = False
            for name, table in tables.items():
                entry = table.entry_for_char(char)
                if entry is None:
                    continue
                found = True
                ax, ay = entry.coord(CHARSET_A)
                bx, by = entry.coord(CHARSET_B)
                print(
                    f"{char} U+{ord(char):04X} table {name}: index {entry.index}, "
                    f"block {entry.block}, column {entry.column}, "
                    f"SJIS {entry.sjis.hex(' ').upper()}, "
                    f"A=({ax},{ay}) B=({bx},{by})"
                )
            if not found:
                missing.append(char)
    for char in missing:
        print(f"{char} U+{ord(char):04X}: NOT IN TABLE", file=sys.stderr)
    return 1 if missing else 0


def cmd_export(args: argparse.Namespace) -> int:
    image = open_image(args)
    tables = {
        name: load_charset(image, CHARSET_SPECS[name])
        for name in selected_tables(args.table)
    }
    rows = entry_rows(tables)
    if args.output == "-":
        fh = sys.stdout
        close = False
    else:
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = path.open("w", newline="", encoding="utf-8")
        close = True
    try:
        if args.format == "json":
            json.dump(rows, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        else:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else [])
            writer.writeheader()
            writer.writerows(rows)
    finally:
        if close:
            fh.close()
    if args.output != "-":
        print(f"wrote {len(rows)} rows -> {args.output}")
    return 0


def run_check(image: PEImage) -> list[str]:
    failures: list[str] = []
    tables = load_charsets(image)

    def check(condition: bool, message: str) -> None:
        if not condition:
            failures.append(message)

    check(image.machine == 0x01A6, f"machine is 0x{image.machine:04x}, expected SH-4 0x01a6")
    check(image.image_base == 0x10000, f"ImageBase 0x{image.image_base:x}, expected 0x10000")
    check(image.entry_rva == 0xE20CC, f"entry RVA 0x{image.entry_rva:x}, expected 0xe20cc")
    start, end = image.file_backed_range(".data")
    check(
        (start, end) == (0xE3000, 0x145A00),
        f".data file-backed range 0x{start:x}-0x{end:x}, expected 0xe3000-0x145a00",
    )

    for name, expected_terminator, expected_sizes in (
        ("A", 0x136094, [64] * 28 + [42]),
        ("B", 0x136148, [42] * 43 + [28]),
    ):
        table = tables[name]
        check(len(table.entries) == 1834, f"table {name}: {len(table.entries)} entries != 1834")
        check(
            table.pointer_terminator_raw == expected_terminator,
            f"table {name}: NULL pointer at 0x{table.pointer_terminator_raw:x}, "
            f"expected 0x{expected_terminator:x}",
        )
        check(
            [block.count for block in table.blocks] == expected_sizes,
            f"table {name}: block sizes {[b.count for b in table.blocks]} != {expected_sizes}",
        )
        check(not table.duplicates(), f"table {name}: duplicate codes found")
        check(
            all(len(entry.sjis) == 2 for entry in table.entries),
            f"table {name}: non-double-byte entry",
        )
        check(
            charset_composition(table) == EXPECTED_COMPOSITION,
            f"table {name}: composition {charset_composition(table)} != {EXPECTED_COMPOSITION}",
        )

    check(tables["A"].chars == tables["B"].chars, "table A and B sequences differ")
    check(
        tables["A"].chars[0:4] == ("前", "に", "戻", "る"),
        f"table A does not start with 前に戻る: {tables['A'].chars[0:4]}",
    )
    last_a = tables["A"].entries[-1]
    last_b = tables["B"].entries[-1]
    check(last_a.coord(CHARSET_A) == (41 * 16, 28 * 16), "table A last cell coordinate wrong")
    check(last_b.coord(CHARSET_B) == (27 * 20, 43 * 20), "table B last cell coordinate wrong")
    check(
        tables["A"].blocks[0].raw_offset == 0x13615C,
        f"table A block 0 raw 0x{tables['A'].blocks[0].raw_offset:x}, expected 0x13615c",
    )
    check(
        tables["B"].blocks[0].raw_offset == 0x137024,
        f"table B block 0 raw 0x{tables['B'].blocks[0].raw_offset:x}, expected 0x137024",
    )
    return failures


def cmd_check(args: argparse.Namespace) -> int:
    image = open_image(args)
    failures = run_check(image)
    if failures:
        print(f"FAIL ({len(failures)} problem(s))", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1
    print("OK: table A/B are 1,834 entries each, identical, duplicate-free, and fully mapped.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect PM2 character tables A/B in PRIMA2.EXE.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    add_common(parser)
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("summary", help="show table layout and composition (default)")
    p.set_defaults(func=cmd_summary)

    p = sub.add_parser("list", help="list entries")
    p.add_argument("--table", choices=("A", "B", "both"), default="A")
    p.add_argument("--format", choices=("text", "csv", "json"), default="text")
    p.add_argument("--limit", type=int, default=0, help="limit rows (0 = all)")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("lookup", help="look up characters and print cell coordinates")
    p.add_argument("chars", nargs="+", help="characters or strings to look up")
    p.add_argument("--table", choices=("A", "B", "both"), default="both")
    p.set_defaults(func=cmd_lookup)

    p = sub.add_parser("export", help="export entries as CSV or JSON")
    p.add_argument("--table", choices=("A", "B", "both"), default="both")
    p.add_argument("--format", choices=("csv", "json"), default="csv")
    p.add_argument("-o", "--output", default="-", help="output path, - for stdout")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("check", help="assert all documented invariants")
    p.set_defaults(func=cmd_check)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args.func = cmd_summary
    try:
        return args.func(args)
    except (PM2Error, FileNotFoundError, UnicodeDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
