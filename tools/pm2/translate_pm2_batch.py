#!/usr/bin/env python3
"""Phase 2 helper: bulk-translate the PM2 todo rows through a local LLM.

The worklist has thousands of remaining rows, so the translation is produced
by a local model (the llm-call skill script) instead of by hand.  The driver
is deliberately strict, because a PM2 translation has to satisfy three hard
constraints at once:

  1. **character budget** - the two character tables hold 1,834 slots and
     there is no empty slot, so every Chinese character needs a slot.  The
     driver only accepts characters from an allow list (data/text/
     pm2_allowed_chars.txt) and refuses rows that would blow the budget.
  2. **placeholders** - %s / %4d tokens must survive with the same multiset.
  3. **length** - a translation may not be longer than the original field,
     because the strings have no relocation table.

Every accepted row is written to a batch JSONL (same format as
apply_pm2_zh_hant.py) and can be applied with:

    python3 tools/pm2/apply_pm2_zh_hant.py --input <batch>.jsonl \
        --exe reference/dc-game-extracted/PRIMA2.EXE

Usage:
    python3 tools/pm2/translate_pm2_batch.py --limit 200
    python3 tools/pm2/translate_pm2_batch.py --only-frequent --limit 200
    python3 tools/pm2/translate_pm2_batch.py --report-only
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import (  # noqa: E402
    DEFAULT_EXE,
    PEImage,
    PLACEHOLDER_RE,
    is_ascii,
    is_han,
    is_halfwidth_kana,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = PROJECT_ROOT / "data/text/pm2_text.sqlite3"
DEFAULT_ALLOWED = PROJECT_ROOT / "data/text/pm2_allowed_chars.txt"
DEFAULT_LLM = "/home/edo/.minimax/.builtin-skills/llm-call/scripts/llm_call.py"
DEFAULT_PYTHON = "/home/edo/.workbuddy/binaries/python/versions/3.13.12/bin/python3"

SYSTEM_PROMPT = (
    "你是《美少女夢工場 2》（Princess Maker 2，1996 年 PS 版育成遊戲）的繁體中文本地化譯者。"
    "譯者風格：忠實、簡潔、保留原文語氣與敬體，不要文雅化，不要加解釋。"
)


def load_allowed(path: Path) -> set[str]:
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    return {ch for ch in text if is_han(ch)}


def sjis_len(text: str) -> int:
    """Byte length of the text when encoded for the game (2 bytes per CJK)."""
    total = 0
    for ch in text:
        if is_ascii(ch):
            total += 1
        else:
            total += 2
    return total


def placeholders(text: str) -> list[str]:
    return PLACEHOLDER_RE.findall(text or "")


def load_rows(db: Path) -> list[dict]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            """
            SELECT t.seq AS seq, t.text_ja AS text_ja, t.zh_hant AS zh_hant,
                   u.raw_len AS raw_len
            FROM pm2_translation t JOIN pm2_units u ON u.seq = t.seq
            WHERE t.status = 'todo' AND t.text_ja IS NOT NULL AND t.text_ja <> ''
            ORDER BY t.seq
            """
        ).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def build_prompt(items: list[dict], allowed: list[str], glossary: dict[str, str]) -> str:
    lines = []
    for item in items:
        limit = item["byte_limit"]
        lines.append(f'{item["id"]}\t[{limit}]\t{item["text_ja"]}')
    body = "\n".join(lines)
    gloss = ""
    if glossary:
        pairs = "、".join(f"{k}={v}" for k, v in list(glossary.items())[:80])
        gloss = f"\n【術語對照】{pairs}\n"
    allowed_text = "".join(allowed)
    return (
        f"請把下列日文遊戲文本譯成繁體中文。{gloss}"
        f"\n【硬性規則】\n"
        f"1. 只准使用【允許用字】中的漢字，不得使用表外漢字；表內沒有合適字時請換同義的表內字。\n"
        f"2. 佔位符（%s、%4d 等）必須原樣保留，個數與順序都要一致。\n"
        f"3. 每行開頭 [N] 是該行譯文的位元組上限（漢字與假名算 2 位元組，ASCII 算 1 位元組），"
        f"譯文不得超過 N，寧短勿長。\n"
        f"4. 專有名詞、角色名、地名請用表內常用譯名，保持一致。\n"
        f"5. 只輸出 JSON 陣列，格式 [{{\"id\": 序號, \"zh\": \"譯文\"}}]，不要輸出任何其他文字。\n"
        f"\n【允許用字】{allowed_text}\n"
        f"\n【待譯文本】\n{body}"
    )


def call_llm(prompt: str, *, python: str, script: str, config: Path, model: str,
              timeout: float, max_tokens: int) -> str:
    cmd = [
        python, script, "--config", str(config), "--model", model,
        "--timeout", str(int(timeout)), "--max-tokens", str(max_tokens),
        "--temperature", "0.3", "--system", SYSTEM_PROMPT, "--prompt", prompt,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 30)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip()[-400:] or "llm call failed")
    return result.stdout


def parse_json_lines(text: str) -> list[dict]:
    cleaned = text.strip()
    cleaned = re.sub(r"^\s*```(?:json)?", "", cleaned)
    cleaned = re.sub(r"```\s*$", "", cleaned).strip()
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start < 0 or end < start:
        # fall back to one object per line
        out = []
        for line in cleaned.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out
    try:
        data = json.loads(cleaned[start:end + 1])
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def validate(item: dict, zh: str, allowed: set[str]) -> str | None:
    """Return an error message, or None when the translation is acceptable."""
    if not zh:
        return "empty"
    if zh.startswith("[") and zh.endswith("]"):
        return "looks like json"
    want = sorted(placeholders(item["text_ja"]))
    got = sorted(placeholders(zh))
    if want != got:
        return f"placeholder {want} != {got}"
    if sjis_len(zh) > item["byte_limit"]:
        return f"too long ({sjis_len(zh)} > {item['byte_limit']})"
    for ch in zh:
        if is_han(ch) and ch not in allowed:
            return f"character {ch!r} not allowed"
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--allowed", type=Path, default=DEFAULT_ALLOWED)
    ap.add_argument("--out", type=Path, required=True,
                    help="batch JSONL to write")
    ap.add_argument("--report", type=Path, default=None)
    ap.add_argument("--limit", type=int, default=100, help="max unique texts")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--batch-lines", type=int, default=24)
    ap.add_argument("--batch-chars", type=int, default=1400)
    ap.add_argument("--model", default="minimax/MiniMax-M3.1-Flash")
    ap.add_argument("--config", type=Path, default=Path("/tmp/pm2-llm.yaml"))
    ap.add_argument("--python", default=DEFAULT_PYTHON)
    ap.add_argument("--script", default=DEFAULT_LLM)
    ap.add_argument("--timeout", type=float, default=180.0)
    ap.add_argument("--max-tokens", type=int, default=8000)
    ap.add_argument("--only-frequent", action="store_true",
                    help="only translate texts that appear at least twice")
    ap.add_argument("--min-frequency", type=int, default=2)
    ap.add_argument("--report-only", action="store_true",
                    help="only write the report, do not call the model")
    args = ap.parse_args()

    allowed = load_allowed(args.allowed)
    if not allowed:
        print(f"error: allow list empty or missing: {args.allowed}", file=sys.stderr)
        return 2

    rows = load_rows(args.db)
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(row["text_ja"], []).append(row)

    freq = {text: len(items) for text, items in groups.items()}
    candidates = [
        (text, items) for text, items in groups.items()
        if freq[text] >= (args.min_frequency if args.only_frequent else 1)
    ]
    candidates.sort(key=lambda pair: (-freq[pair[0]], pair[1][0]["seq"]))

    # Build the per-text work items (the byte limit is the tightest field).
    items: list[dict] = []
    for text, group in candidates:
        limit = min(int(r["raw_len"]) for r in group)
        items.append({
            "id": len(items) + 1,
            "text_ja": text,
            "byte_limit": limit,
            "rows": [r["seq"] for r in group],
            "frequency": len(group),
        })
    items = items[: args.limit]

    if not items:
        print("nothing to translate")
        return 0

    # Batch by line count and source size.
    batches: list[list[dict]] = []
    current: list[dict] = []
    chars = 0
    for item in items:
        size = len(item["text_ja"])
        if current and (len(current) >= args.batch_lines or chars + size > args.batch_chars):
            batches.append(current)
            current = []
            chars = 0
        current.append(item)
        chars += size
    if current:
        batches.append(current)

    if args.report_only:
        print(f"{len(items)} texts in {len(batches)} batches, "
              f"covering {sum(i['frequency'] for i in items)} rows")
        return 0

    allowed_list = sorted(allowed)
    results: dict[int, str] = {}
    failures: dict[int, str] = {}
    lock = threading.Lock()

    def run_batch(batch: list[dict]) -> None:
        prompt = build_prompt(batch, allowed_list, {})
        try:
            raw = call_llm(prompt, python=args.python, script=args.script,
                           config=args.config, model=args.model,
                           timeout=args.timeout, max_tokens=args.max_tokens)
        except Exception as exc:  # network / parse failures
            with lock:
                for item in batch:
                    failures[item["id"]] = f"call failed: {exc}"
            return
        parsed = parse_json_lines(raw)
        by_id = {}
        for obj in parsed:
            if isinstance(obj, dict) and "id" in obj:
                try:
                    by_id[int(obj["id"])] = str(obj.get("zh") or "")
                except (TypeError, ValueError):
                    continue
        with lock:
            for item in batch:
                zh = by_id.get(item["id"], "")
                error = validate(item, zh, allowed)
                if error:
                    failures[item["id"]] = error
                else:
                    results[item["id"]] = zh

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(run_batch, batch) for batch in batches]
        done = 0
        for future in as_completed(futures):
            future.result()
            done += 1
            print(f"  batch {done}/{len(batches)}", flush=True)

    # Expand the accepted translations back to every row that uses the text.
    out_lines = []
    new_chars: set[str] = set()
    for item in items:
        zh = results.get(item["id"])
        if not zh:
            continue
        for seq in item["rows"]:
            out_lines.append(json.dumps({"seq": seq, "zh_hant": zh},
                                        ensure_ascii=False))
        new_chars |= {ch for ch in zh if is_han(ch)}

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(out_lines) + ("\n" if out_lines else ""),
                        encoding="utf-8")

    report = {
        "unique_texts": len(items),
        "rows_covered": sum(i["frequency"] for i in items),
        "accepted_texts": len(results),
        "accepted_rows": len(out_lines),
        "failed_texts": len(failures),
        "failure_reasons": {},
        "new_han_chars": len(new_chars),
        "out": str(args.out),
    }
    counter: dict[str, int] = {}
    for reason in failures.values():
        key = reason.split("(")[0].strip() if "too long" in reason else reason
        counter[key] = counter.get(key, 0) + 1
    report["failure_reasons"] = counter
    report_path = args.report or args.out.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
