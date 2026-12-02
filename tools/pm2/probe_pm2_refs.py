#!/usr/bin/env python3
"""Probe PM2 references: font loading paths, charset tables, absolute pointers.

Modes
  fonts   Search PRIMA2.EXE and an extracted-file tree (optionally the CUE/BIN
          image) for pm2font*.bmp names in ASCII and UTF-16LE.
  tables  Dump charset A/B pointer arrays and verify every block pointer slot.
          Also search for absolute references to the table bases/block pointers.
  strings Probe candidate dialogue strings for absolute u32 pointer runs under
          several VA deltas.  Runs are reported with their first target text so
          auxiliary asset/menu tables are visible.
  all     fonts + tables (default).

The check mode asserts the P0-7 conclusion: only pm2font.bmp and pm2font3.bmp
occur, each exactly once in the EXE, and pm2font1/2 occur nowhere.

Usage:
  python3 tools/pm2/probe_pm2_refs.py
  python3 tools/pm2/probe_pm2_refs.py --mode fonts --check
  python3 tools/pm2/probe_pm2_refs.py --mode tables
  python3 tools/pm2/probe_pm2_refs.py --mode strings --min-run 4
  python3 tools/pm2/probe_pm2_refs.py --mode fonts --scan-disc --check
  python3 tools/pm2/probe_pm2_refs.py --mode fonts --scan-disc-raw
  python3 tools/pm2/probe_pm2_refs.py --json-out /tmp/pm2_refs.json
"""

from __future__ import annotations

import argparse
import csv
import io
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
    PM2Error,
    PEImage,
    extract_strings,
    load_charset,
)

FONT_NAMES = ("pm2font.bmp", "pm2font1.bmp", "pm2font2.bmp", "pm2font3.bmp")
USED_FONTS = {"pm2font.bmp", "pm2font3.bmp"}
UNUSED_FONTS = set(FONT_NAMES) - USED_FONTS
DEFAULT_DELTAS = (0, 0x10000, 0x12000, 0x2000, 0x1800, 0xC00, 0x400000)


def find_all(haystack: bytes, needle: bytes) -> list[int]:
    hits = []
    start = 0
    while True:
        pos = haystack.find(needle, start)
        if pos < 0:
            return hits
        hits.append(pos)
        start = pos + 1


def find_all_ci(haystack: bytes, needle: str) -> list[int]:
    return find_all(haystack.lower(), needle.encode("ascii").lower())


def find_all_utf16_ci(haystack: bytes, needle: str) -> list[int]:
    return find_all(haystack.lower(), needle.encode("utf-16le").lower())


def scan_exe_fonts(image: PEImage) -> dict:
    result = {}
    for name in FONT_NAMES:
        ascii_hits = find_all_ci(image.data, name)
        utf16_hits = find_all_utf16_ci(image.data, name)
        result[name] = {
            "ascii": [
                {
                    "offset": off,
                    "hex": f"0x{off:x}",
                    "va": f"0x{image.offset_to_va(off):x}"
                    if image.section_for_offset(off)
                    else None,
                    "section": (
                        image.section_for_offset(off).name
                        if image.section_for_offset(off)
                        else None
                    ),
                }
                for off in ascii_hits
            ],
            "utf16le": [
                {
                    "offset": off,
                    "hex": f"0x{off:x}",
                    "va": f"0x{image.offset_to_va(off):x}"
                    if image.section_for_offset(off)
                    else None,
                    "section": (
                        image.section_for_offset(off).name
                        if image.section_for_offset(off)
                        else None
                    ),
                }
                for off in utf16_hits
            ],
        }
    return result


def scan_tree_fonts(root: Path, *, max_file_size: int = 64 * 1024 * 1024) -> dict:
    files = 0
    bytes_scanned = 0
    hits: dict[str, list[dict]] = {name: [] for name in FONT_NAMES}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > max_file_size:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        files += 1
        bytes_scanned += len(data)
        for name in FONT_NAMES:
            for off in find_all_ci(data, name):
                hits[name].append(
                    {"file": str(path.relative_to(root)), "offset": off}
                )
            for off in find_all_utf16_ci(data, name):
                hits[name].append(
                    {"file": str(path.relative_to(root)), "offset": off, "utf16le": True}
                )
    return {
        "root": str(root),
        "files": files,
        "bytes": bytes_scanned,
        "hits": hits,
    }


