#!/usr/bin/env python3
"""Regression tests for the PM2 Phase 3 / Phase 4 tools.

Run from the project root:

  python3 -m unittest discover -s tools/pm2/tests -v

Covers:
  * build_pm2_slot_allocation.py - borrow slot bookkeeping and safety rules
  * render_pm2_glyphs.py         - 4bpp bottom-up cell writing
  * patch_pm2_strings.py         - encoding, equal length and short extension
"""

from __future__ import annotations

import csv
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_PM2 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS_PM2))

import build_pm2_slot_allocation as alloc  # noqa: E402
import patch_pm2_strings as patcher  # noqa: E402
from pm2_common import (  # noqa: E402
    CHARSET_A,
    CHARSET_B,
    DEFAULT_EXE,
    PEImage,
    encode_sjis,
    load_charsets,
)

try:
    import render_pm2_glyphs as render  # noqa: E402

    HAS_PIL = True
except SystemExit:  # pragma: no cover - Pillow missing
    HAS_PIL = False

ROOT = Path(__file__).resolve().parents[3]
DB = ROOT / "data/text/pm2_text.sqlite3"
ALLOCATION_CSV = ROOT / "data/text/pm2_slot_allocation.csv"
ALLOCATION_JSON = ROOT / "data/text/pm2_slot_allocation.json"


class CharsetTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not DEFAULT_EXE.exists():
            raise unittest.SkipTest(f"missing {DEFAULT_EXE}")
        cls.image = PEImage.from_path(DEFAULT_EXE)
        cls.tables = load_charsets(cls.image)


