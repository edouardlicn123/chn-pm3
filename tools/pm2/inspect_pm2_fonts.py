#!/usr/bin/env python3
"""Inspect PM2FONT.BMP / PM2FONT3.BMP and verify the glyph atlas layout.

Table A -> PM2FONT.BMP : 1024x512, 4bpp, 16x16 cells, 64 columns
Table B -> PM2FONT3.BMP: 1024x1024, 4bpp, 20x20 cells, 42 columns

The tool can read extracted BMPs (--font-dir / --font-a / --font-b) or pull
them directly from the CUE/BIN image through data/file_manifest.csv
(--disc-dir).  PNG export uses only the standard library.

Usage:
  python3 tools/pm2/inspect_pm2_fonts.py
  python3 tools/pm2/inspect_pm2_fonts.py --font-dir /tmp/pm2pat/PATTERN
  python3 tools/pm2/inspect_pm2_fonts.py --disc-dir reference/dc-game --export-atlas /tmp/pm2fonts
  python3 tools/pm2/inspect_pm2_fonts.py --export-chars 前戻  --glyph-dir /tmp/pm2glyphs
  python3 tools/pm2/inspect_pm2_fonts.py --json-out /tmp/pm2_fonts.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import (  # noqa: E402
    CHARSET_A,
    CHARSET_B,
    DEFAULT_DISC_DIR,
    DEFAULT_EXE,
    DEFAULT_MANIFEST,
    BmpImage,
    CharsetTable,
    PM2Error,
    PEImage,
    load_charset,
    load_font_image,
    write_glyph_png,
    write_image_gray_png,
)

EXPECTED = {
    "A": {
        "width": 1024,
        "height": 512,
        "cell": 16,
        "columns": 64,
        "used_rows": 29,
        "reserved_rows": 29,
        "right_padding": 0,
        "last_block_chars": 42,
    },
    "B": {
        "width": 1024,
        "height": 1024,
        "cell": 20,
        "columns": 42,
        "used_rows": 44,
        "reserved_rows": 46,
        "right_padding": 184,
        "last_block_chars": 28,
    },
}


def blank_glyph_chars(bmp: BmpImage, table: CharsetTable) -> list[str]:
    blank = []
    size = table.spec.cell_size
    for entry in table.entries:
        x0, y0 = entry.coord(table.spec)
        if not any(
            bmp.pixel_index(x0 + dx, y0 + dy)
            for dy in range(size)
            for dx in range(size)
        ):
            blank.append(entry.char)
    return blank


def analyze(
    name: str, bmp: BmpImage, source: str, table: CharsetTable
) -> tuple[dict, list[str]]:
    expected = EXPECTED[name]
    failures: list[str] = []
    spec = table.spec

    def check(condition: bool, message: str) -> None:
        if not condition:
            failures.append(f"{name}: {message}")

    check(bmp.width == expected["width"], f"width {bmp.width} != {expected['width']}")
    check(bmp.height == expected["height"], f"height {bmp.height} != {expected['height']}")
    check(bmp.bpp == 4, f"bpp {bmp.bpp} != 4")
    check(bmp.compression == 0, f"compression {bmp.compression} != BI_RGB")
    check(bmp.palette and bmp.is_grayscale, "palette is not grayscale")
    # PM2FONT3.BMP declares 15 entries (indices 1..5 are duplicate white); the
    # game never uses the missing index.  Accept 15 or 16 and report the detail.
    check(
        bmp.colors in (15, 16),
        f"palette has {bmp.colors} entries, expected 15 or 16",
    )
    check(spec.cell_size == expected["cell"], "table cell size mismatch")
    check(spec.columns == expected["columns"], "table column count mismatch")
    check(
        bmp.width >= spec.columns * spec.cell_size,
        "width is smaller than the used column area",
    )
    right_padding = bmp.width - spec.columns * spec.cell_size
    check(
        right_padding == expected["right_padding"],
        f"right padding {right_padding} px != {expected['right_padding']}",
    )

    grid_rows = bmp.height // spec.cell_size
    required_rows = (len(table.entries) + spec.columns - 1) // spec.columns
    check(
        required_rows == expected["used_rows"],
        f"table needs {required_rows} rows, expected {expected['used_rows']}",
    )
    check(grid_rows >= expected["reserved_rows"], f"only {grid_rows} rows available")
    check(
        expected["reserved_rows"] >= required_rows,
        "reserved row count is smaller than required rows",
    )
    last_block = table.blocks[-1]
    check(
        last_block.count == expected["last_block_chars"],
        f"last block has {last_block.count} chars, "
        f"expected {expected['last_block_chars']}",
    )

    max_x = max(entry.column for entry in table.entries) * spec.cell_size
    max_y = max(entry.block for entry in table.entries) * spec.cell_size
    check(
        max_x + spec.cell_size <= bmp.width,
        f"last used cell ends at x={max_x + spec.cell_size}, width={bmp.width}",
    )
    check(
        max_y + spec.cell_size <= bmp.height,
        f"last used cell ends at y={max_y + spec.cell_size}, height={bmp.height}",
    )

    blank = blank_glyph_chars(bmp, table)
    distinct_grays = len({r for r, _g, _b in bmp.palette})
    summary = {
        "table": name,
        "source": source,
        "width": bmp.width,
        "height": bmp.height,
        "bpp": bmp.bpp,
        "compression": bmp.compression,
        "colors": bmp.colors,
        "distinct_grays": distinct_grays,
        "grayscale": bmp.is_grayscale,
        "cell_size": spec.cell_size,
        "columns": spec.columns,
        "grid_rows": grid_rows,
        "used_rows": required_rows,
        "reserved_rows": expected["reserved_rows"],
        "used_cells": len(table.entries),
        "last_block_chars": last_block.count,
        "unused_right_px": right_padding,
        "unused_bottom_px": bmp.height - expected["reserved_rows"] * spec.cell_size,
        "table_unused_bottom_px": bmp.height - required_rows * spec.cell_size,
        "blank_glyph_count": len(blank),
        "blank_glyph_chars": blank,
        "bmp": spec.bmp_name,
    }
    return summary, failures


def export_atlases(
    out_dir: Path,
    image_a: BmpImage,
    image_b: BmpImage,
    *,
    scale: int,
) -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, bmp in (("PM2FONT", image_a), ("PM2FONT3", image_b)):
        path = out_dir / f"{name}_atlas.png"
        write_image_gray_png(bmp, path, scale=scale)
        paths.append(str(path))
    return paths


def export_char_glyphs(
    chars: str,
    out_dir: Path,
    image_a: BmpImage,
    image_b: BmpImage,
    table: CharsetTable,
    *,
    scale: int,
) -> tuple[list[str], list[str]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    missing: list[str] = []
    seen: set[str] = set()
    for char in chars:
        if char in seen or char.isspace():
            continue
        seen.add(char)
        entry = table.entry_for_char(char)
        if entry is None:
            missing.append(char)
            continue
        for name, bmp in (("A", image_a), ("B", image_b)):
            spec = CHARSET_A if name == "A" else CHARSET_B
            x, y = entry.coord(spec)
            path = out_dir / f"U+{ord(char):04X}_{name}{spec.cell_size}.png"
            write_glyph_png(bmp, x, y, spec.cell_size, path, scale=scale)
            written.append(str(path))
    return written, missing


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect and verify PM2 bitmap font atlases.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="PRIMA2.EXE")
    parser.add_argument("--font-a", type=Path, help="explicit PM2FONT.BMP")
    parser.add_argument("--font-b", type=Path, help="explicit PM2FONT3.BMP")
    parser.add_argument("--font-dir", type=Path, help="directory with PM2FONT*.BMP")
    parser.add_argument(
        "--disc-dir",
        type=Path,
        help=f"disc directory (default: {DEFAULT_DISC_DIR} when nothing else exists)",
    )
    parser.add_argument(
        "--manifest", type=Path, default=DEFAULT_MANIFEST, help="file manifest CSV"
    )
    parser.add_argument("--export-atlas", type=Path, help="write full atlases as PNG")
    parser.add_argument(
        "--atlas-scale", type=int, default=1, help="atlas PNG scale (default 1)"
    )
    parser.add_argument("--export-chars", help="characters whose glyphs to export")
    parser.add_argument("--glyph-dir", type=Path, help="output dir for glyph PNGs")
    parser.add_argument("--glyph-scale", type=int, default=4, help="glyph PNG scale")
    parser.add_argument("--json-out", type=Path, help="write a JSON report")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        exe = PEImage.from_path(args.exe)
        table_a = load_charset(exe, "A")
        table_b = load_charset(exe, "B")
        image_a, source_a = load_font_image(
            special="PM2FONT.BMP",
            explicit_path=args.font_a,
            font_dir=args.font_dir,
            disc_dir=args.disc_dir,
            manifest_path=args.manifest,
        )
        image_b, source_b = load_font_image(
            special="PM2FONT3.BMP",
            explicit_path=args.font_b,
            font_dir=args.font_dir,
            disc_dir=args.disc_dir,
            manifest_path=args.manifest,
        )

        summary_a, failures_a = analyze("A", image_a, source_a, table_a)
        summary_b, failures_b = analyze("B", image_b, source_b, table_b)
        failures = failures_a + failures_b
        if table_a.chars != table_b.chars:
            failures.append("A/B: character table sequences differ")

        for summary in (summary_a, summary_b):
            print(
                f"Table {summary['table']}: {summary['bmp']} "
                f"{summary['width']}x{summary['height']} "
                f"{summary['bpp']}bpp/{summary['colors']} palette entries "
                f"({summary['distinct_grays']} distinct grays) "
                f"cell {summary['cell_size']}x{summary['cell_size']}"
            )
            print(
                f"  grid {summary['columns']} cols x {summary['grid_rows']} rows; "
                f"used {summary['used_cells']:,} cells in {summary['used_rows']} rows; "
                f"last block {summary['last_block_chars']}; "
                f"blank used glyphs {summary['blank_glyph_count']}"
                + (
                    " (" + " ".join(summary["blank_glyph_chars"]) + ")"
                    if summary["blank_glyph_chars"]
                    else ""
                )
            )
            print(
                f"  unused right {summary['unused_right_px']} px, "
                f"bottom {summary['unused_bottom_px']} px; source {summary['source']}"
            )
        print(f"A/B character sequences equal: {table_a.chars == table_b.chars}")

        exported: list[str] = []
        if args.export_atlas:
            exported += export_atlases(
                args.export_atlas, image_a, image_b, scale=max(1, args.atlas_scale)
            )
        missing: list[str] = []
        if args.export_chars:
            glyph_dir = args.glyph_dir or (args.export_atlas or Path("."))
            written, missing = export_char_glyphs(
                args.export_chars,
                glyph_dir,
                image_a,
                image_b,
                table_a,
                scale=max(1, args.glyph_scale),
            )
            exported += written
        for path in exported:
            print(f"wrote {path}")
        if missing:
            print(
                "not in character table: "
                + " ".join(f"{c}(U+{ord(c):04X})" for c in missing),
                file=sys.stderr,
            )

        report = {
            "exe": str(args.exe),
            "tables_equal": table_a.chars == table_b.chars,
            "A": summary_a,
            "B": summary_b,
            "exported": exported,
            "missing_chars": missing,
            "failures": failures,
        }
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"wrote report -> {args.json_out}")

        if failures:
            print(f"FAIL ({len(failures)} problem(s))", file=sys.stderr)
            for failure in failures:
                print(f"  - {failure}", file=sys.stderr)
            return 1
        print("OK: both atlases match the documented layout.")
        return 0
    except (PM2Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
