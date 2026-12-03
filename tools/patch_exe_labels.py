#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EXE 内嵌 SJIS UI 标签等长汉化（PRIMA2.EXE / PM3.EXE）。

策略：
  - 从 manifest 定位 EXE 的 LBA/size，逐扇区读用户区数据；
  - 词表 data/text/exe_labels.json：jp → zh（zh 用 slot_allocation 借字表编码）；
  - 译文编码后若短于原文，尾部补全角空格 \\x81\\x40 至字节等长
    （字节等长保证 MIPS 指针/偏移引用零风险；全角补格保证显示宽度守恒）；
  - 译文长于原文的词条自动跳过（等长约束不可违背）；
  - 默认 dry-run，--write 扇区对齐写回（保留 header+ECC）并校验。

用法::
  python3 tools/patch_exe_labels.py                # dry-run，默认 C 盘
  python3 tools/patch_exe_labels.py --disc-dir out/pm3-hant-ui-dev/c-ui-labels --write
  python3 tools/patch_exe_labels.py --only PRIMA2.EXE
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from patch_evx_text import SjisEncoder  # noqa: E402

SECT = 2352
USER = 16
LBA_T5 = 402556
DEFAULT_DISC_DIR = ROOT / "out/pm3-hant-ui-dev/c-ui-labels"
MANIFEST = ROOT / "data/file_manifest.csv"
LABELS = ROOT / "data/text/exe_labels.json"
ALLOC = ROOT / "data/text/slot_allocation.csv"
FONT_DIR = ROOT / "reference/dc-game-extracted/FONT"
TARGET_EXES = ["PRIMA2.EXE", "PM3.EXE"]
TRACK5_NAME = "Princess Maker Collection (Japan) (Track 5).bin"


def readext(f, lba, size):
    out = bytearray()
    sec = lba - LBA_T5
    rem = size
    while rem:
        f.seek(sec * SECT + USER)
        take = min(2048, rem)
        out += f.read(take)
        rem -= take
        sec += 1
    return bytes(out)


def writeext(f, lba, data):
    sec = lba - LBA_T5
    pos = 0
    rem = len(data)
    while rem:
        chunk = data[pos:pos + min(2048, rem)]
        f.seek(sec * SECT + USER)
        f.write(chunk)
        pos += len(chunk)
        rem -= len(chunk)
        sec += 1


def encode_old_encoder(text: str, enc: SjisEncoder) -> bytes:
    """模拟旧编码器（alloc-only，汉字缺字→0x8181，无原生码回退），用于重建历史错误字节。"""
    out = bytearray()
    for ch in text:
        o = ord(ch)
        if o < 0x20 or o == 0x7F or o < 0x7F:
            out += bytes((o,))
            continue
        code = enc.alloc.get(ch)
        if code is not None:
            out += bytes((code >> 8, code & 0xFF))
            continue
        try:
            out += ch.encode("cp932")   # 假名/记号旧编码器走 cp932 分支
        except UnicodeEncodeError:
            out += b"\x81\x81"          # 汉字缺字 → 占位符
    return bytes(out)


