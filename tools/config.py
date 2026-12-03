#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分盘管线配置层（devdocs/007 Phase 0）。

读取仓库根 pm3.toml，提供：
  * active_lang 默认盘（zht）；
  * --lang zht|zhs 覆盖；--version hant|hans 别名兼容；
  * 每盘一份的文件路径（charset / 分配表 / 字体补丁 / EVX 补丁 / 标签）。

本模块只做解析，不改变任何现有工具行为。
"""

from __future__ import annotations

import argparse
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "pm3.toml"

VERSION_ALIASES = {"hant": "zht", "hans": "zhs"}


@dataclass(frozen=True)
class LangConfig:
    code: str
    label: str
    text_column: str
    version_aliases: tuple
    charset: Path
    allocation: Path
    allocation_json: Path
    font_patch_dir: Path
    evx_patch_dir: Path
    labels: Path


@dataclass(frozen=True)
class Config:
    active_lang: str
    db: Path
    font_dir: Path
    font_tc: Path
    font_sc: Path
    evx_bins: Path
    evx_orig: Path
    disc_src: Path
    disc_out: Path
    languages: Dict[str, LangConfig]
    root: Path = ROOT

    def lang(self, name: Optional[str] = None) -> LangConfig:
        code = normalize_lang(name) if name else self.active_lang
        if code not in self.languages:
            raise KeyError(
                f"未知分盘 {code!r}；可用: {', '.join(sorted(self.languages))}")
        return self.languages[code]

    def path(self, value: str | Path) -> Path:
        p = Path(value)
        return p if p.is_absolute() else self.root / p


def normalize_lang(name: str) -> str:
    name = name.strip().lower()
    return VERSION_ALIASES.get(name, name)


def load_config(path: Optional[Path] = None) -> Config:
    cfg_path = Path(path) if path else DEFAULT_CONFIG
    with open(cfg_path, "rb") as fh:
        data = tomllib.load(fh)
    paths = data.get("paths", {})
    langs: Dict[str, LangConfig] = {}
    for code, entry in data.get("langs", {}).items():
        langs[code] = LangConfig(
            code=code,
            label=entry.get("label", code),
            text_column=entry["text_column"],
            version_aliases=tuple(entry.get("version_aliases", ())),
            charset=Path(entry["charset"]),
            allocation=Path(entry["allocation"]),
            allocation_json=Path(entry["allocation_json"]),
            font_patch_dir=Path(entry["font_patch_dir"]),
            evx_patch_dir=Path(entry["evx_patch_dir"]),
            labels=Path(entry["labels"]),
        )
    return Config(
        active_lang=normalize_lang(data.get("active_lang", "zht")),
        db=Path(paths.get("db", "data/text/pm_text.sqlite3")),
        font_dir=Path(paths.get("font_dir",
                                "reference/dc-game-extracted/FONT")),
        font_tc=Path(paths.get("font_tc",
                               "reference/fonts/NotoSansTC-Medium.otf")),
        font_sc=Path(paths.get("font_sc", "")),
        evx_bins=Path(paths.get("evx_bins", "reference/dc-text")),
        evx_orig=Path(paths.get("evx_orig",
                                "reference/dc-game-extracted/EVX")),
        disc_src=Path(paths.get("disc_src", "reference/dc-game")),
        disc_out=Path(paths.get("disc_out", "out/pm3-zht")),
        languages=langs,
    )


def add_lang_args(parser: argparse.ArgumentParser) -> None:
    """给工具加 --lang/--version 两个等价参数。"""
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--lang", choices=("zht", "zhs"),
                       help="分盘（默认取 pm3.toml active_lang）")
    group.add_argument("--version", choices=("hant", "hans"),
                       help="--lang 的旧版别名")


def resolve_lang(cfg: Config, args: argparse.Namespace) -> LangConfig:
    name = getattr(args, "lang", None) or getattr(args, "version", None)
    return cfg.lang(name)


def demo() -> None:
    cfg = load_config()
    print(f"active_lang = {cfg.active_lang}")
    for code, lang in cfg.languages.items():
        print(f"  {code} ({lang.label}): column={lang.text_column} "
              f"charset={lang.charset} alloc={lang.allocation}")


if __name__ == "__main__":
    demo()
