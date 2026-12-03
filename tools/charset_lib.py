#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""繁盘字符集定义与各字段文本盘点（devdocs/007 Step 1/2 共用）。

charset_zht = 日语残留 ∪ 教育部《常用國字標準字體表》4808 ∪ 人工例外
  * 日语残留：DC 原文（units.text）、隐藏区原文（hidden_seg_map.ja_text）、
    EXE/UI 标签日文键、主程序硬编码扫描集（reserved_chars.txt）；
  * 例外：呐、欸、諳（现行译文用字，标准表未收，用户已批准）。
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Set

from gft_slots import _is_kanji

EXCEPTIONS = {
    "呐": "語氣詞，現行譯文用字；教育部常用字表未收",
    "欸": "語氣詞，現行譯文用字；教育部常用字表未收",
    "諳": "現行譯文用字（次常用）；按用戶批准納入繁盤",
}


@dataclass
class Charset:
    chars: Dict[str, Set[str]] = field(default_factory=dict)  # char -> source tags

    @property
    def char_set(self) -> Set[str]:
        return set(self.chars)

    def add(self, text: str, tag: str) -> None:
        for ch in text:
            if _is_kanji(ch):
                self.chars.setdefault(ch, set()).add(tag)

    def counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for tags in self.chars.values():
            for tag in tags:
                out[tag] = out.get(tag, 0) + 1
        return out


def load_edu_table(path: Path) -> Set[str]:
    out: Set[str] = set()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            for token in line.split("\t"):
                out.update(c for c in token if _is_kanji(c))
    return out


def load_reserved(path: Path) -> Set[str]:
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    return {c for c in text if _is_kanji(c)}


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def build_charset(root: Path, db: Path, edu_path: Path,
                  reserved_path: Path) -> Charset:
    cs = Charset()

    with sqlite3.connect(db) as con:
        for (text,) in con.execute("SELECT text FROM units"):
            cs.add(text or "", "ja-units")
        for (text,) in con.execute(
                "SELECT ja_text FROM hidden_seg_map WHERE ja_text IS NOT NULL"):
            cs.add(text or "", "ja-hidden")

    for name in ("exe_labels.json", "ui_labels.json"):
        data = _load_json(root / "data/text" / name)
        for key in data.get("labels", {}):
            cs.add(key, "ja-labels")
        for key in data.get("placeholder_fixes", {}):
            cs.add(key, "ja-labels")

    for ch in load_reserved(reserved_path):
        if ch not in cs.chars:
            cs.chars[ch] = set()
        cs.chars[ch].add("ja-exe")

    for ch in load_edu_table(edu_path):
        if ch not in cs.chars:
            cs.chars[ch] = set()
        cs.chars[ch].add("edu-standard")

    for ch, reason in EXCEPTIONS.items():
        cs.chars.setdefault(ch, set()).add("exception")

    return cs


def write_manifest(cs: Charset, out_path: Path, lang: str,
                   extra: Dict | None = None) -> dict:
    payload = {
        "lang": lang,
        "definition": "日语残留 ∪ 教育部常用國字標準字體表4808 ∪ 人工例外",
        "counts": {
            "total": len(cs.chars),
            **cs.counts(),
        },
        "exceptions": [{"char": ch, "reason": reason}
                       for ch, reason in EXCEPTIONS.items()],
        "chars": {ch: sorted(tags) for ch, tags in sorted(cs.chars.items())},
    }
    if extra:
        payload.update(extra)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    return payload


def load_manifest(path: Path) -> Dict[str, Set[str]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {ch: set(tags) for ch, tags in data["chars"].items()}
