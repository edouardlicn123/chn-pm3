#!/usr/bin/env python3
"""Regression tests for the PM2 probe tools.

Run from the project root:

  python3 -m unittest discover -s tools/pm2/tests -v

The tests assert the P0-6/P0-7/P0-8 conclusions against the real Japanese
PRIMA2.EXE and the disc image.  Font/atlas tests are skipped when neither an
extracted PATTERN directory nor the CUE/BIN image is available.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_PM2 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS_PM2))

import align_pm2_text  # noqa: E402
import build_pm2_worklist  # noqa: E402
import inspect_pm2_fonts  # noqa: E402
import inventory_pm2_controls  # noqa: E402
import pm2_charset  # noqa: E402
import probe_pm2_refs  # noqa: E402
import verify_pm2_capacity  # noqa: E402
from pm2_common import (  # noqa: E402
    CHARSET_A,
    CHARSET_B,
    DEFAULT_DISC_DIR,
    DEFAULT_EXE,
    DEFAULT_FONT_DIR,
    PEImage,
    charset_composition,
    extract_strings,
    load_charset,
    load_charsets,
    load_font_image,
    string_stats,
    write_png_gray,
)

HAS_FONTS = DEFAULT_FONT_DIR.exists() or (
    DEFAULT_DISC_DIR / "Princess Maker Collection (Japan) (Track 5).bin"
).exists()


class PM2TestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not DEFAULT_EXE.exists():
            raise unittest.SkipTest(f"missing {DEFAULT_EXE}")
        cls.image = PEImage.from_path(DEFAULT_EXE)
        cls.tables = load_charsets(cls.image)


class TestPE(PM2TestCase):
    def test_headers(self) -> None:
        self.assertEqual(self.image.machine, 0x01A6)
        self.assertEqual(self.image.machine_name, "SH-4")
        self.assertEqual(self.image.image_base, 0x10000)
        self.assertEqual(self.image.entry_rva, 0xE20CC)
        self.assertEqual([s.name for s in self.image.sections], [
            ".text", ".rdata", ".data", ".pdata", ".rsrc"
        ])
        data = self.image.section(".data")
        self.assertEqual((data.raw_offset, data.raw_size), (0xE3000, 0x62A00))
        self.assertEqual(data.rva, 0xE5000)

    def test_va_conversion(self) -> None:
        self.assertEqual(self.image.va_to_offset(0x148020), 0x136020)
        self.assertEqual(self.image.offset_to_va(0x136020), 0x148020)
        self.assertEqual(self.image.va_to_offset(0x13370C), 0x12170C)


class TestCharset(PM2TestCase):
    def test_both_tables(self) -> None:
        a, b = self.tables["A"], self.tables["B"]
        self.assertEqual(len(a.entries), 1834)
        self.assertEqual(len(b.entries), 1834)
        self.assertEqual(a.chars, b.chars)
        self.assertFalse(a.duplicates())
        self.assertFalse(b.duplicates())
        self.assertEqual(a.blocks[0].raw_offset, 0x13615C)
        self.assertEqual(b.blocks[0].raw_offset, 0x137024)

    def test_pointer_arrays_and_blocks(self) -> None:
        a, b = self.tables["A"], self.tables["B"]
        self.assertEqual(a.pointer_array_raw, 0x136020)
        self.assertEqual(a.pointer_terminator_raw, 0x136094)
        self.assertEqual(b.pointer_array_raw, 0x136098)
        self.assertEqual(b.pointer_terminator_raw, 0x136148)
        self.assertEqual([block.count for block in a.blocks], [64] * 28 + [42])
        self.assertEqual([block.count for block in b.blocks], [42] * 43 + [28])

    def test_composition(self) -> None:
        expected = {
            "kanji": 1588,
            "katakana": 84,
            "hiragana": 82,
            "fullwidth": 44,
            "greek": 17,
            "cyrillic": 6,
            "cjk_punct": 10,
            "symbol": 3,
        }
        self.assertEqual(charset_composition(self.tables["A"]), expected)
        self.assertEqual(charset_composition(self.tables["B"]), expected)

    def test_coordinates(self) -> None:
        a, b = self.tables["A"], self.tables["B"]
        self.assertEqual(a.chars[:4], ("前", "に", "戻", "る"))
        self.assertEqual(a.entries[0].coord(CHARSET_A), (0, 0))
        self.assertEqual(a.entries[-1].coord(CHARSET_A), (41 * 16, 28 * 16))
        self.assertEqual(b.entries[-1].coord(CHARSET_B), (27 * 20, 43 * 20))
        entry = a.entry_for_char("前")
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.index, 0)
        self.assertEqual(entry.sjis, b"\x91O")

    def test_check_command(self) -> None:
        self.assertEqual(pm2_charset.run_check(self.image), [])


class TestStrings(PM2TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.records = extract_strings(cls.image, min_len=4)
        cls.stats = string_stats(
            cls.records,
            charset=cls.tables["A"],
            min_len=4,
            data_range=cls.image.file_backed_range(".data"),
        )

    def test_default_stats(self) -> None:
        stats = self.stats
        self.assertEqual(stats["candidate_count"], 8682)
        self.assertEqual(stats["decoded_count"], 8680)
        self.assertEqual(stats["decode_error_count"], 2)
        self.assertEqual(stats["candidate_bytes"], 353060)
        self.assertEqual(stats["decoded_bytes"], 353046)
        self.assertEqual(stats["unique_chars"], 1935)
        self.assertEqual(stats["aligned_start_count"], 8674)
        self.assertEqual(stats["non_charset_unique_chars"], 101)
        self.assertAlmostEqual(stats["aligned_ratio"], 8674 / 8682)

    def test_placeholders(self) -> None:
        counts = self.stats["placeholder_counts"]
        self.assertEqual(counts["%s"], 2444)
        self.assertEqual(counts["%4d"], 43)
        self.assertEqual(counts["%02d"], 16)
        self.assertEqual(counts["%03d"], 8)
        self.assertEqual(counts["%c"], 1)
        self.assertEqual(self.stats["placeholder_total"], 2534)

    def test_minlen_sweep(self) -> None:
        stats3 = string_stats(
            extract_strings(self.image, min_len=3),
            charset=self.tables["A"],
            min_len=3,
        )
        stats5 = string_stats(
            extract_strings(self.image, min_len=5),
            charset=self.tables["A"],
            min_len=5,
        )
        self.assertEqual((stats3["candidate_count"], stats3["candidate_bytes"]),
                         (8689, 353081))
        self.assertEqual((stats5["candidate_count"], stats5["candidate_bytes"]),
                         (8305, 351552))

    def test_decode_errors_are_binary_false_positives(self) -> None:
        errors = [record for record in self.records if not record.decode_ok]
        self.assertEqual(len(errors), 2)
        self.assertEqual([record.raw_offset for record in errors], [0x12A576, 0x12A57B])


class TestFonts(PM2TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        if not HAS_FONTS:
            raise unittest.SkipTest("fonts are not available")

    def test_atlas_headers_and_layout(self) -> None:
        image_a, _ = load_font_image(special="PM2FONT.BMP")
        image_b, _ = load_font_image(special="PM2FONT3.BMP")
        self.assertEqual((image_a.width, image_a.height, image_a.bpp), (1024, 512, 4))
        self.assertEqual((image_b.width, image_b.height, image_b.bpp), (1024, 1024, 4))
        self.assertTrue(image_a.is_grayscale)
        self.assertTrue(image_b.is_grayscale)
        self.assertEqual(image_a.colors, 16)
        self.assertEqual(image_b.colors, 15)

        summary_a, failures_a = inspect_pm2_fonts.analyze(
            "A", image_a, "<test>", self.tables["A"]
        )
        summary_b, failures_b = inspect_pm2_fonts.analyze(
            "B", image_b, "<test>", self.tables["B"]
        )
        self.assertEqual(failures_a, [])
        self.assertEqual(failures_b, [])
        self.assertEqual(summary_a["used_rows"], 29)
        self.assertEqual(summary_a["unused_right_px"], 0)
        self.assertEqual(summary_a["unused_bottom_px"], 48)
        self.assertEqual(summary_b["used_rows"], 44)
        self.assertEqual(summary_b["unused_right_px"], 184)
        self.assertEqual(summary_b["unused_bottom_px"], 104)
        self.assertEqual(summary_a["blank_glyph_chars"], ["　"])
        self.assertEqual(summary_b["blank_glyph_chars"], ["　"])

    def test_font_cli_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "fonts.json"
            rc = inspect_pm2_fonts.main(["--json-out", str(report)])
            self.assertEqual(rc, 0)
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertTrue(data["tables_equal"])
            self.assertEqual(data["failures"], [])

    def test_png_writer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.png"
            write_png_gray(path, 2, 2, [b"\x00\xff", b"\x7f\x40"])
            self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")


class TestCapacity(PM2TestCase):
    def setUp(self) -> None:
        self.charset_chars = set(self.tables["A"].chars)

    def test_full_charset_passes_at_exactly_capacity(self) -> None:
        report = verify_pm2_capacity.analyze_capacity(
            [("<charset>", "".join(self.tables["A"].chars))],
            charset_chars=self.charset_chars,
        )
        self.assertEqual(report["required_table_chars"], 1834)
        self.assertEqual(report["headroom"], 0)
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["outside_charset"], 0)

    def test_one_new_character_fails(self) -> None:
        text = "".join(self.tables["A"].chars) + "龘"
        report = verify_pm2_capacity.analyze_capacity(
            [("<test>", text)], charset_chars=self.charset_chars
        )
        self.assertEqual(report["required_table_chars"], 1835)
        self.assertEqual(report["headroom"], -1)
        self.assertEqual(report["verdict"], "FAIL")
        self.assertEqual(report["outside_charset"], 1)
        self.assertEqual(report["outside_chars_top"][0]["char"], "龘")

    def test_ascii_and_halfwidth_are_excluded_by_default(self) -> None:
        text = "Aｱ公"
        default = verify_pm2_capacity.analyze_capacity(
            [("<test>", text)], charset_chars=self.charset_chars
        )
        included = verify_pm2_capacity.analyze_capacity(
            [("<test>", text)],
            charset_chars=self.charset_chars,
            include_ascii=True,
            include_halfwidth=True,
        )
        self.assertEqual(default["required_table_chars"], 1)
        self.assertEqual(included["required_table_chars"], 3)

    def test_keep_chars_are_unioned(self) -> None:
        report = verify_pm2_capacity.analyze_capacity(
            [("<test>", "公")],
            charset_chars=self.charset_chars,
            keep_texts=[("<keep>", "樣")],
        )
        self.assertEqual(report["required_table_chars"], 2)
        self.assertIn("公", report["inside_chars"])
        self.assertEqual(report["outside_chars_top"][0]["char"], "樣")

    def test_cli_pass_and_fail_exit_codes(self) -> None:
        self.assertEqual(
            verify_pm2_capacity.main(["--chars", "公"]),
            0,
        )
        self.assertEqual(
            verify_pm2_capacity.main(["--chars", "龘"]),
            0,
        )
        text = "".join(self.tables["A"].chars) + "龘"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "over.txt"
            path.write_text(text, encoding="utf-8")
            self.assertEqual(verify_pm2_capacity.main(["--text", str(path)]), 1)


class TestReferences(PM2TestCase):
    def test_exe_font_names(self) -> None:
        fonts = probe_pm2_refs.scan_exe_fonts(self.image)
        self.assertEqual(len(fonts["pm2font.bmp"]["ascii"]), 1)
        self.assertEqual(len(fonts["pm2font3.bmp"]["ascii"]), 1)
        self.assertEqual(len(fonts["pm2font1.bmp"]["ascii"]), 0)
        self.assertEqual(len(fonts["pm2font2.bmp"]["ascii"]), 0)
        for name in probe_pm2_refs.FONT_NAMES:
            self.assertEqual(fonts[name]["utf16le"], [])

    def test_table_body_and_pointer_slots(self) -> None:
        report_a = probe_pm2_refs.table_report(self.image, "A")
        report_b = probe_pm2_refs.table_report(self.image, "B")
        self.assertEqual(report_a["block_body_start_raw"], "0x13615c")
        self.assertEqual(report_a["block_body_end_raw"], "0x137024")
        self.assertEqual(report_b["block_body_start_raw"], "0x137024")
        self.assertEqual(report_b["block_body_end_raw"], "0x137f44")
        self.assertEqual(probe_pm2_refs.table_check_failures(self.image), [])

    def test_probe_cli_check(self) -> None:
        self.assertEqual(probe_pm2_refs.main(["--check", "--mode", "all"]), 0)


class TestControls(PM2TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.units = [
            {
                "seq": record.seq,
                "raw_offset": record.raw_offset,
                "text": record.text,
                "decode_ok": record.decode_ok,
                "placeholders": list(record.placeholders),
            }
            for record in extract_strings(cls.image, min_len=4)
        ]

    def test_no_controls_in_decoded_units(self) -> None:
        self.assertFalse(
            any(
                any(ord(c) < 0x20 or ord(c) == 0x7F for c in (u["text"] or ""))
                for u in self.units
            )
        )

    def test_placeholder_and_class_totals(self) -> None:
        report = inventory_pm2_controls.analyze_units(self.units)
        self.assertEqual(report["placeholder_total"], 2534)
        self.assertEqual(report["placeholder_counts"]["%s"], 2444)
        self.assertEqual(report["units_with_multiple_placeholders"], 499)
        self.assertEqual(report["class_counts"]["japanese_text"], 7407)
        self.assertEqual(report["class_counts"]["resource_path"], 1230)
        self.assertEqual(report["class_counts"]["binary_fp"], 2)

    def test_raw_control_scan(self) -> None:
        raw = inventory_pm2_controls.scan_raw_control_bytes(self.image)
        self.assertGreater(raw["rejected_runs_with_controls"], 0)
        self.assertIn("0x13", raw["control_byte_counts"])
        self.assertTrue(raw["examples"])

    def test_cli_check(self) -> None:
        self.assertEqual(
            inventory_pm2_controls.main(
                ["--jsonl", str(Path("/tmp") / "does-not-exist.jsonl")]
            ),
            2,
        )


class TestAlignment(unittest.TestCase):
    def test_content_match_and_script_filter(self) -> None:
        pm2 = [
            {"seq": 0, "raw_offset": 0x1000, "text": "伯爵夫人", "decode_ok": True, "placeholders": []},
            {"seq": 1, "raw_offset": 0x1020, "text": "魔法少女", "decode_ok": True, "placeholders": []},
        ]
        dos = [
            {"kind": "dialogue", "has_cjk": 1, "file": "T", "seq": 0, "text": "伯爵夫人"},
            {"kind": "dialogue", "has_cjk": 1, "file": "T", "seq": 1, "text": 'SCDNM="魔法少女"'},
            {"kind": "dialogue", "has_cjk": 1, "file": "T", "seq": 2, "text": "「魔法少女﹖」"},
        ]
        self.assertTrue(align_pm2_text.is_dos_dialogue(dos[0]))
        self.assertFalse(align_pm2_text.is_dos_dialogue(dos[1]))
        result = align_pm2_text.align(
            pm2, dos, min_score=0.55, min_shared=2, max_candidates=20
        )
        self.assertEqual(result["stats"]["dos_dialogue_units"], 2)
        assigned = {(r["pm2_seq"], r["dos_seq"]) for r in result["assigned"]}
        self.assertIn((0, 0), assigned)
        self.assertIn((1, 2), assigned)
        self.assertNotIn((1, 1), assigned)

    def test_placeholder_mismatch_lowers_score(self) -> None:
        same, shared = align_pm2_text.score_pair(
            "所持金は%dです", "所持金是%d",
            ja_han=align_pm2_text.han_set("所持金は%dです"),
            zh_han=align_pm2_text.han_set("所持金是%d"),
            ja_grams=align_pm2_text.han_bigrams("所持金は%dです"),
            zh_grams=align_pm2_text.han_bigrams("所持金是%d"),
        )
        bad, _ = align_pm2_text.score_pair(
            "所持金は%dです", "所持金是%s",
            ja_han=align_pm2_text.han_set("所持金は%dです"),
            zh_han=align_pm2_text.han_set("所持金是%s"),
            ja_grams=align_pm2_text.han_bigrams("所持金は%dです"),
            zh_grams=align_pm2_text.han_bigrams("所持金是%s"),
        )
        self.assertGreater(same, bad)


class TestWorklist(unittest.TestCase):
    def test_build_keeps_labels_and_attaches_alignment(self) -> None:
        units = [
            {"seq": 0, "raw_offset": 0x1000, "text": "日本語の台詞", "decode_ok": True, "placeholders": []},
            {"seq": 1, "raw_offset": 0x1020, "text": "「%s」", "decode_ok": True, "placeholders": ["%s"]},
            {"seq": 2, "raw_offset": 0x1040, "text": "ＡＢ", "decode_ok": True, "placeholders": []},
            {"seq": 3, "raw_offset": 0x1060, "text": "FILE.BMP", "decode_ok": True, "placeholders": []},
            {"seq": 4, "raw_offset": 0x1080, "text": "plain label", "decode_ok": True, "placeholders": []},
        ]
        alignments = [
            {
                "pm2_seq": 0,
                "dos_file": "T.TXT",
                "dos_seq": 7,
                "text_zh": "日文台詞",
                "score": 0.9,
                "confidence": "high",
            }
        ]
        rows = build_pm2_worklist.build(units, alignments)
        self.assertEqual([row["seq"] for row in rows], [0, 1, 2])
        self.assertEqual(rows[0]["status"], "todo")
        self.assertEqual(rows[0]["dos_file"], "T.TXT")
        self.assertEqual(rows[1]["status"], "keep")
        self.assertIn("placeholder-only", rows[1]["note"])
        self.assertEqual(rows[2]["status"], "keep")
        self.assertIn("no Han/kana", rows[2]["note"])
        self.assertEqual(rows[0]["zh_hant"], "")
        self.assertEqual(rows[0]["zh_hans"], "")

    def test_cli_missing_input_returns_2(self) -> None:
        self.assertEqual(
            build_pm2_worklist.main(
                ["--pm2-jsonl", str(Path("/tmp") / "does-not-exist-pm2.jsonl")]
            ),
            2,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
