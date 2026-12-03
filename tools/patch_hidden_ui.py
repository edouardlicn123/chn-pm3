#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隐藏区 96 个状态面板容器的高频 UI 标签汉化（严格等长回填）。

背景（2026-12-02）：
  * 隐藏区 100 个 ABP_ 容器，只有 4 个（NAMEIN/_talk0/1/2）翻译过；
  * 其余 96 个是状态面板/商店/存档/日历脚本，含状态标签（身長/知力/気力…）；
  * 这些标签文本在 96 容器里高度重复（同一模板重复 40+ 次）。

策略（吸取 NAMEIN 变长回填移位的教训）：
  * **严格等长**：每个标签替换后，用 0x20 补到原字节数，段长度不变 →
    段偏移、ABP 控制字节、引擎引用的绝对位置全部不移动；
  * SJIS 字节级替换（不解码整段，避免控制符 \x1b25xx 变量宏被破坏）：
    只在段内找到 jp 标签的 cp932 字节串，替换为 enc.encode(zh) 的字节串，
    不足补 0x20；若中文比日文长则报错跳过该标签。
  * 中文用 SjisEncoder 借字表编码（与字库补丁同一套码位）。

译文来源：data/text/ui_labels.json（XP 官方繁中用词 + DC 变量名对齐）。

用法::
  python3 tools/patch_hidden_ui.py --dry-run                       # 只统计，不写
  python3 tools/patch_hidden_ui.py --disc out/pm3-hant-v1/... -w   # 扇区对齐写回
  python3 tools/patch_hidden_ui.py --labels data/text/ui_labels.json --version hans
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from extract_dc_evx import decompress  # noqa: E402
from pack_dc_evx import compress  # noqa: E402
from patch_evx_text import SjisEncoder  # noqa: E402

SECT = 2352
USER = 16
LBA_T5 = 402556
GAP = 415346
GAP_SECTORS = 430

DEFAULT_LABELS = ROOT / "data/text/ui_labels.json"
DEFAULT_DISC = ROOT / "out/pm3-hant-v1/Princess Maker Collection (Japan) (Track 5).bin"
DEFAULT_ALLOC = ROOT / "data/text/slot_allocation.csv"
DEFAULT_FONT = ROOT / "reference/dc-game-extracted/FONT"
DEFAULT_META = ROOT / "work/hidden-talk-meta.json"   # 已翻译容器，必须排除


def read_region(path: Path) -> bytes:
    out = bytearray()
    with path.open("rb") as f:
        f.seek((GAP - LBA_T5) * SECT + USER)
        for _ in range(GAP_SECTORS):
            out += f.read(2048)
            f.seek(SECT - 2048, 1)
    return bytes(out)


def write_region(path: Path, region: bytes) -> None:
    """扇区对齐写回（保留每扇区 header 0..16 与 ECC 2064..2352）。"""
    with path.open("r+b") as f:
        f.seek((GAP - LBA_T5) * SECT + USER)
        for i in range(GAP_SECTORS):
            f.write(region[i * 2048:(i + 1) * 2048])
            f.seek(SECT - 2048, 1)


def build_label_pairs(labels_path: Path, enc: SjisEncoder, to_hans=None):
    data = json.loads(labels_path.read_text(encoding="utf-8"))
    pairs = []
    skipped = []
    for jp, zh in data["labels"].items():
        if to_hans:
            zh = to_hans(zh)
        try:
            jb = jp.encode("cp932")
            zb = enc.encode(zh)
        except Exception as exc:
            skipped.append((jp, zh, str(exc)))
            continue
        # 中文更长（半角片假名标签）时由 patch_segment 就地吃掉补格空格，长度不足才命中失败
        pairs.append((jp, jb, zh, zb))
    return pairs, skipped


def patch_segment(seg: bytes, pairs) -> tuple[bytes, int, list]:
    """在单段字节内做等长标签替换。返回 (新段, 替换次数, 该段命中标签)。"""
    out = bytearray(seg)
    hits = []
    for jp, jb, zh, zb in pairs:
        pos = 0
        while True:
            i = out.find(jb, pos)
            if i < 0:
                break
            # 半角片假名标签 1 字节/字、中文 2 字节/字：中文更长时吃掉紧随的补格空格
            grow = len(zb) - len(jb)
            if grow > 0:
                pad = out[i + len(jb):i + len(jb) + grow]
                if pad != b" " * grow:
                    pos = i + 1
                    continue
            else:
                grow = 0
            out[i:i + len(jb) + grow] = zb + b" " * max(0, len(jb) + grow - len(zb))
            hits.append(f"{jp}->{zh}")
            pos = i + len(jb) + grow
    assert len(out) == len(seg), "等长约束被破坏"
    return bytes(out), len(hits), hits


def pack_container(orig_chunk: bytes, new_raw: bytes) -> bytes:
    """用原容器头重新压缩 new_raw（复用 pack_evx 的 LZSS 流）。"""
    declared = int.from_bytes(orig_chunk[4:6], "little")
    assert len(new_raw) == declared, f"解压长度 {len(new_raw)} != 声明 {declared}"
    # ABP 容器压缩：头 24 字节保留，payload 用 compress
    head = orig_chunk[:24]
    stream = compress(new_raw)
    blob = head + stream
    return blob