def scan_disc_contents_fonts(
    disc_dir: Path, manifest_path: Path = DEFAULT_MANIFEST
) -> dict:
    """Scan the content of all files listed in data/file_manifest.csv.

    This is the correct comparison for the P0-7 claim: raw Track 3/5 bytes also
    contain the ISO directory records (which naturally include the BMP file
    names), while file contents do not.
    """
    if not manifest_path.exists():
        raise PM2Error(f"manifest not found: {manifest_path}")
    import sys

    tools_dir = Path(__file__).resolve().parents[1]
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    from extract_dc_disc import Disc  # type: ignore

    rows = []
    with manifest_path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row.get("type") == "FILE":
                rows.append(row)

    hits: dict[str, list[dict]] = {name: [] for name in FONT_NAMES}
    files = 0
    total_bytes = 0
    disc = Disc(str(disc_dir))
    try:
        for row in rows:
            path = row["path"]
            lba = int(row["lba"])
            size = int(row["size"])
            buf = io.BytesIO()
            try:
                disc.file_at(lba, size, buf)
            except OSError as exc:
                raise PM2Error(f"short read for {path}: {exc}") from exc
            data = buf.getvalue()
            files += 1
            total_bytes += len(data)
            for name in FONT_NAMES:
                for off in find_all_ci(data, name):
                    hits[name].append({"file": path, "offset": off})
                for off in find_all_utf16_ci(data, name):
                    hits[name].append(
                        {"file": path, "offset": off, "utf16le": True}
                    )
    finally:
        for handle in (getattr(disc, "f3", None), getattr(disc, "f5", None)):
            if handle is not None:
                handle.close()
    return {
        "disc_dir": str(disc_dir),
        "manifest": str(manifest_path),
        "files": files,
        "bytes": total_bytes,
        "hits": hits,
    }


def scan_bin_files_fonts(disc_dir: Path) -> dict:
    needles = {name: name.encode("ascii").lower() for name in FONT_NAMES}
    max_len = max(len(n) for n in needles.values())
    files = []
    total_bytes = 0
    hits: dict[str, list[dict]] = {name: [] for name in FONT_NAMES}
    for path in sorted(disc_dir.glob("*Track *.bin")):
        found: dict[str, set[int]] = {name: set() for name in FONT_NAMES}
        size = path.stat().st_size
        total_bytes += size
        with path.open("rb") as fh:
            chunk_start = 0
            tail = b""
            while True:
                chunk = fh.read(8 * 1024 * 1024)
                if not chunk:
                    break
                data = tail + chunk
                data_start = chunk_start - len(tail)
                lower = data.lower()
                for name, needle in needles.items():
                    pos = 0
                    while True:
                        pos = lower.find(needle, pos)
                        if pos < 0:
                            break
                        found[name].add(data_start + pos)
                        pos += 1
                tail = data[-(max_len - 1) :]
                chunk_start += len(chunk)
        files.append({"file": path.name, "size": size})
        for name, offsets in found.items():
            for off in sorted(offsets):
                hits[name].append({"file": path.name, "offset": off})
    return {
        "disc_dir": str(disc_dir),
        "files": files,
        "bytes": total_bytes,
        "hits": hits,
    }


