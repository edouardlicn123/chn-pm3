#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隐藏区房间闲聊脚本（_talk0/_talk1/_talk2）文本回填。

背景（2026-12-01 实测发现）：
  * PM3 的房间闲聊脚本不在 ISO9660 目录里，而是打包在 Track 5 的
    隐藏区域 LBA 415346 起 430 扇区（EN031.EVX 之后、FACE/F098.BMP 之前）；
  * 该区域含 101 个 ABP_ 容器：3 个房间闲聊脚本（EVX0 格式，名字
    _talk0/_talk1/_talk2，XP 版对应 _TALK0/1/2.EVX）+ 98 个状态面板脚本
    （不翻译，其用字已加入字库保留集）；
  * 每个容器槽位 = 到下一个容器起点，压缩后必须 ≤ 槽位，尾部补 0
    （解压器按头部解压长度停止，尾部填充无效）。

译文来源：XP 繁中版 _TALK*.EVX 的中文段，与 DC 日文段按出现顺序 1:1 对应
（73/36/169 条已验证）。hans 版用 OpenCC t2s 转换。

用法::
  python3 tools/patch_hidden_talk.py --version hant            # 生成+写盘
  python3 tools/patch_hidden_talk.py --version hant --dry-run  # 只测压缩
  python3 tools/patch_hidden_talk.py --version hant --disc out/pm3-hant/...Track\\ 5).bin
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_dc_evx import decompress          # noqa: E402
from pack_dc_evx import pack_evx               # noqa: E402
from patch_evx_text import SjisEncoder, decode_sjis  # noqa: E402
from gft_slots import _is_kanji                # noqa: E402

SECT = 2352
USER_OFF = 16
GAP_LBA = 415346               # 隐藏区起始 LBA（track 5 内的绝对 LBA）
LBA_T5 = 402556                # track 5 第一数据扇区 LBA
TALK_DIR = Path("reference/dc-talk")
META = Path("work/hidden-talk-meta.json")
OUT_EVX = Path("patches/TALK")
XP_FILES = {"_talk0": "_TALK0.EVX", "_talk1": "_TALK1.EVX", "_talk2": "_TALK2.EVX",
            "NAMEIN": "_NAMEIN.EVX"}
# NAMEIN 按段索引 1:1 配对（DC 锚点前 95 段 = 名字段 + 94 个 XP 单元对应段，
# 最后一段为空尾段不动）；_talk 系列按 is_dialogue 过滤配对
INDEX_MODE = {"NAMEIN"}

# XP 提取文本的字符变体归一化（cp932 无法编码的相似字符 → 全角对应）
CHAR_NORM = {"\u223c": "\uff5e", "\u301c": "\uff5e", "\u2212": "\uff0d",
             "\u2015": "\u2014"}


def normalize(text: str) -> str:
    return "".join(CHAR_NORM.get(c, c) for c in text)


def is_dialogue(seg: bytes) -> bool:
    """闲聊对白段判定（正文均为 SJIS 文本，控制字节只允许 \\x1b、\\n）。

    注意：游戏文本含 CP932 外字（PUA 0xF040-0xF9FC），属合法内容，
    不作为排除条件。
    """
    if not seg or seg[0] < 0x80:
        return False
    try:
        t = seg.decode("cp932")
    except UnicodeDecodeError:
        return False
    for c in t:
        o = ord(c)
        if o <= 0x1A and c not in "\n\x1b":
            return False
    return any(ord(c) > 0x2E80 for c in t)


def split_segments(raw: bytes) -> List[Tuple[int, bytes]]:
    out = []
    off = 0
    for seg in raw.split(b"\x00"):
        out.append((off, seg))
        off += len(seg) + 1
    return out


def load_xp_translations(con, xp_name: str, cjk_only: bool = True) -> List[str]:
    cond = "AND u.has_cjk=1" if cjk_only else ""
    rows = con.execute(
        "SELECT u.text FROM units u JOIN files f ON f.file_id=u.file_id "
        "JOIN sources s ON s.source_id=f.source_id "
        f"WHERE s.code='pm3xp' AND f.rel_path=? {cond} "
        "ORDER BY u.seq", (xp_name,)).fetchall()
    return [r[0] for r in rows]