class AllocationTest(CharsetTestCase):
    def test_allocation_table_exists(self) -> None:
        if not ALLOCATION_CSV.exists():
            raise unittest.SkipTest("run build_pm2_slot_allocation.py first")
        rows = list(csv.DictReader(ALLOCATION_CSV.open(encoding="utf-8")))
        self.assertTrue(rows)
        kinds = {row["kind"] for row in rows}
        self.assertTrue(kinds <= {"keep", "borrow"})

    def test_borrow_slots_are_unique(self) -> None:
        if not ALLOCATION_CSV.exists():
            raise unittest.SkipTest("run build_pm2_slot_allocation.py first")
        rows = [r for r in csv.DictReader(ALLOCATION_CSV.open(encoding="utf-8"))
                if r["kind"] == "borrow"]
        indices = [int(r["index"]) for r in rows]
        self.assertEqual(len(indices), len(set(indices)))
        codes = [r["sjis_code"] for r in rows]
        self.assertEqual(len(codes), len(set(codes)))

    def test_borrowed_original_is_not_needed_by_kept_text(self) -> None:
        """A borrowed glyph must not be used by a row that stays Japanese."""
        if not ALLOCATION_CSV.exists() or not DB.exists():
            raise unittest.SkipTest("missing allocation table or database")
        rows = [r for r in csv.DictReader(ALLOCATION_CSV.open(encoding="utf-8"))
                if r["kind"] == "borrow"]
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        try:
            kept = "".join(
                text or ""
                for (text,) in con.execute(
                    "SELECT text_ja FROM pm2_translation WHERE status = 'keep'"
                )
            )
        finally:
            con.close()
        for row in rows:
            self.assertNotIn(
                row["original_char"], kept,
                f"borrowed slot {row['index']} still needed by a kept row",
            )

    def test_borrow_coordinates_follow_the_table_index(self) -> None:
        """A and B have a different number of columns per block."""
        if not ALLOCATION_CSV.exists():
            raise unittest.SkipTest("run build_pm2_slot_allocation.py first")
        rows = [r for r in csv.DictReader(ALLOCATION_CSV.open(encoding="utf-8"))
                if r["kind"] == "borrow"]
        for row in rows:
            index = int(row["index"])
            self.assertEqual(
                int(row["a_x"]), index % CHARSET_A.columns * CHARSET_A.cell_size)
            self.assertEqual(
                int(row["a_y"]), index // CHARSET_A.columns * CHARSET_A.cell_size)
            self.assertEqual(
                int(row["b_x"]), index % CHARSET_B.columns * CHARSET_B.cell_size)
            self.assertEqual(
                int(row["b_y"]), index // CHARSET_B.columns * CHARSET_B.cell_size)

    def test_codes_cover_every_translation_character(self) -> None:
        if not ALLOCATION_JSON.exists() or not DB.exists():
            raise unittest.SkipTest("missing allocation table or database")
        payload = json.loads(ALLOCATION_JSON.read_text(encoding="utf-8"))
        codes = payload["codes"]
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        try:
            texts = [
                text for (text,) in con.execute(
                    "SELECT zh_hant FROM pm2_translation "
                    "WHERE zh_hant IS NOT NULL AND zh_hant <> ''"
                )
            ]
        finally:
            con.close()
        missing = set()
        for text in texts:
            for char in text:
                if ord(char) <= 0x7F or 0xFF61 <= ord(char) <= 0xFF9F:
                    continue
                if char not in codes:
                    missing.add(char)
        self.assertEqual(missing, set(), f"characters without a code slot: {missing}")


@unittest.skipUnless(HAS_PIL, "Pillow is required")
class GlyphTest(CharsetTestCase):
    def test_write_cell_round_trip(self) -> None:
        """The atlases are stored bottom-up: the cell rows run backwards."""
        from pm2_common import load_font_image, read_bmp_bytes

        atlas, _ = load_font_image(special=CHARSET_A.bmp_name)
        raw = atlas.pixels
        image = read_bmp_bytes(raw)
        pixels = bytearray(raw)
        grid = [[(dy * 16 + dx) % 16 for dx in range(16)] for dy in range(16)]
        render.write_cell(pixels, image, 32, 48, 16, grid)
        patched = read_bmp_bytes(bytes(pixels))
        for dy in range(16):
            for dx in range(16):
                self.assertEqual(
                    patched.pixel_index(32 + dx, 48 + dy), grid[dy][dx],
                    f"pixel ({dx},{dy}) of the written cell does not match",
                )

    def test_write_cell_touches_nothing_else(self) -> None:
        from pm2_common import load_font_image, read_bmp_bytes

        atlas, _ = load_font_image(special=CHARSET_A.bmp_name)
        raw = atlas.pixels
        image = read_bmp_bytes(raw)
        pixels = bytearray(raw)
        grid = [[1] * 16 for _ in range(16)]
        render.write_cell(pixels, image, 64, 32, 16, grid)
        patched = read_bmp_bytes(bytes(pixels))
        for y in range(image.height):
            for x in range(image.width):
                inside = 64 <= x < 80 and 32 <= y < 48
                if inside:
                    continue
                self.assertEqual(
                    patched.pixel_index(x, y), image.pixel_index(x, y),
                    f"pixel ({x},{y}) outside the target cell was modified",
                )

    def test_coverage_mapping(self) -> None:
        self.assertEqual(render.gray_for_coverage(0, 105, 122, 255), 0)
        self.assertEqual(render.gray_for_coverage(104, 105, 122, 255), 0)
        self.assertEqual(render.gray_for_coverage(255, 105, 122, 255), 255)
        self.assertEqual(render.gray_for_coverage(105, 105, 122, 255), 122)

    def test_rendered_atlas_only_changes_borrowed_cells(self) -> None:
        if not ALLOCATION_CSV.exists():
            raise unittest.SkipTest("run build_pm2_slot_allocation.py first")
        from pm2_common import load_font_image, read_bmp_bytes

        rows = [r for r in csv.DictReader(ALLOCATION_CSV.open(encoding="utf-8"))
                if r["kind"] == "borrow"]
        if not rows:
            raise unittest.SkipTest("no borrow rows")
        atlas, _ = load_font_image(special=CHARSET_A.bmp_name)
        raw = atlas.pixels
        image = read_bmp_bytes(raw)
        jobs = [(r["char"], int(r["a_x"]), int(r["a_y"])) for r in rows]
        out, report = render.render_atlas(
            atlas_bytes=raw,
            spec=CHARSET_A,
            table=self.tables["A"],
            jobs=jobs,
            font_path=render.DEFAULT_FONT,
            supersample=4,
            face_ratio=0.94,
            dilate_weight=0.8,
            threshold=None,
        )
        self.assertEqual(report["written"], len(jobs))
        self.assertEqual(report["missing_glyphs"], [])
        patched = read_bmp_bytes(out)
        cells = {(x, y) for _c, x, y in jobs}
        for y in range(image.height):
            for x in range(image.width):
                if any(cx <= x < cx + 16 and cy <= y < cy + 16 for cx, cy in cells):
                    continue
                self.assertEqual(
                    patched.pixel_index(x, y), image.pixel_index(x, y),
                    f"pixel ({x},{y}) outside the borrowed cells was modified",
                )


class PatchTest(CharsetTestCase):
    def test_encode_uses_the_borrowed_code(self) -> None:
        codes = {"中": b"\x93\xfa", "文": b"\x95\xb6"}
        encoded, error = patcher.encode_translation("中A文", codes)
        self.assertEqual(error, "")
        self.assertEqual(encoded, b"\x93\xfa" + b"A" + b"\x95\xb6")

    def test_encode_reports_characters_without_a_slot(self) -> None:
        encoded, error = patcher.encode_translation("中", {})
        self.assertIsNone(encoded)
        self.assertIn("no code slot", error)

    def test_patch_writes_the_expected_bytes(self) -> None:
        if not DB.exists():
            raise unittest.SkipTest("missing pm2_text.sqlite3")
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        try:
            row = con.execute(
                "SELECT seq, raw_offset, raw_len, text FROM pm2_units "
                "WHERE decode_ok = 1 AND raw_len >= 8 ORDER BY seq LIMIT 1"
            ).fetchone()
        finally:
            con.close()
        if row is None:
            raise unittest.SkipTest("no usable unit")
        seq, raw_offset, raw_len, text_ja = row

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.sqlite3"
            con = sqlite3.connect(db)
            con.execute(
                "CREATE TABLE pm2_units (seq INTEGER PRIMARY KEY, raw_len INTEGER)"
            )
            con.execute(
                "CREATE TABLE pm2_translation (seq INTEGER PRIMARY KEY, "
                "raw_offset INTEGER, text_ja TEXT, zh_hant TEXT, placeholders TEXT)"
            )
            con.execute("INSERT INTO pm2_units VALUES (?, ?)", (seq, raw_len))
            con.execute(
                "INSERT INTO pm2_translation VALUES (?, ?, ?, ?, ?)",
                (seq, raw_offset, text_ja, "中文", ""),
            )
            con.commit()
            con.close()

            out = Path(tmp) / "PRIMA2.EXE"
            report = Path(tmp) / "report.json"
            allocation = Path(tmp) / "alloc.csv"
            allocation.write_text(
                "char,kind,sjis_code,index,block,column,original_char,"
                "a_x,a_y,b_x,b_y,freq,origins,note\n"
                "\u4e2d,borrow,93fa,0,0,0,\u4e2d,0,0,0,0,1,0,test\n"
                "\u6587,borrow,95b6,1,0,1,\u6587,16,0,20,0,1,0,test\n",
                encoding="utf-8",
            )
            import subprocess

            result = subprocess.run(
                [
                    sys.executable, str(TOOLS_PM2 / "patch_pm2_strings.py"),
                    "--exe", str(DEFAULT_EXE),
                    "--db", str(db),
                    "--units-table", "pm2_units",
                    "--table", "pm2_translation",
                    "--allocation", str(allocation),
                    "--out", str(out),
                    "--report", str(report),
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(payload["applied"], 1, payload["skipped_detail"])
            self.assertEqual(payload["mismatched"], 0)
            patched = out.read_bytes()
            self.assertEqual(
                patched[raw_offset:raw_offset + 4], b"\x93\xfa\x95\xb6",
                "the patched bytes must be the borrowed codes",
            )
            self.assertEqual(patched[raw_offset + 4], 0, "NUL terminator")
            self.assertEqual(
                out.stat().st_size, DEFAULT_EXE.stat().st_size,
                "the patched EXE must keep the original size",
            )

    def test_gap_after_counts_nul_bytes(self) -> None:
        data = b"abc\x00\x00\x00xyz\x00"
        # the string ends at index 2, its NUL is at index 3, the gap is 2 bytes
        self.assertEqual(patcher.gap_after(data, 0, 3, len(data)), 2)
        self.assertEqual(patcher.gap_after(data, 0, 3, 5), 1)


if __name__ == "__main__":
    unittest.main()