def print_fonts(
    exe_result: dict,
    tree_result: dict | None,
    disc_content_result: dict | None,
    disc_raw_result: dict | None,
) -> None:
    print("Font name references in PRIMA2.EXE:")
    for name in FONT_NAMES:
        item = exe_result[name]
        ascii_hits = item["ascii"]
        utf16_hits = item["utf16le"]
        locations = ", ".join(
            f"0x{hit['offset']:x}({hit['section']})" for hit in ascii_hits
        )
        print(
            f"  {name:<14} ASCII {len(ascii_hits)}"
            + (f" [{locations}]" if locations else "")
            + f", UTF-16LE {len(utf16_hits)}"
        )
    if tree_result is not None:
        print(
            f"Extracted tree {tree_result['root']}: "
            f"{tree_result['files']:,} files / {tree_result['bytes']:,} bytes"
        )
        for name in FONT_NAMES:
            count = len(tree_result["hits"][name])
            print(f"  {name:<14} {count} hit(s)")
    if disc_content_result is not None:
        print(
            f"Disc file contents {disc_content_result['disc_dir']} "
            f"(manifest {disc_content_result['manifest']}): "
            f"{disc_content_result['files']:,} files / "
            f"{disc_content_result['bytes']:,} bytes"
        )
        for name in FONT_NAMES:
            count = len(disc_content_result["hits"][name])
            print(f"  {name:<14} {count} hit(s)")
    if disc_raw_result is not None:
        print(
            f"Raw CUE/BIN bytes {disc_raw_result['disc_dir']}: "
            f"{len(disc_raw_result['files'])} track(s) / "
            f"{disc_raw_result['bytes']:,} bytes "
            f"(includes ISO directory records)"
        )
        for name in FONT_NAMES:
            count = len(disc_raw_result["hits"][name])
            print(f"  {name:<14} {count} hit(s)")


def table_report(image: PEImage, name: str) -> dict:
    table = load_charset(image, name)
    spec = table.spec
    slots = []
    for index, block in enumerate(table.blocks):
        slot_raw = table.pointer_array_raw + 4 * index
        stored = image.read_u32(slot_raw)
        slots.append(
            {
                "index": index,
                "slot_raw": f"0x{slot_raw:x}",
                "pointer_va": f"0x{stored:x}",
                "block_raw": f"0x{block.raw_offset:x}",
                "chars": block.count,
                "terminator_index": block.terminator_index,
            }
        )
    # Absolute u32 references to the pointer-array base.  The pointer array
    # itself stores block pointers, so block pointers are checked below.
    array_va_bytes = spec.pointer_va.to_bytes(4, "little")
    array_refs = find_all(image.data, array_va_bytes)
    block_refs = []
    for block in table.blocks:
        refs = find_all(image.data, block.pointer_va.to_bytes(4, "little"))
        block_refs.append(
            {
                "index": block.index,
                "pointer_va": f"0x{block.pointer_va:x}",
                "refs": [
                    {
                        "offset": off,
                        "hex": f"0x{off:x}",
                        "section": (
                            image.section_for_offset(off).name
                            if image.section_for_offset(off)
                            else None
                        ),
                    }
                    for off in refs
                ],
            }
        )
    return {
        "name": name,
        "entry_count": len(table.entries),
        "pointer_array_raw": f"0x{table.pointer_array_raw:x}",
        "pointer_array_va": f"0x{table.pointer_array_va:x}",
        "pointer_terminator_raw": f"0x{table.pointer_terminator_raw:x}",
        "pointer_count": table.pointer_count,
        "blocks": slots,
        "array_va_references": [
            {
                "offset": off,
                "hex": f"0x{off:x}",
                "section": (
                    image.section_for_offset(off).name
                    if image.section_for_offset(off)
                    else None
                ),
            }
            for off in array_refs
        ],
        "block_pointer_references": block_refs,
        "block_body_start_raw": f"0x{table.blocks[0].raw_offset:x}",
        "block_body_end_raw": (
            f"0x{table.blocks[-1].raw_offset + spec.last_block_alloc:x}"
        ),
    }


def print_tables(reports: list[dict]) -> None:
    for report in reports:
        print(
            f"Table {report['name']}: {report['pointer_count']} pointers, "
            f"{report['entry_count']:,} chars"
        )
        print(
            f"  pointer array raw {report['pointer_array_raw']} / "
            f"VA {report['pointer_array_va']}, "
            f"NULL at raw {report['pointer_terminator_raw']}"
        )
        print(
            f"  block body raw {report['block_body_start_raw']}-"
            f"{report['block_body_end_raw']}"
        )
        print(
            f"  absolute references to array VA: "
            f"{len(report['array_va_references'])}"
        )
        for ref in report["array_va_references"]:
            print(f"    {ref['hex']} ({ref['section']})")
        self_refs = 0
        for block in report["block_pointer_references"]:
            if any(
                ref["section"] == ".data"
                and ref["offset"]
                == int(report["pointer_array_raw"], 16) + 4 * block["index"]
                for ref in block["refs"]
            ):
                self_refs += 1
        print(
            f"  block pointer slots verified: {self_refs}/{report['pointer_count']}"
        )


