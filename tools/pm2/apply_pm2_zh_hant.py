#!/usr/bin/env python3
"""Apply Traditional Chinese translations to data/text/pm2_text.sqlite3.

Input is JSONL with at least {"seq": <int>, "zh_hant": "<str>"}.
Optional fields: status, note. Default status for non-empty zh_hant is "draft".

Validation:
- seq must exist in pm2_translation
- rows with status keep/resource_path/ascii_label/binary_fp are rejected
- placeholder tokens (pipe list in DB) must appear with same multiset/count
- zh_hant must not be empty unless --allow-empty

Usage:
  python3 tools/pm2/apply_pm2_zh_hant.py --input batch.jsonl --dry-run
  python3 tools/pm2/apply_pm2_zh_hant.py --input batch.jsonl
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "data/text/pm2_text.sqlite3"
sys.path.insert(0, str(Path(__file__).resolve().parent))


def load_rows(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as e:
                raise SystemExit(f"{path}:{i}: invalid JSON: {e}")
            if "seq" not in obj or "zh_hant" not in obj:
                raise SystemExit(f"{path}:{i}: missing seq/zh_hant")
            rows.append(obj)
    return rows


def ph_tokens(ph: str) -> list[str]:
    return [p for p in (ph or "").split("|") if p]


class FitChecker:
    """Check that a translation still fits into the original string field.

    PM2 strings have no relocation table, so a translation may not be longer
    than the Japanese original plus the NUL gap that follows it.  The check
    needs the EXE (for the byte layout), so it is optional.
    """

    def __init__(self, exe: Path | None) -> None:
        self.ok = False
        self.rows: dict[int, tuple[int, int, int]] = {}
        if exe is None or not Path(exe).exists():
            return
        from pm2_common import DEFAULT_EXE, PEImage, load_charset  # noqa: F401

        self.image = PEImage.from_path(exe)
        data = Path(exe).read_bytes()
        section = self.image.section(".data")
        self.limit = section.raw_offset + section.raw_size
        self.data = data
        self.ok = True

    def field(self, seq: int, raw_offset: int, raw_len: int) -> tuple[int, int]:
        """Return (usable bytes, gap bytes) for the string."""
        pos = raw_offset + raw_len + 1
        gap = 0
        while pos + gap < self.limit and self.data[pos + gap] == 0:
            gap += 1
        return raw_len, gap

    def fits(self, seq: int, raw_offset: int, raw_len: int, encoded: bytes) -> bool:
        if not self.ok:
            return True
        length, gap = self.field(seq, raw_offset, raw_len)
        return len(encoded) <= length + gap


def count_tokens(text: str, tokens: list[str]) -> dict[str, int]:
    # Count non-overlapping occurrences for each token string.
    # For our tokens (%s, %d, %02d etc.) simple count is fine.
    return {t: text.count(t) for t in tokens}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-empty", action="store_true")
    ap.add_argument("--status", default=None, help="override status for applied rows")
    ap.add_argument("--exe", type=Path, default=None,
                    help="PRIMA2.EXE; enables the length/fit check")
    ap.add_argument("--allow-overflow", action="store_true",
                    help="accept translations that do not fit into the original field")
    args = ap.parse_args()

    rows = load_rows(args.input)
    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    existing = {
        r["seq"]: r
        for r in cur.execute(
            "SELECT seq, class, placeholders, status, text_ja, raw_offset "
            "FROM pm2_translation"
        ).fetchall()
    }
    unit_len = {
        r["seq"]: r["raw_len"]
        for r in cur.execute("SELECT seq, raw_len FROM pm2_units").fetchall()
    }
    checker = FitChecker(args.exe)

    errors = []
    updates = []
    for obj in rows:
        seq = int(obj["seq"])
        zh = obj["zh_hant"]
        if seq not in existing:
            errors.append(f"seq {seq}: not in pm2_translation")
            continue
        row = existing[seq]
        if row["status"] == "keep":
            errors.append(f"seq {seq}: status=keep, refusing to overwrite")
            continue
        if row["class"] not in ("japanese_text", "placeholder"):
            errors.append(f"seq {seq}: class={row['class']} not translatable")
            continue
        if not zh and not args.allow_empty:
            errors.append(f"seq {seq}: empty zh_hant")
            continue
        tokens = ph_tokens(row["placeholders"])
        if tokens:
            want = count_tokens(" ".join(tokens), tokens)  # multiset by token type
            # Better: count each token's expected occurrences from the pipe list
            want = {}
            for t in tokens:
                want[t] = want.get(t, 0) + 1
            got = {t: zh.count(t) for t in want}
            if want != got:
                errors.append(
                    f"seq {seq}: placeholder mismatch want={want} got={got} ja={row['text_ja']!r} zh={zh!r}"
                )
                continue
        if checker.ok and not args.allow_overflow:
            raw_len = unit_len.get(seq)
            raw_offset = row["raw_offset"]
            if raw_len is not None and raw_offset is not None:
                encoded_len = sum(
                    1 if ord(ch) <= 0x7F else 2 for ch in zh
                )
                if not checker.fits(seq, raw_offset, raw_len, b"\x00" * encoded_len):
                    errors.append(
                        f"seq {seq}: translation does not fit "
                        f"({encoded_len} bytes, field {raw_len} + gap) zh={zh!r}"
                    )
                    continue
        status = args.status or obj.get("status") or ("draft" if zh else row["status"])
        note = obj.get("note", None)
        updates.append((zh, status, note, seq))

    if errors:
        print(f"ERRORS: {len(errors)}")
        for e in errors[:50]:
            print(" ", e)
        if len(errors) > 50:
            print(f"  ... {len(errors)-50} more")
        con.close()
        return 1

    print(f"validated: {len(updates)} rows")
    if args.dry_run:
        for zh, status, note, seq in updates[:10]:
            print(f"  seq={seq} status={status} zh={zh[:40]!r}")
        con.close()
        return 0

    for zh, status, note, seq in updates:
        if note is None:
            cur.execute(
                "UPDATE pm2_translation SET zh_hant=?, status=? WHERE seq=?",
                (zh, status, seq),
            )
        else:
            cur.execute(
                "UPDATE pm2_translation SET zh_hant=?, status=?, note=? WHERE seq=?",
                (zh, status, note, seq),
            )
    con.commit()
    print(f"applied: {len(updates)} rows")
    con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