def patch_script(name: str, enc: SjisEncoder, con, zh_col: str,
                 to_hans, out_dir: Path, dry_run: bool) -> dict:
    raw = (TALK_DIR / f"{name}.EVX").read_bytes()
    assert raw[:4] == b"EVX0", f"{name}: 非 EVX0"
    f4, f8 = struct.unpack_from("<II", raw, 4)
    assert f4 == len(raw) - 8, f"{name}: f4 与长度不符"
    anchor_off = f8 - 0x100000
    payload = raw[16:]

    segs = split_segments(payload)
    # 载荷相对坐标：锚点 = anchor_off - 16；对白段在锚点前、且非头部标签
    anchor_payload = anchor_off - 16
    if name in INDEX_MODE:
        # 索引配对：锚点前前 N 段（N = XP 单元数）逐段替换
        zh_list = load_xp_translations(con, XP_FILES[name], cjk_only=False)
        before = [(i, o, s) for i, (o, s) in enumerate(segs)
                  if 0 <= o < anchor_payload]
        if len(before) < len(zh_list):
            return {"name": name, "ok": False,
                    "problems": [f"锚点前段数不足 dc={len(before)} xp={len(zh_list)}"]}
        dlg = before[:len(zh_list)]
    else:
        dlg = [(i, o, s) for i, (o, s) in enumerate(segs)
               if 0 <= o < anchor_payload and is_dialogue(s)]
        zh_list = load_xp_translations(con, XP_FILES[name])
    if len(dlg) != len(zh_list):
        return {"name": name, "ok": False,
                "problems": [f"对白数不匹配 dc={len(dlg)} xp={len(zh_list)}"]}

    new_segs: Dict[int, bytes] = {}
    delta = 0
    problems: List[str] = []
    for (si, off, seg), zh in zip(dlg, zh_list):
        text = normalize(to_hans(zh) if to_hans else zh)
        try:
            new = enc.encode(text)
        except ValueError as exc:
            problems.append(f"段{si}: 编码失败 {exc}")
            continue
        new_segs[si] = new
        delta += len(new) - len(seg)

    if problems:
        return {"name": name, "ok": False, "problems": problems}

    out = bytearray()
    for i, (off, seg) in enumerate(segs):
        if i:
            out += b"\x00"
        out += new_segs.get(i, seg)
    new_payload = bytes(out)

    # f8 锚点平移 + 内容指纹验证（同 patch_evx_text）
    anchor = payload[anchor_off - 16:anchor_off - 16 + 32]
    expect = anchor_off + delta
    if new_payload[expect - 16:expect - 16 + 32] != anchor:
        problems.append("f8 锚点平移验证失败")
        return {"name": name, "ok": False, "problems": problems}

    new_raw = (b"EVX0"
               + struct.pack("<I", len(new_payload) + 16 - 8)
               + struct.pack("<I", 0x100000 + expect)
               + b"\x00" * 4
               + new_payload)

    # 回读验证：段数不变、未替换段一致、替换段可解回译文
    segs2 = split_segments(new_payload)
    if len(segs2) != len(segs):
        problems.append(f"段数变化 {len(segs)}->{len(segs2)}")
    for i, (off, seg) in enumerate(segs):
        if i not in new_segs and segs2[i][1] != seg:
            problems.append(f"段{i} 意外变化")
    rev = {v: k for k, v in enc.alloc.items()}
    for (si, off, seg), zh in zip(dlg, zh_list):
        text = normalize(to_hans(zh) if to_hans else zh)
        back = decode_sjis(segs2[si][1], enc)
        if back != text:
            problems.append(f"段{si}: 解码回读不一致")

    if problems:
        return {"name": name, "ok": False, "problems": problems}

    # 压缩 + 槽位适配
    meta = json.loads(META.read_text())
    slot = meta[name]["slot"]
    orig_container = build_container_bytes(name)
    blob = pack_evx(orig_container, new_raw)
    if len(blob) > slot:
        return {"name": name, "ok": False,
                "problems": [f"压缩后 {len(blob)} > 槽位 {slot}"]}
    blob_padded = blob + b"\x00" * (slot - len(blob)) if not dry_run else blob

    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{name}.ABP").write_bytes(blob_padded)
    return {"name": name, "ok": True, "replaced": len(new_segs),
            "dec_old": len(raw), "dec_new": len(new_raw), "delta": delta,
            "comp": len(blob), "slot": slot,
            "written": slot if not dry_run else 0}


_CONTAINER_CACHE: Dict[str, bytes] = {}


def build_container_bytes(name: str) -> bytes:
    """从隐藏区镜像中取原始容器（含未用满的槽内 padding）。"""
    if name in _CONTAINER_CACHE:
        return _CONTAINER_CACHE[name]
    meta = json.loads(META.read_text())
    full = Path("work/hidden-talk.bin").read_bytes()
    for nm, m in meta.items():
        h = m["gap_off"]
        nh = min((x["gap_off"] for x in meta.values() if x["gap_off"] > h),
                 default=len(full))
        _CONTAINER_CACHE[nm] = full[h:nh]
    return _CONTAINER_CACHE[name]