def find_pointer_runs(
    image: PEImage,
    *,
    delta: int,
    starts: set[int],
    min_run: int,
) -> list[dict]:
    start, end = image.file_backed_range(".data")
    runs: list[dict] = []
    current: list[tuple[int, int]] = []
    for off in range(start, end - 3, 4):
        value = image.read_u32(off)
        target = value - delta
        if target in starts:
            current.append((off, target))
        else:
            if len(current) >= min_run:
                runs.append(
                    {
                        "start_raw": current[0][0],
                        "slots": len(current),
                        "first_target": current[0][1],
                    }
                )
            current = []
    if len(current) >= min_run:
        runs.append(
            {
                "start_raw": current[0][0],
                "slots": len(current),
                "first_target": current[0][1],
            }
        )
    return runs


def string_ref_report(
    image: PEImage,
    *,
    min_len: int,
    deltas: list[int],
    min_run: int,
) -> dict:
    records = extract_strings(image, min_len=min_len)
    starts = {record.raw_offset: record for record in records}
    result = {"min_len": min_len, "candidate_count": len(records), "deltas": []}
    for delta in deltas:
        runs = find_pointer_runs(
            image, delta=delta, starts=set(starts), min_run=min_run
        )
        runs.sort(key=lambda item: (-item["slots"], item["start_raw"]))
        top = []
        for run in runs[:10]:
            record = starts[run["first_target"]]
            preview = (
                record.text[:40] if record.text is not None else record.sjis_hex[:40]
            )
            top.append(
                {
                    "start_raw": f"0x{run['start_raw']:x}",
                    "slots": run["slots"],
                    "first_target_raw": f"0x{run['first_target']:06x}",
                    "first_target_preview": preview,
                }
            )
        result["deltas"].append(
            {
                "delta": delta,
                "delta_hex": f"0x{delta:x}",
                "run_count": len(runs),
                "max_run": runs[0]["slots"] if runs else 0,
                "top_runs": top,
            }
        )
    return result


def print_string_refs(report: dict) -> None:
    print(
        f"Absolute u32 pointer runs over {report['candidate_count']:,} "
        f"string starts (min_len={report['min_len']}):"
    )
    for item in report["deltas"]:
        print(
            f"  delta {item['delta_hex']:>8}: max run {item['max_run']:>4}, "
            f"runs >= min {item['run_count']}"
        )
        for run in item["top_runs"][:3]:
            print(
                f"    {run['start_raw']}: {run['slots']} slots -> "
                f"{run['first_target_raw']} {run['first_target_preview']!r}"
            )


