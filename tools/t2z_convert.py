#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""繁盘译文整理（devdocs/007 Step 1）。

盘点全部译文并做繁体化校验：
  * units.zh_hant / hidden_seg_map.zh_hant（DB 译文）
  * exe_labels.json（EXE 标签）/ ui_labels.json（隐藏区 UI 标签）
  * patch_hidden_talk.py 的 NAMEIN/EQ 覆盖常量（只读扫描）

规则：
  1. 真·简体专用字 = 汉字 ∉ 繁盘冻结集（标准表 ∪ 日语残留 ∪ 例外）。
     出现即用 OpenCC s2tw 逐字转换，转换后必须落入冻结集，否则报错。
  2. 自定义词条（data/text/t2z_phrases.json）按最长优先字面替换。
  3. 允许字内的异体建议（如 了→瞭、台→臺、污→汙）只输出报告，不自动改，
     避免 OpenCC 单字规则把「只能」错改成「隻能」。
  4. ESC 控制序列整段跳过，绝不转换。

默认 dry-run；--apply 时先备份 DB 与标签文件，再事务写入，
差异报告存 work/t2z-report-<date>/。
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from charset_lib import build_charset  # noqa: E402
from config import load_config  # noqa: E402
from gft_slots import _is_kanji  # noqa: E402

ESC_RE = re.compile(r"(\x1b[^\x1b]*)")


def split_runs(text: str) -> List[str]:
    """偶数下标为可转换文本，奇数下标为 ESC 控制段。"""
    return ESC_RE.split(text)


def only_han(text: str) -> str:
    return "".join(c for c in text if _is_kanji(c))


class Converter:
    def __init__(self, allowed: set, phrases: Dict[str, str]):
        import opencc
        self.cc = opencc.OpenCC("s2tw")
        self.t2s = opencc.OpenCC("t2s")
        self.allowed = allowed
        self.phrases = sorted(phrases.items(), key=lambda kv: -len(kv[0]))
        self.bad_seen: Counter = Counter()
        self.converted: Counter = Counter()
        self.unresolved: Counter = Counter()

    def _convert_run(self, run: str) -> str:
        for old, new in self.phrases:
            if old in run:
                run = run.replace(old, new)
        out = []
        for ch in run:
            if _is_kanji(ch) and ch not in self.allowed:
                self.bad_seen[ch] += 1
                new = self.cc.convert(ch)
                if not new or not all(c in self.allowed for c in new
                                     if _is_kanji(c)):
                    self.unresolved[ch] += 1
                else:
                    self.converted[ch] += 1
                out.append(new)
            else:
                out.append(ch)
        return "".join(out)

    def convert(self, text: str) -> str:
        parts = split_runs(text)
        for i in range(0, len(parts), 2):
            parts[i] = self._convert_run(parts[i])
        return "".join(parts)

    def to_simplified(self, text: str) -> str:
        parts = split_runs(text)
        for i in range(0, len(parts), 2):
            parts[i] = self.t2s.convert(parts[i])
        return "".join(parts)

    def suggest_variants(self, text: str) -> List[Tuple[str, str]]:
        """同长度 diff：允许字里可被 s2tw 改写的异体，仅提示不应用。"""
        pairs: List[Tuple[str, str]] = []
        parts = split_runs(text)
        for i in range(0, len(parts), 2):
            run = parts[i]
            conv = self.cc.convert(run)
            if conv != run and len(conv) == len(run):
                for a, b in zip(run, conv):
                    if a != b and _is_kanji(a) and a in self.allowed:
                        pairs.append((a, b))
        return pairs


def iter_fields(root: Path, db: Path):
    """产出 (field, key, text) — 读取 DB 与两套标签。"""
    with sqlite3.connect(db) as con:
        for unit_id, text in con.execute(
                "SELECT unit_id, zh_hant FROM units "
                "WHERE zh_hant IS NOT NULL AND zh_hant != ''"):
            yield "units", unit_id, text
        for rid, text in con.execute(
                "SELECT id, zh_hant FROM hidden_seg_map "
                "WHERE zh_hant IS NOT NULL AND zh_hant != ''"):
            yield "hidden", rid, text
    for name in ("exe_labels.json", "ui_labels.json"):
        path = root / "data/text" / name
        if not path.exists():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for key, value in data.get("labels", {}).items():
            yield name, key, value
        for key, value in data.get("placeholder_fixes", {}).items():
            yield name, f"fix:{key}", value


