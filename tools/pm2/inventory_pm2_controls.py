#!/usr/bin/env python3
"""P0-9: inventory placeholders, control bytes and resource paths in PM2 text.

The P0-8 extractor deliberately keeps only NUL-separated runs that are valid,
control-free Shift-JIS.  Consequently the decoded JSONL has no embedded C0
bytes.  This tool records that fact and separately scans the raw .data NUL runs
that were *rejected*, so the control-byte inventory is not silently lost.

Unit classes (mutually exclusive, in priority order):

  resource_path  contains a backslash or a known asset extension (.BMP/.WAV/...)
  binary_fp      decode_ok = false (not really text)
  placeholder    printf-style tokens but no Japanese/CJK text
  japanese_text  has CJK (kanji/kana) -- the translatable pool
  ascii_label    remaining printable ASCII / digits / symbols

Output is opt-in: JSON/CSV paths are written only when requested.  The tool
never writes to PM3 databases or to the EXE.

Usage:
  python3 tools/pm2/inventory_pm2_controls.py
  python3 tools/pm2/inventory_pm2_controls.py --json-out /tmp/pm2_controls.json
  python3 tools/pm2/inventory_pm2_controls.py --csv-out /tmp/pm2_units_class.csv
  python3 tools/pm2/inventory_pm2_controls.py --check
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import (  # noqa: E402
    DEFAULT_EXE,
    DEFAULT_MANIFEST,
    PM2Error,
    PEImage,
    PLACEHOLDER_RE,
    extract_strings,
    is_strict_sjis,
)

DEFAULT_JSONL = Path(__file__).resolve().parents[2] / "data/text/pm2_text.jsonl"

# Single-letter %s/%d/%c are printf conversions; named script macros are >=2
# characters (e.g. %frstname).  Keep the two categories separate.
NAMED_MACRO_RE = re.compile(r"%[A-Za-z_][A-Za-z_0-9]{2,}")
ASSET_EXT_RE = re.compile(r"\.(BMP|WAV|MID|MIDI|DAT|EVX|ABP|MPG|AVI|TXT|INI|DLL|EXE)\b", re.I)
CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff01-\uff60]")

# Resource-path extensions seen in the EXE; everything else is treated as a
# punctuation dot inside dialogue rather than a file name.
KNOWN_ASSET_EXTS = (
    "bmp", "wav", "mid", "midi", "dat", "evx", "abp", "mpg", "avi", "txt", "ini", "dll", "exe"
)


def load_units(path: Path) -> list[dict]:
    if not path.exists():
        raise PM2Error(f"PM2 JSONL not found: {path} (run extract_pm2_strings.py first)")
    units = []
    with path.open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                units.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise PM2Error(f"{path}:{line_no}: invalid JSON: {exc}") from exc
    return units


def classify_unit(unit: dict) -> str:
    text = unit.get("text")
    if not unit.get("decode_ok") or text is None:
        return "binary_fp"
    upper = text.upper()
    if "\\" in text or "/" in text or ASSET_EXT_RE.search(upper):
        return "resource_path"
    if CJK_RE.search(text):
        return "japanese_text"
    if unit.get("placeholders"):
        return "placeholder"
    return "ascii_label"


def placeholder_signature(tokens: list[str]) -> tuple[str, ...]:
    """Ordered printf-token signature; order and width must survive translation."""
    return tuple(tokens)


def analyze_units(units: list[dict]) -> dict:
    token_counts: Counter[str] = Counter()
    token_positions: Counter[str] = Counter()
    named_macros: Counter[str] = Counter()
    classes: Counter[str] = Counter()
    multi_placeholder = 0
    class_rows: list[dict] = []

    for unit in units:
        kind = classify_unit(unit)
        classes[kind] += 1
        tokens = list(unit.get("placeholders") or [])
        token_counts.update(tokens)
        if len(tokens) > 1:
            multi_placeholder += 1
        for pos, token in enumerate(tokens):
            token_positions[f"{pos}:{token}"] += 1
        named_macros.update(NAMED_MACRO_RE.findall(unit.get("text") or ""))
        class_rows.append(
            {
                "seq": unit.get("seq"),
                "raw_offset": unit.get("raw_offset"),
                "class": kind,
                "text": unit.get("text"),
                "placeholders": tokens,
                "signature": "".join(placeholder_signature(tokens)),
            }
        )

    return {
        "unit_count": len(units),
        "class_counts": dict(classes.most_common()),
        "placeholder_total": sum(token_counts.values()),
        "placeholder_counts": dict(token_counts.most_common()),
        "placeholder_position_counts": dict(token_positions.most_common()),
        "units_with_multiple_placeholders": multi_placeholder,
        "named_macro_counts": dict(named_macros.most_common()),
        "rows": class_rows,
    }


def scan_raw_control_bytes(image: PEImage) -> dict:
    """Scan every NUL run in .data, including runs rejected by P0-8."""
    start, end = image.file_backed_range(".data")
    region = image.data[start:end]
    control_counts: Counter[int] = Counter()
    rejected_runs = 0
    rejected_bytes = 0
    examples: list[dict] = []
    run_start = 0
    while True:
        nul = region.find(b"\x00", run_start)
        run_end = nul if nul >= 0 else len(region)
        run = region[run_start:run_end]
        if run:
            controls = [b for b in run if b < 0x20 or b == 0x7F]
            if controls:
                control_counts.update(controls)
                rejected_runs += 1
                rejected_bytes += len(run)
                if not is_strict_sjis(run) and len(examples) < 20:
                    examples.append(
                        {
                            "raw_offset": f"0x{start + run_start:x}",
                            "len": len(run),
                            "controls": [f"0x{b:02x}" for b in controls[:8]],
                            "preview": run[:32].hex(),
                        }
                    )
        if nul < 0:
            break
        run_start = nul + 1

    return {
        "data_raw_range": [f"0x{start:x}", f"0x{end:x}"],
        "rejected_runs_with_controls": rejected_runs,
        "rejected_bytes_with_controls": rejected_bytes,
        "control_byte_counts": {
            f"0x{byte:02x}": count for byte, count in sorted(control_counts.items())
        },
        "examples": examples,
        "note": (
            "P0-8 decoded candidates are control-free by construction; these runs "
            "were rejected by the strict filter and are not translation units."
        ),
    }


def print_report(result: dict) -> None:
    units = result["units"]
    raw = result["raw_controls"]
    print(f"P0-8 units: {units['unit_count']:,}")
    print("unit classes:")
    for kind, count in units["class_counts"].items():
        print(f"  {kind:<15} {count:>7,}")
    print(f"placeholders: {units['placeholder_total']:,} token(s)")
    for token, count in list(units["placeholder_counts"].items())[:15]:
        print(f"  {token:>8} {count:>7,}")
    if units["named_macro_counts"]:
        print(f"named macros: {units['named_macro_counts']}")
    else:
        print("named macros: none (all printf-style, no %name script variables)")
    print(
        f"units with multiple placeholders: {units['units_with_multiple_placeholders']:,}"
    )
    print(
        "raw .data control-byte runs rejected by P0-8: "
        f"{raw['rejected_runs_with_controls']:,} run(s) / "
        f"{raw['rejected_bytes_with_controls']:,} bytes"
    )
    if raw["control_byte_counts"]:
        print("  " + ", ".join(
            f"{k} x{v}" for k, v in raw["control_byte_counts"].items()
        ))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="P0-9 PM2 control-code / resource-path inventory.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--jsonl", type=Path, default=DEFAULT_JSONL, help="P0-8 JSONL")
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="PRIMA2.EXE")
    parser.add_argument("--json-out", type=Path, help="write the full report as JSON")
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="omit the 8,682 per-unit rows from --json-out",
    )
    parser.add_argument("--csv-out", type=Path, help="write per-unit classes as CSV")
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail if decoded units contain controls or placeholders disagree with P0-8",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        units = load_units(args.jsonl)
        image = PEImage.from_path(args.exe)
        unit_report = analyze_units(units)
        raw_report = scan_raw_control_bytes(image)
        result = {
            "jsonl": str(args.jsonl),
            "exe": str(args.exe),
            "units": unit_report,
            "raw_controls": raw_report,
        }
        print_report(result)

        failures: list[str] = []
        if any(
            any(ord(c) < 0x20 or ord(c) == 0x7F for c in (u.get("text") or ""))
            for u in units
        ):
            failures.append("decoded units contain C0/DEL control characters")
        if unit_report["placeholder_total"] != 2534:
            failures.append(
                f"placeholder total {unit_report['placeholder_total']} != 2534 (P0-8)"
            )
        if unit_report["placeholder_counts"].get("%s") != 2444:
            failures.append("%s count differs from P0-8 (2444)")
        result["failures"] = failures
        if failures:
            print("FAIL:", "; ".join(failures), file=sys.stderr)

        if args.json_out:
            output = dict(result)
            if args.summary_only:
                output["units"] = {
                    key: value
                    for key, value in unit_report.items()
                    if key != "rows"
                }
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(
                json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            print(f"wrote report -> {args.json_out}")
        if args.csv_out:
            args.csv_out.parent.mkdir(parents=True, exist_ok=True)
            fields = ["seq", "raw_offset", "class", "text", "placeholders", "signature"]
            with args.csv_out.open("w", newline="", encoding="utf-8-sig") as fh:
                writer = csv.DictWriter(fh, fieldnames=fields)
                writer.writeheader()
                for row in unit_report["rows"]:
                    out = dict(row)
                    out["placeholders"] = "|".join(row["placeholders"])
                    writer.writerow(out)
            print(f"wrote classes -> {args.csv_out}")

        if args.check and failures:
            return 1
        return 0
    except (PM2Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