def table_check_failures(image: PEImage) -> list[str]:
    failures = []
    for name, expected_terminator in (("A", 0x136094), ("B", 0x136148)):
        table = load_charset(image, name)
        if len(table.entries) != 1834:
            failures.append(f"table {name}: {len(table.entries)} entries != 1834")
        if table.pointer_terminator_raw != expected_terminator:
            failures.append(
                f"table {name}: NULL at 0x{table.pointer_terminator_raw:x}, "
                f"expected 0x{expected_terminator:x}"
            )
        for block in table.blocks:
            slot = table.pointer_array_raw + 4 * block.index
            if image.read_u32(slot) != block.pointer_va:
                failures.append(
                    f"table {name} block {block.index}: pointer slot mismatch"
                )
    a = load_charset(image, "A")
    b = load_charset(image, "B")
    if a.chars != b.chars:
        failures.append("table A and B differ")
    return failures


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Probe PM2 font/charset/string references.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="PRIMA2.EXE")
    parser.add_argument(
        "--mode",
        choices=("all", "fonts", "tables", "strings"),
        default="all",
        help="probe to run (default all = fonts + tables)",
    )
    parser.add_argument(
        "--scan-dir",
        type=Path,
        help="extracted file tree to search for font names "
        "(default: directory containing the EXE)",
    )
    parser.add_argument(
        "--scan-disc",
        action="store_true",
        help="scan the content of all 1,041 manifest files in the CUE/BIN image",
    )
    parser.add_argument(
        "--scan-disc-raw",
        action="store_true",
        help="also scan raw Track 1-5 bytes (includes ISO directory records)",
    )
    parser.add_argument(
        "--manifest", type=Path, default=DEFAULT_MANIFEST, help="file manifest CSV"
    )
    parser.add_argument("--disc-dir", type=Path, default=DEFAULT_DISC_DIR)
    parser.add_argument(
        "--min-len", type=int, default=4, help="string min length for strings mode"
    )
    parser.add_argument(
        "--deltas",
        default=",".join(f"0x{value:x}" for value in DEFAULT_DELTAS),
        help="comma-separated pointer deltas for strings mode",
    )
    parser.add_argument(
        "--min-run", type=int, default=3, help="minimum consecutive pointer slots"
    )
    parser.add_argument("--json-out", type=Path, help="write a JSON report")
    parser.add_argument(
        "--check", action="store_true", help="assert the documented probe results"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report: dict = {"mode": args.mode}
    failures: list[str] = []
    try:
        image = PEImage.from_path(args.exe)
        report["exe"] = str(args.exe)
        report["headers"] = image.describe_headers()

        if args.mode in ("all", "fonts"):
            exe_fonts = scan_exe_fonts(image)
            report["exe_fonts"] = exe_fonts
            scan_dir = args.scan_dir or args.exe.resolve().parent
            tree = scan_tree_fonts(scan_dir)
            report["tree_fonts"] = tree
            disc_content = None
            disc_raw = None
            if args.scan_disc:
                disc_content = scan_disc_contents_fonts(
                    args.disc_dir, manifest_path=args.manifest
                )
                report["disc_content_fonts"] = disc_content
            if args.scan_disc_raw:
                disc_raw = scan_bin_files_fonts(args.disc_dir)
                report["disc_raw_fonts"] = disc_raw
            print_fonts(exe_fonts, tree, disc_content, disc_raw)
            for name in FONT_NAMES:
                ascii_count = len(exe_fonts[name]["ascii"])
                utf16_count = len(exe_fonts[name]["utf16le"])
                expected = 1 if name in USED_FONTS else 0
                if ascii_count != expected or utf16_count != 0:
                    failures.append(
                        f"{name}: EXE ASCII={ascii_count} UTF-16LE={utf16_count}, "
                        f"expected ASCII={expected} UTF-16LE=0"
                    )
                if name in UNUSED_FONTS:
                    tree_count = len(tree["hits"][name]) if tree else 0
                    if tree_count:
                        failures.append(
                            f"{name}: {tree_count} extracted-file hit(s)"
                        )
                    disc_count = (
                        len(disc_content["hits"][name]) if disc_content else 0
                    )
                    if disc_count:
                        failures.append(
                            f"{name}: {disc_count} disc-file-content hit(s)"
                        )

        if args.mode in ("all", "tables"):
            table_reports = [table_report(image, name) for name in ("A", "B")]
            report["tables"] = table_reports
            print_tables(table_reports)
            failures += table_check_failures(image)

        if args.mode == "strings":
            deltas = [int(item, 0) for item in args.deltas.split(",") if item.strip()]
            string_report = string_ref_report(
                image,
                min_len=args.min_len,
                deltas=deltas,
                min_run=args.min_run,
            )
            report["string_refs"] = string_report
            print_string_refs(string_report)

        report["failures"] = failures
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"wrote report -> {args.json_out}")

        if failures and args.check:
            print(f"FAIL ({len(failures)} problem(s))", file=sys.stderr)
            for failure in failures:
                print(f"  - {failure}", file=sys.stderr)
            return 1
        if failures:
            print(
                f"warning: {len(failures)} unexpected reference finding(s); "
                f"use --check to make them fatal",
                file=sys.stderr,
            )
        elif args.check:
            print("OK: font and charset reference probes match the documented results.")
        return 0
    except (PM2Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