def scan_talk_overrides() -> Dict[int, str]:
    """只读导入 patch_hidden_talk，收集覆盖常量里的译文。"""
    try:
        import patch_hidden_talk as pht
    except Exception as exc:  # 缺依赖时不阻断主流程
        print(f"[warn] 无法导入 patch_hidden_talk: {exc}", file=sys.stderr)
        return {}
    out: Dict[int, str] = {}
    for name in ("NAMEIN_OVERRIDES",):
        for seg, text in getattr(pht, name, {}).items():
            out[f"{name}:{seg}"] = text
    for container, segs in getattr(pht, "EQ_OVERRIDES", {}).items():
        for seg, text in segs.items():
            out[f"EQ:{container}:{seg}"] = text
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="繁盘译文整理（db->t2z）")
    ap.add_argument("--db", default=None)
    ap.add_argument("--report-dir", default=None)
    ap.add_argument("--phrases", default=None)
    ap.add_argument("--apply", action="store_true", help="写回 DB 与标签")
    args = ap.parse_args()

    cfg = load_config()
    db = Path(args.db) if args.db else cfg.path(cfg.db)
    report_dir = Path(args.report_dir) if args.report_dir else \
        cfg.root / f"work/t2z-report-{date.today().isoformat()}"
    phrases_path = Path(args.phrases) if args.phrases else \
        cfg.root / "data/text/t2z_phrases.json"

    cs = build_charset(cfg.root, db,
                       cfg.root / "data/text/refs/tc_zhangyong1979.txt",
                       cfg.root / "data/text/reserved_chars.txt")
    allowed = cs.char_set
    phrases = json.loads(phrases_path.read_text(encoding="utf-8"))["phrases"]
    conv = Converter(allowed, phrases)

    changes: List[Tuple[str, object, str, str]] = []
    suggestions: Counter = Counter()
    suggestion_samples: Dict[Tuple[str, str], str] = {}
    field_stats: Dict[str, Dict[str, int]] = defaultdict(
        lambda: {"rows": 0, "changed": 0})

    for field, key, text in iter_fields(cfg.root, db):
        field_stats[field]["rows"] += 1
        new = conv.convert(text)
        if new != text:
            field_stats[field]["changed"] += 1
            changes.append((field, key, text, new))
        for a, b in conv.suggest_variants(text):
            suggestions[(a, b)] += 1
            suggestion_samples.setdefault((a, b), text.replace("\n", " ")[:60])

    talk = scan_talk_overrides()
    talk_bad: List[Tuple[str, str]] = []
    for name, text in talk.items():
        new = conv.convert(text)
        if new != text:
            talk_bad.append((name, text))

    # ------------------------------------------------------------------
    report_dir.mkdir(parents=True, exist_ok=True)
    with open(report_dir / "diff.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["field", "key", "old", "new"])
        for row in changes:
            w.writerow(row)
    with open(report_dir / "suggestions.csv", "w", newline="",
              encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["char", "suggested", "count", "sample"])
        for (a, b), n in suggestions.most_common():
            w.writerow([a, b, n, suggestion_samples[(a, b)]])

    summary = {
        "date": date.today().isoformat(),
        "allowed_chars": len(allowed),
        "rows_scanned": sum(s["rows"] for s in field_stats.values()),
        "rows_changed": len(changes),
        "fields": dict(field_stats),
        "true_simplified_seen": dict(conv.bad_seen),
        "converted": dict(conv.converted),
        "unresolved": dict(conv.unresolved),
        "variant_suggestions": len(suggestions),
        "talk_override_changes": len(talk_bad),
        "applied": bool(args.apply),
    }
    (report_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        f"# 繁盘译文整理报告 {summary['date']}",
        "",
        f"- 扫描行数: {summary['rows_scanned']}",
        f"- 变更行数: {summary['rows_changed']}",
        f"- 真·简体专用字（出现）: {summary['true_simplified_seen'] or '无'}",
        f"- 已转换字: {summary['converted'] or '无'}",
        f"- 未解决: {summary['unresolved'] or '无'}",
        f"- 异体建议（未自动应用）: {summary['variant_suggestions']} 种，见 suggestions.csv",
        f"- NAMEIN/EQ 覆盖常量需改: {summary['talk_override_changes']} 条",
        f"- 写回: {'是' if args.apply else '否（dry-run）'}",
    ]
    (report_dir / "summary.md").write_text("\n".join(lines) + "\n",
                                           encoding="utf-8")

    print("\n".join(lines))
    if conv.unresolved:
        print(f"[ERROR] 有 {len(conv.unresolved)} 个字符无法转换进冻结集",
              file=sys.stderr)
        sys.exit(1)
    if talk_bad:
        print("[WARN] patch_hidden_talk 覆盖常量含需整理文本，请人工处理:",
              file=sys.stderr)
        for name, _ in talk_bad:
            print(f"  {name}", file=sys.stderr)

    if not args.apply:
        print(f"\n报告: {report_dir}")
        return

    # ------------------------------------------------------------------
    stamp = date.today().isoformat()
    shutil.copy2(db, db.with_suffix(f".sqlite3.bak-t2z-{stamp}"))
    for name in ("exe_labels.json", "ui_labels.json"):
        src = cfg.root / "data/text" / name
        if src.exists():
            shutil.copy2(src, report_dir / f"{name}.orig")

    exe = json.loads((cfg.root / "data/text/exe_labels.json")
                     .read_text(encoding="utf-8"))
    ui = json.loads((cfg.root / "data/text/ui_labels.json")
                    .read_text(encoding="utf-8"))

    with sqlite3.connect(db) as con:
        con.execute("BEGIN")
        for field, key, old, new in changes:
            if field == "units":
                con.execute("UPDATE units SET zh_hant=? WHERE unit_id=?",
                            (new, key))
            elif field == "hidden":
                con.execute("UPDATE hidden_seg_map SET zh_hant=? WHERE id=?",
                            (new, key))
        con.commit()

    for entry in (exe, ui):
        for key in list(entry.get("labels", {})):
            entry["labels"][key] = conv.convert(entry["labels"][key])
        for key in list(entry.get("placeholder_fixes", {})):
            entry["placeholder_fixes"][key] = conv.convert(
                entry["placeholder_fixes"][key])

    zht = dict(exe)
    zht["_comment"] = ("繁盤 EXE 內嵌 UI 標籤等長替換詞表（devdocs/007 Step 1 產物）。"
                       "值為繁體，經 t2z 整理。")
    (cfg.root / "data/text/exe_labels_zht.json").write_text(
        json.dumps(zht, ensure_ascii=False, indent=2), encoding="utf-8")

    zhs = json.loads(json.dumps(exe))
    zhs["_comment"] = ("簡盤 EXE 內嵌 UI 標籤等長替換詞表（由繁盤 t2s 生成，供簡盤使用）。")
    for key in list(zhs.get("labels", {})):
        zhs["labels"][key] = conv.to_simplified(zhs["labels"][key])
    for key in list(zhs.get("placeholder_fixes", {})):
        zhs["placeholder_fixes"][key] = conv.to_simplified(
            zhs["placeholder_fixes"][key])
    (cfg.root / "data/text/exe_labels_zhs.json").write_text(
        json.dumps(zhs, ensure_ascii=False, indent=2), encoding="utf-8")

    # 现行工具默认读 exe_labels.json，保持与繁盘一致
    (cfg.root / "data/text/exe_labels.json").write_text(
        json.dumps(exe, ensure_ascii=False, indent=2), encoding="utf-8")
    (cfg.root / "data/text/ui_labels.json").write_text(
        json.dumps(ui, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n已写回: {len(changes)} 行；备份: {db.name}.bak-t2z-{stamp}")
    print(f"标签: exe_labels_zht.json / exe_labels_zhs.json / ui_labels.json")
    print(f"报告: {report_dir}")


if __name__ == "__main__":
    main()