def cooked_to_raw(base: int, off: int) -> int:
    """隐藏区内 cooked 偏移（2048 字节/扇区拼接）→ 镜像文件原始偏移。"""
    return base + (off // 2048) * SECT + off % 2048


def read_region(disc_path: Path) -> bytes:
    """读隐藏区的 cooked 用户数据（430 扇区 × 2048）。"""
    with open(disc_path, "rb") as fh:
        fh.seek((GAP_LBA - LBA_T5) * SECT + USER_OFF)
        out = bytearray()
        for _ in range(430):
            out += fh.read(2048)
            fh.seek(SECT - 2048, 1)
    return bytes(out)


def write_region(disc_path: Path, region: bytes) -> None:
    """把 cooked 用户数据写回镜像。"""
    with open(disc_path, "r+b") as fh:
        fh.seek((GAP_LBA - LBA_T5) * SECT + USER_OFF)
        for i in range(430):
            fh.write(region[i * 2048:(i + 1) * 2048])
            fh.seek(SECT - 2048, 1)


def write_to_disc(disc_path: Path, patch_dir: Path) -> List[str]:
    """把补丁容器写回镜像（cooked 区域内原地替换）。"""
    meta = json.loads(META.read_text())
    region = bytearray(read_region(disc_path))
    problems = []
    for nm, m in meta.items():
        blob = (patch_dir / f"{nm}.ABP").read_bytes()
        off = m["gap_off"]
        assert len(blob) == m["slot"], f"{nm}: 补丁长度 {len(blob)} != 槽位"
        if region[off:off + 4] != b"ABP_":
            problems.append(f"{nm}: 区域偏移 {hex(off)} 非 ABP_ 容器")
            continue
        region[off:off + len(blob)] = blob
    if not problems:
        write_region(disc_path, bytes(region))
    return problems


def verify_disc(disc_path: Path, patch_dir: Path) -> List[str]:
    """独立校验：隐藏区全部容器重新解压，闲聊脚本比对译文内容。"""
    problems = []
    meta = json.loads(META.read_text())
    region = read_region(disc_path)
    hits = [m.start() for m in re.finditer(b"ABP_", region)]
    if len(hits) != 100:
        problems.append(f"容器数 {len(hits)} != 100")
    for h in hits:
        nh = min((x for x in hits if x > h), default=len(region))
        chunk = region[h:nh]
        try:
            dec = decompress(chunk, 0x18, 2, 0, expected=None)
        except Exception as exc:
            problems.append(f"容器 {hex(h)} 解压失败: {exc}")
            continue
        # 按 meta 中记录的 gap_off 精确匹配容器（字符串搜索会误中
        # 其他引用同名文件的脚本，如 0x75000 处含 "NAMEIN.MUL" 的状态面板）
        nm = next((k for k, v in meta.items() if v["gap_off"] == h), None)
        if nm is None:
            continue
        blob = (patch_dir / f"{nm}.ABP").read_bytes()
        try:
            dec2 = decompress(blob, 0x18, 2, 0, expected=None)
        except Exception as exc:
            problems.append(f"{nm}: 补丁解压失败 {exc}")
            continue
        if dec != dec2:
            problems.append(f"{nm}: 镜像内容与补丁不一致")
    return problems


def main() -> None:
    ap = argparse.ArgumentParser(description="隐藏闲聊脚本回填")
    ap.add_argument("--version", choices=("hant", "hans"), required=True)
    ap.add_argument("--db", default="data/text/pm_text.sqlite3")
    ap.add_argument("--allocation", default="data/text/slot_allocation.csv")
    ap.add_argument("--font-dir", default="reference/dc-game-extracted/FONT")
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--disc", default="")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    out_dir = Path(args.out_dir) if args.out_dir else OUT_EVX / args.version

    zh_col = "zh_hant" if args.version == "hant" else "zh_hans"
    to_hans = None
    if args.version == "hans":
        from opencc import OpenCC
        cc = OpenCC("t2s")
        to_hans = cc.convert

    enc = SjisEncoder(Path(args.allocation), Path(args.font_dir))
    import sqlite3
    con = sqlite3.connect(args.db)

    results = []
    for name in sorted(XP_FILES):
        r = patch_script(name, enc, con, zh_col, to_hans, out_dir, args.dry_run)
        results.append(r)

    print(f"\n=== 隐藏闲聊回填 ({zh_col}, {'dry-run' if args.dry_run else '写盘'}) ===")
    all_ok = True
    for r in results:
        if r["ok"]:
            print(f"  {r['name']}: 替换 {r['replaced']} 段  "
                  f"raw {r['dec_old']}->{r['dec_new']} ({r['delta']:+d})  "
                  f"comp {r['comp']}/{r['slot']}  FIT")
        else:
            all_ok = False
            print(f"  {r['name']}: FAIL")
            for p in r["problems"]:
                print(f"    [!] {p}")
    if enc.unk:
        print("  未分配用字:", "".join(sorted(enc.unk)))

    if args.disc and not args.dry_run and all_ok:
        errs = write_to_disc(Path(args.disc), out_dir)
        if errs:
            all_ok = False
            for e in errs:
                print("  [!]", e)
        else:
            print(f"  已写入镜像 {args.disc}")
        verrs = verify_disc(Path(args.disc), out_dir)
        if verrs:
            all_ok = False
            for e in verrs:
                print("  [verify]", e)
        else:
            print("  镜像校验 PASS")

    print(f"\n结论: {'PASS' if all_ok else 'FAIL'}")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
