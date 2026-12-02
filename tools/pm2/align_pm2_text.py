#!/usr/bin/env python3
"""Phase 2 preparation: content-based PM2 Japanese <-> DOS Chinese alignment.

This tool does NOT translate anything and does NOT write to pm_text.sqlite3.
It only proposes one-to-one candidate pairs from the extracted PM2 units
(P0-8 JSONL) and the DOS Chinese script (dos_text.jsonl).  Every proposal is a
hypothesis for human review, with a score and the shared-Hanzi evidence.

Why content matching and not sequence alignment: the DOS release and the DC
release of PM2 are different editions/scripts.  The existing PM3 matcher
deliberately keeps DOS at strict检索 and does not sequence-align it.  Here we
use a Hanzi bigram inverted index plus a conservative score so that only
textually similar lines are proposed.

Scoring (0..1):
  0.55 * Jaccard(Hanzi sets, after a small JP->TC fold)
  0.25 * overlap of Hanzi bigrams (relative to the shorter side)
  0.10 * placeholder-signature agreement
  0.10 * length-ratio agreement
A candidate must also share at least --min-shared Hanzi.  Assignment is greedy
over all scores descending, one-to-one on both sides.

Usage:
  python3 tools/pm2/align_pm2_text.py --out /tmp/pm2_align.jsonl --stats-json /tmp/pm2_align_stats.json
  python3 tools/pm2/align_pm2_text.py --min-score 0.65 --min-shared 5
  python3 tools/pm2/align_pm2_text.py --show 20
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import PM2Error  # noqa: E402
from inventory_pm2_controls import classify_unit  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PM2_JSONL = ROOT / "data/text/pm2_text.jsonl"
DEFAULT_DOS_JSONL = ROOT / "data/text/dos_text.jsonl"

HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
KANA_RE = re.compile(r"[\u3040-\u30ff]")
PLACEHOLDER_RE = re.compile(r"%[-+ #0-9.]*[sdicuoxXfFeEgGp%]")
SCRIPT_MARKER_RE = re.compile(
    r"(@|\$|(=)|\bIF\s*\(|\bTBL[A-Z]|\[[0-9]+\]|SCDNM|GN\$|^\s*[.])"
)

# Minimal, explicit shinjitai -> traditional fold.  Not a full OpenCC map; it
# only normalises common glyph differences that would otherwise hide a match.
JP_TC_FOLD = str.maketrans(
    {
        "学": "學", "実": "實", "剣": "劍", "楽": "樂", "戦": "戰", "関": "關",
        "気": "氣", "収": "收", "変": "變", "会": "會", "国": "國", "図": "圖",
        "対": "對", "体": "體", "転": "轉", "当": "當", "応": "應", "画": "畫",
        "数": "數", "断": "斷", "続": "續", "経": "經", "録": "錄", "鉄": "鐵",
        "験": "驗", "歳": "歲", "児": "兒", "満": "滿", "乗": "乘", "豊": "豐",
        "塩": "鹽",
    }
)


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(JP_TC_FOLD)


def han_set(text: str) -> frozenset[str]:
    return frozenset(HAN_RE.findall(normalize(text)))


def han_bigrams(text: str) -> frozenset[str]:
    seq = "".join(HAN_RE.findall(normalize(text)))
    return frozenset(seq[i : i + 2] for i in range(len(seq) - 1))


def placeholder_signature(text: str) -> tuple[str, ...]:
    return tuple(PLACEHOLDER_RE.findall(text))


def is_translatable_pm2(unit: dict) -> bool:
    if not unit.get("decode_ok") or not unit.get("text"):
        return False
    if classify_unit(unit) in ("resource_path", "binary_fp", "ascii_label"):
        return False
    text = unit["text"]
    return bool(han_set(text) or KANA_RE.search(text))


def is_dos_dialogue(unit: dict) -> bool:
    text = unit.get("text") or ""
    return (
        unit.get("kind") == "dialogue"
        and bool(unit.get("has_cjk"))
        and bool(text)
        and not SCRIPT_MARKER_RE.search(text)
        and bool(han_set(text))
    )


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        for no, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise PM2Error(f"{path}:{no}: {exc}") from exc
    return rows


def build_index(dos: list[dict]) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    by_bigram: dict[str, list[int]] = defaultdict(list)
    by_han: dict[str, list[int]] = defaultdict(list)
    for idx, unit in enumerate(dos):
        for gram in han_bigrams(unit["text"]):
            by_bigram[gram].append(idx)
        for char in han_set(unit["text"]):
            by_han[char].append(idx)
    return dict(by_bigram), dict(by_han)


def score_pair(ja: str, zh: str, *, ja_han, zh_han, ja_grams, zh_grams) -> tuple[float, int]:
    shared = len(ja_han & zh_han)
    if not shared:
        return 0.0, 0
    dice = shared / (len(ja_han) + len(zh_han) - shared)
    gram_shared = len(ja_grams & zh_grams)
    gram_overlap = gram_shared / max(1, min(len(ja_grams), len(zh_grams)))
    sig_ja, sig_zh = placeholder_signature(ja), placeholder_signature(zh)
    if sig_ja or sig_zh:
        sig_score = 1.0 if sig_ja == sig_zh else 0.0
    else:
        sig_score = 1.0
    len_a, len_b = len(ja), len(zh)
    len_score = min(len_a, len_b) / max(len_a, len_b) if max(len_a, len_b) else 1.0
    score = 0.55 * dice + 0.25 * gram_overlap + 0.10 * sig_score + 0.10 * len_score
    return round(score, 4), shared


def align(
    pm2: list[dict],
    dos: list[dict],
    *,
    min_score: float,
    min_shared: int,
    max_candidates: int,
) -> dict:
    dos = [u for u in dos if is_dos_dialogue(u)]
    by_bigram, by_han = build_index(dos)
    dos_han = [han_set(u["text"]) for u in dos]
    dos_grams = [han_bigrams(u["text"]) for u in dos]
    proposals: list[tuple[float, int, dict]] = []
    candidate_pool = 0
    scored_pool = 0

    for unit in pm2:
        if not is_translatable_pm2(unit):
            continue
        text = unit["text"]
        ja_han, ja_grams = han_set(text), han_bigrams(text)
        if not ja_han:
            continue
        hits: Counter[int] = Counter()
        for gram in ja_grams:
            hits.update(by_bigram.get(gram, ()))
        for char in ja_han:
            hits.update(by_han.get(char, ()))
        if len(hits) > max_candidates:
            hits = Counter(dict(hits.most_common(max_candidates)))
        candidate_pool += len(hits)
        local: list[tuple[float, int, int]] = []
        for idx in hits:
            score, shared = score_pair(
                text, dos[idx]["text"],
                ja_han=ja_han, zh_han=dos_han[idx],
                ja_grams=ja_grams, zh_grams=dos_grams[idx],
            )
            if shared >= min_shared and score >= min_score:
                local.append((score, shared, idx))
        scored_pool += len(local)
        local.sort(reverse=True)
        for score, shared, idx in local[:3]:
            proposals.append(
                (
                    score,
                    shared,
                    {
                        "pm2_seq": unit["seq"],
                        "raw_offset": f"0x{unit['raw_offset']:x}",
                        "text_ja": text,
                        "dos_file": dos[idx].get("file"),
                        "dos_seq": dos[idx].get("seq"),
                        "text_zh": dos[idx]["text"],
                        "score": score,
                        "shared_hanzi": shared,
                        "confidence": (
                            "high" if score >= 0.75 and shared >= 6
                            else "medium" if score >= 0.65
                            else "low"
                        ),
                        "method": "han_bigram_index",
                        "status": "proposed",
                    },
                )
            )

    proposals.sort(key=lambda item: (-item[0], -item[1], item[2]["pm2_seq"]))
    used_pm2: set[int] = set()
    used_dos: set[tuple[str, int]] = set()
    assigned: list[dict] = []
    rejected: list[dict] = []
    for score, shared, row in proposals:
        key = (row["dos_file"], row["dos_seq"])
        if row["pm2_seq"] in used_pm2 or key in used_dos:
            continue
        used_pm2.add(row["pm2_seq"])
        used_dos.add(key)
        row["status"] = "matched"
        assigned.append(row)
    rejected = [row for _s, _c, row in proposals if row["status"] == "proposed"]

    translatable = sum(1 for u in pm2 if is_translatable_pm2(u))
    return {
        "assigned": assigned,
        "rejected_alternatives": rejected,
        "stats": {
            "pm2_units": len(pm2),
            "pm2_translatable": translatable,
            "dos_units": len(dos),
            "dos_dialogue_units": len(dos),
            "candidate_pool": candidate_pool,
            "scored_pairs": scored_pool,
            "proposal_count": len(proposals),
            "assigned_count": len(assigned),
            "confidence_counts": dict(Counter(r["confidence"] for r in assigned)),
            "coverage_pct": round(100.0 * len(assigned) / translatable, 2) if translatable else 0.0,
            "min_score": min_score,
            "min_shared": min_shared,
            "max_candidates": max_candidates,
        },
    }


def print_summary(result: dict, *, show: int) -> None:
    stats = result["stats"]
    print(f"PM2 units: {stats['pm2_units']:,}, translatable: {stats['pm2_translatable']:,}")
    print(f"DOS dialogue candidates: {stats['dos_dialogue_units']:,}")
    print(
        f"candidate pool {stats['candidate_pool']:,} -> scored {stats['scored_pairs']:,} "
        f"-> proposals {stats['proposal_count']:,} -> assigned {stats['assigned_count']:,}"
    )
    print(
        f"coverage of translatable PM2 units: {stats['coverage_pct']}% "
        f"(min_score={stats['min_score']}, min_shared={stats['min_shared']})"
    )
    for row in result["assigned"][:show]:
        print(
            f"  [{row['score']:.3f}/{row['shared_hanzi']}] "
            f"PM2 {row['raw_offset']} {row['text_ja'][:48]!r}\n"
            f"       DOS {row['dos_file']}#{row['dos_seq']} {row['text_zh'][:48]!r}"
        )


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Propose PM2 Japanese <-> DOS Chinese content matches (no translation).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--pm2-jsonl", type=Path, default=DEFAULT_PM2_JSONL)
    parser.add_argument("--dos-jsonl", type=Path, default=DEFAULT_DOS_JSONL)
    parser.add_argument("--min-score", type=float, default=0.55)
    parser.add_argument("--min-shared", type=int, default=4)
    parser.add_argument("--max-candidates", type=int, default=300)
    parser.add_argument("--out", type=Path, help="write assigned matches as JSONL")
    parser.add_argument("--alternatives-out", type=Path, help="write unassigned proposals as JSONL")
    parser.add_argument("--stats-json", type=Path, help="write alignment statistics as JSON")
    parser.add_argument("--show", type=int, default=10, help="print N examples (default 10)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = align(
            load_jsonl(args.pm2_jsonl),
            load_jsonl(args.dos_jsonl),
            min_score=args.min_score,
            min_shared=args.min_shared,
            max_candidates=args.max_candidates,
        )
        print_summary(result, show=max(0, args.show))
        if args.out:
            write_jsonl(args.out, result["assigned"])
            print(f"wrote {len(result['assigned']):,} matches -> {args.out}")
        if args.alternatives_out:
            write_jsonl(args.alternatives_out, result["rejected_alternatives"])
            print(
                f"wrote {len(result['rejected_alternatives']):,} alternatives "
                f"-> {args.alternatives_out}"
            )
        if args.stats_json:
            args.stats_json.parent.mkdir(parents=True, exist_ok=True)
            args.stats_json.write_text(
                json.dumps(result["stats"], ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"wrote stats -> {args.stats_json}")
        return 0
    except (PM2Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