def main() -> None:
    ap = argparse.ArgumentParser(description="EXE 内嵌 UI 标签等长汉化")
    ap.add_argument("--disc-dir", default=str(DEFAULT_DISC_DIR), help="含 Track5 bin 的盘目录")
    ap.add_argument("--labels", default=str(LABELS))
    ap.add_argument("--allocation", default=str(ALLOC))
    ap.add_argument("--font-dir", default=str(FONT_DIR))
    ap.add_argument("--lang", default=None,
                    help="按 pm3.toml 取该盘默认分配表/字体/标签")
    ap.add_argument("--only", default=None, help="只处理指定 EXE 文件名")
    ap.add_argument("--write", action="store_true", help="写盘（默认 dry-run）")
    ap.add_argument("--fix-placeholders", action="store_true",
                    help="修复已写入的 0x8181 缺字占位符：用词表译文的正确编码替换含占位符的旧字节")
    args = ap.parse_args()

    if args.lang:
        from config import load_config
        pm3 = load_config()
        lang = pm3.lang(args.lang)
        args.allocation = str(pm3.path(lang.allocation))
        args.font_dir = str(pm3.path(pm3.font_dir))
        args.labels = str(pm3.path(lang.labels))

    enc = SjisEncoder(Path(args.allocation), Path(args.font_dir))
    cfg = json.loads(Path(args.labels).read_text(encoding="utf-8"))
    labels = cfg["labels"]
    pfixes = cfg.get("placeholder_fixes", {})

    # 编译词条：jp_bytes -> zh_bytes（等长，含全角空格补格）
    entries = []
    warn = []
    for jp, zh in labels.items():
        jb = jp.encode("cp932")
        zb = enc.encode(zh)
        if len(zb) > len(jb):
            warn.append(f"{jp}({len(jb)}B) -> {zh}({len(zb)}B) 超长，跳过")
            continue
        pad = len(jb) - len(zb)
        if pad % 2:
            warn.append(f"{jp} -> {zh} 字节差为奇数({pad})，跳过")
            continue
        zb = zb + b"\x81\x40" * (pad // 2)
        if zb == jb:
            warn.append(f"{jp} -> {zh} 编码后与原文相同，跳过")
            continue
        entries.append((jb, zb, jp, zh))
    for w in warn:
        print("[warn]", w)
    print(f"词条 {len(entries)}/{len(labels)} 生效")

    exes = []
    for r in csv.DictReader(open(MANIFEST, encoding="utf-8-sig")):
        if r["type"] != "FILE" or not r["path"].endswith(".EXE"):
            continue
        name = r["path"].split("/")[-1]
        if args.only and name != args.only:
            continue
        if name not in TARGET_EXES:
            continue
        exes.append((name, int(r["lba"]), int(r["size"])))

    disc = Path(args.disc_dir) / TRACK5_NAME
    with disc.open("r+b" if args.write else "rb") as f:
        for name, lba, size in exes:
            data = bytearray(readext(f, lba, size))
            if args.fix_placeholders:
                # 修复模式：按 placeholder_fixes（旧译文→新译文），用旧编码器
                # 重建含 0x8181 的错误字节，用新编码器生成正确字节，等长替换。
                print(f"=== {name} ({size}B) 占位符修复")
                for old_zh, new_zh in pfixes.items():
                    old = encode_old_encoder(old_zh, enc)
                    new = enc.encode(new_zh)
                    if len(old) != len(new):
                        print(f"  [warn] {old_zh}->{new_zh} 长度不等({len(old)}/{len(new)})，跳过")
                        continue
                    if b"\x81\x81" not in old:
                        print(f"  [warn] {old_zh} 旧编码无占位符，跳过")
                        continue
                    n = data.count(old)
                    if n:
                        data = bytearray(bytes(data).replace(old, new))
                        print(f"  修复 {old_zh}->{new_zh}: {old.hex()} -> {new.hex()}  x{n}")
                    else:
                        print(f"  未命中 {old_zh} ({old.hex()})")
                if args.write:
                    writeext(f, lba, bytes(data))
                    f.flush()
                    back = readext(f, lba, size)
                    assert back == bytes(data), f"{name} 写回校验失败"
                    print(f"  [WRITE] {name} 写回并校验 OK")
                continue

            counts = {jb: 0 for jb, _, _, _ in entries}
            for jb, zb, jp, zh in entries:
                start = 0
                while True:
                    i = data.find(jb, start)
                    if i < 0:
                        break
                    data[i:i + len(jb)] = zb
                    counts[jb] += 1
                    start = i + len(zb)
            print(f"=== {name} ({size}B) 替换统计")
            for jb, zb, jp, zh in entries:
                n = counts[jb]
                if n:
                    print(f"  {jp} -> {zh}  x{n}")
            skipped = [jp for jb, _, jp, _ in entries if counts[jb] == 0]
            if skipped:
                print(f"  未命中: {skipped}")

            if args.write:
                writeext(f, lba, bytes(data))
                f.flush()
                back = readext(f, lba, size)
                assert back == bytes(data), f"{name} 写回校验失败"
                print(f"  [WRITE] {name} 写回并校验 OK")

    if not args.write:
        print("\n(dry-run，加 --write 落盘)")
    else:
        # 全盘扇区头健康审计
        bad = []
        n = 0
        with disc.open("rb") as f:
            while True:
                s = f.read(SECT)
                if len(s) < SECT:
                    break
                if s[15] not in (1, 2):
                    bad.append(n)
                n += 1
        print(f"扇区审计: {n} sectors, bad_mode={len(bad)} range={(bad[0], bad[-1]) if bad else None}")


if __name__ == "__main__":
    main()