def main() -> None:
    ap = argparse.ArgumentParser(description="隐藏区 UI 标签等长汉化")
    ap.add_argument("--disc", default=str(DEFAULT_DISC), help="Track5 bin 路径")
    ap.add_argument("--labels", default=str(DEFAULT_LABELS))
    ap.add_argument("--allocation", default=str(DEFAULT_ALLOC))
    ap.add_argument("--font-dir", default=str(DEFAULT_FONT))
    ap.add_argument("--version", choices=("hant", "hans"), default="hant")
    ap.add_argument("-w", "--write", action="store_true", help="写回镜像（默认只 dry-run）")
    ap.add_argument("--only-idx", type=int, default=-1, help="只处理指定容器序号（调试）")
    ap.add_argument("--meta", default=str(DEFAULT_META), help="已翻译容器 meta（默认排除，防止覆盖中文闲聊脚本）")
    ap.add_argument("--no-exclude", action="store_true", help="不排除 meta 中的已翻译容器（危险）")
    args = ap.parse_args()

    to_hans = None
    if args.version == "hans":
        from opencc import OpenCC
        to_hans = OpenCC("t2s").convert

    enc = SjisEncoder(Path(args.allocation), Path(args.font_dir))
    pairs, skipped = build_label_pairs(Path(args.labels), enc, to_hans)
    print(f"标签对 {len(pairs)} 条，跳过 {len(skipped)} 条")
    for jp, zh, why in skipped:
        print(f"  [skip] {jp}->{zh}: {why}")

    disc = Path(args.disc)
    reg = bytearray(read_region(disc))
    hits = [m.start() for m in re.finditer(b"ABP_", reg)]
    print(f"容器数 {len(hits)}")

    exclude = set()
    if not args.no_exclude and Path(args.meta).exists():
        meta = json.loads(Path(args.meta).read_text())
        exclude = {v["gap_off"] for v in meta.values()}
        print(f"排除已翻译容器 {len(exclude)} 个: {[hex(x) for x in sorted(exclude)]}")

    total_changed = 0
    total_repl = 0
    new_containers = {}
    for idx, h in enumerate(hits):
        if args.only_idx >= 0 and idx != args.only_idx:
            continue
        if h in exclude:
            continue
        nh = hits[idx + 1] if idx + 1 < len(hits) else len(reg)
        chunk = bytes(reg[h:nh])
        declared = int.from_bytes(chunk[4:6], "little")
        try:
            raw = decompress(chunk, 0x18, 2, 0, expected=declared)
        except Exception as exc:
            print(f"  #{idx} {hex(h)} 解压失败 {exc}")
            continue
        # 按原始 \x00 切段（保留空段与全部偏移）
        segs = raw.split(b"\x00")
        new_segs = []
        n_repl = 0
        n_seg = 0
        seg_hits = {}
        for si, seg in enumerate(segs):
            ns, cnt, hs = patch_segment(seg, pairs)
            new_segs.append(ns)
            if cnt:
                n_repl += cnt
                n_seg += 1
                seg_hits[si] = hs
        new_raw = b"\x00".join(new_segs)
        assert len(new_raw) == len(raw), "容器等长约束破坏"
        if not n_repl:
            continue
        # 重新压缩
        try:
            blob = pack_container(chunk, new_raw)
        except Exception as exc:
            print(f"  #{idx} {hex(h)} 压缩失败 {exc}")
            continue
        # 校验：槽位不溢出、解压回读一致
        if len(blob) > len(chunk):
            print(f"  #{idx} {hex(h)} 压缩后 {len(blob)}B > 槽位 {len(chunk)}B，跳过")
            continue
        try:
            back = decompress(blob, 0x18, 2, 0, expected=declared)
        except Exception as exc:
            print(f"  #{idx} {hex(h)} 回读解压失败 {exc}")
            continue
        if back != new_raw:
            print(f"  #{idx} {hex(h)} 回读内容不一致，跳过")
            continue
        new_containers[idx] = (h, nh, blob)
        total_changed += 1
        total_repl += n_repl
        sample = "; ".join(f"{k}:{v[:2]}" for k, v in list(seg_hits.items())[:3])
        print(f"  #{idx} {hex(h)}: {n_seg} 段 {n_repl} 次替换  raw={len(raw)} comp={len(blob)}/{len(chunk)}  {sample}")

    print(f"\n合计：{total_changed} 容器改动，{total_repl} 次标签替换")

    if args.write and new_containers:
        # 从后往前写，避免偏移变化（等长其实无影响，但稳妥）
        for idx, (h, nh, blob) in sorted(new_containers.items(), reverse=True):
            padded = blob + b"\x00" * (nh - h - len(blob))
            reg[h:nh] = padded
        write_region(disc, bytes(reg))
        print(f"已扇区对齐写回 {disc}")
        # 回读校验
        reg2 = read_region(disc)
        ok = 0
        for idx, (h, nh, blob) in new_containers.items():
            dec = decompress(reg2[h:nh], 0x18, 2, 0, expected=None)
            if dec == decompress(blob, 0x18, 2, 0, expected=None):
                ok += 1
        print(f"镜像回读校验：{ok}/{len(new_containers)} PASS")
    else:
        print("（dry-run，未写盘；加 -w 写回）")


if __name__ == "__main__":
    main()
