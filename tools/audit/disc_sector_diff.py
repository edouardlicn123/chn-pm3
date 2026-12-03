#!/usr/bin/env python3
"""Full 2352-byte sector diff between original and patched Dreamcast disc dumps.

Maps differing absolute LBAs back to manifest file extents (and the hidden
Track-5 gap slots used by this project) without reusing write_dc_disc.py.
All defaults are relative to the project root derived from this file path.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import os
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SECT = 2352
USER = 16
USER_SIZE = 2048
TRACKS = [
    ("Track 1", 0, 450),
    ("Track 2", 450, 942),
    ("Track 3", 45000, 356764),
    ("Track 4", 401764, 792),
    ("Track 5", 402556, 146594),
]
DEFAULT_PREFIX = "Princess Maker Collection (Japan)"
GAP_LBA = 415346
GAP_SECTORS = 430
HIDDEN_SLOTS = [
    ("HIDDEN/NAMEIN", 831488, 6144),
    ("HIDDEN/_talk0", 843776, 6144),
    ("HIDDEN/_talk1", 849920, 4096),
    ("HIDDEN/_talk2", 854016, 10240),
]


def map_hidden(lba: int):
    for name, off, size in HIDDEN_SLOTS:
        start = GAP_LBA + off // USER_SIZE
        end = start + (size + USER_SIZE - 1) // USER_SIZE
        if start <= lba < end:
            return name
    return None


def load_manifest(path: Path):
    files = []
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["type"] != "FILE":
                continue
            lba = int(row["lba"])
            size = int(row["size"])
            nsect = (size + USER_SIZE - 1) // USER_SIZE
            files.append({
                "path": row["path"].lstrip("/").replace("\\", "/"),
                "lba": lba,
                "size": size,
                "end": lba + nsect,
            })
    files.sort(key=lambda x: x["lba"])
    return files, [x["lba"] for x in files]


def map_lba(lba: int, files, starts):
    i = bisect.bisect_right(starts, lba) - 1
    if i < 0:
        return None
    f = files[i]
    if lba < f["end"]:
        return f["path"]
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--orig", type=Path, default=ROOT / "reference/dc-game")
    ap.add_argument("--patched", type=Path, default=ROOT / "out/pm3-hant")
    ap.add_argument("--manifest", type=Path, default=ROOT / "data/file_manifest.csv")
    ap.add_argument("--expected", type=Path, default=ROOT / "work/patch-hant")
    ap.add_argument("--out", type=Path, default=ROOT / "work/dbg/sector-diff-hant.json")
    ap.add_argument("--extra", nargs="*", default=[],
                    help="额外视为预期改动的 manifest 相对路径（如 PRIMA2.EXE）")
    ap.add_argument("--prefix", default=DEFAULT_PREFIX,
                    help="track BIN filename prefix")
    args = ap.parse_args()

    files, starts = load_manifest(args.manifest)
    expected = {name for name, _, _ in HIDDEN_SLOTS}
    expected.add("HIDDEN/<gap>")
    for root, _, names in os.walk(args.expected):
        for n in names:
            rel = os.path.relpath(os.path.join(root, n), args.expected)
            expected.add(rel.replace("\\", "/"))
    expected.update(args.extra)

    diffs = []
    by_track = Counter()
    by_file = Counter()
    unexpected = Counter()
    user_diff_bytes = 0

    for label, base, nsect in TRACKS:
        name = f"{args.prefix} ({label}).bin"
        po = args.orig / name
        pp = args.patched / name
        if not (po.is_file() and pp.is_file()):
            raise SystemExit(f"missing track file: {name}")
        with open(po, "rb") as fo, open(pp, "rb") as fp:
            for idx in range(nsect):
                a = fo.read(SECT)
                b = fp.read(SECT)
                if len(a) != SECT or len(b) != SECT:
                    raise SystemExit(f"short read in {label} sector {idx}")
                if a == b:
                    continue
                abs_lba = base + idx
                rel = map_lba(abs_lba, files, starts) or map_hidden(abs_lba)
                if rel is None and GAP_LBA <= abs_lba < GAP_LBA + GAP_SECTORS:
                    rel = "HIDDEN/<gap>"     # 隐藏区其余容器，项目自有补丁范围
                ndiff = sum(x != y for x, y in zip(a[USER:USER + USER_SIZE],
                                                   b[USER:USER + USER_SIZE]))
                user_diff_bytes += ndiff
                diffs.append({
                    "track": label,
                    "sector": idx,
                    "lba": abs_lba,
                    "file": rel,
                    "user_diff_bytes": ndiff,
                })
                by_track[label] += 1
                if rel:
                    by_file[rel] += 1
                    if rel not in expected:
                        unexpected[rel] += 1
                else:
                    unexpected["<unmapped>"] += 1

    result = {
        "orig": str(args.orig),
        "patched": str(args.patched),
        "total_diff_sectors": len(diffs),
        "user_diff_bytes": user_diff_bytes,
        "by_track": dict(by_track),
        "by_file": dict(by_file.most_common()),
        "unexpected": dict(unexpected.most_common()),
        "unmapped_diffs": [d for d in diffs if d["file"] is None],
        "first_diffs": diffs[:40],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    print(f"total diff sectors: {len(diffs)}")
    print(f"user-area differing bytes: {user_diff_bytes}")
    print("by track:", dict(by_track))
    print(f"files changed: {len(by_file)}")
    for rel, n in by_file.most_common():
        print(f"  {rel:40s} {n:5d} sectors")
    print(f"unexpected changes: {sum(unexpected.values())}")
    for rel, n in unexpected.most_common(20):
        print(f"  UNEXPECTED {rel}: {n}")
    print(f"detail -> {args.out}")


if __name__ == "__main__":
    main()
