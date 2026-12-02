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

# XP 官方繁中 _NAMEIN.EVX 的 seg24/25 把「名前(名)」与「名字(姓)」译反。
# DC 原文 seg24=娘の名前(%frstname2)、seg25=娘の名字(%fmlyname2)，按 DC 语义纠正。
#
# 菜单行宽修复（2026-12-02，菜单偏移根因）：
#   菜单窗口按可见宽度折行、菜单项按行数底部锚定。XP 官方译文行宽
#   与 DC 窗口宽不匹配时（如确认菜单两行 13/17 > 窗口 15），段尾补格
#   折出幻影空行，菜单整体上移一行、第一项被裁切。
#   修复原则：每行可见宽度 ≤ 原版对应行宽（全角=2 半角位，半角=1），
#   且补格放在行内而非行尾换行后。
#   seg20 确认菜单：原版两行各 15 半角；seg63/64、70/71 名字确认菜单：
#   原版 [10, 9]。
NAMEIN_OVERRIDES = {
    20: " \x1b[01   全部正確   \x1b]\n \x1b[02稍微改一下\x1b]    ",
    24: "\x1b[01\x1bG1131小女孩的名字:\x1bG0222\x1b%frstname2\x1b]\n",
    25: "\x1b[02\x1bG1131小女孩的姓氏:\x1bG0222\x1b%fmlyname2\x1b]\n",
    63: " \x1b[01   對的  \x1b]\n ",
    64: " \x1b[02  弄錯了\x1b#06\x1b#\x1b]",
    70: " \x1b[01   對的  \x1b]\n ",
    71: " \x1b[02  弄錯了\x1b#06\x1b#\x1b]",
}

# 等长模式（--equal-length）下的精简译文：译文编码后必须 ≤ DC 原段字节数，
# 不足部分补 0x20（半角空格，原版文本本身含 0x20，引擎可渲染）。
# 注意：EVX 段以 0x00 结尾，禁止用 0x00 填充（会多出空段推错 seg 索引）。
EQ_OVERRIDES: Dict[str, Dict[int, str]] = {
    "NAMEIN": {
        33: "我是妖精女王，你一生追逐財富，也被財富追逐，就算家產萬千，心靈也不得安寧。",
        37: "旅行者",
        46: "騎士",
        61: "\x1bG0111\x1bn女兒名字",
        68: "\x1bG0111\x1bn女兒姓氏",
        75: "\x1bG0111\x1bn女兒的生日",
        76: "\x1bG0111 女兒的血型",
    },
    # 等长模式精简版（原译文超长的段）
    "_talk0": {
        10: "爸爸，家裡雖窮，您卻對我很好喔！",
        13: "家裡雖窮，但我最喜歡溫柔的爸爸了。",
        17: "爸爸，我可愛嗎？有這麼可愛的女兒，高興嗎？",
        50: "我們家是有頭有臉的名門，真的嗎？那名門是什麼意思？",
    },
    "_talk1": {
        36: "咦？爸爸……您剛說什麼嗎？嗚，頭好痛……",
    },
    "_talk2": {
        69: "礦山的工作我差不多習慣了。雖說是男生的工作，女孩子只要肯努力也做得來。",
        93: "王宮的工作我也差不多習慣了。剛開始很緊張，現在已經不會了。以後當上公主，就能住在這種地方吧！",
    },
}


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
    texts = [r[0] for r in rows]
    if xp_name == "_NAMEIN.EVX":
        for seq, text in NAMEIN_OVERRIDES.items():
            if 0 <= seq < len(texts):
                texts[seq] = text
    return texts


def patch_script(name: str, enc: SjisEncoder, con, zh_col: str,
                 to_hans, out_dir: Path, dry_run: bool,
                 eq_len: bool = False) -> dict:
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
    expect_text: Dict[int, str] = {}
    delta = 0
    padded = 0
    problems: List[str] = []
    for (si, off, seg), zh in zip(dlg, zh_list):
        text = normalize(to_hans(zh) if to_hans else zh)
        if eq_len and si in EQ_OVERRIDES.get(name, {}):
            text = EQ_OVERRIDES[name][si]
        try:
            new = enc.encode(text)
        except ValueError as exc:
            problems.append(f"段{si}: 编码失败 {exc}")
            continue
        expect_text[si] = text
        if eq_len:
            if len(new) > len(seg):
                problems.append(
                    f"段{si}: 等长模式超长 {len(new)}>{len(seg)} 字节，需精简译文")
                continue
            if len(new) < len(seg):
                npad = len(seg) - len(new)
                new = new + b" " * npad
                expect_text[si] = text + " " * npad
                padded += 1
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
        if si not in expect_text:
            continue
        back = decode_sjis(segs2[si][1], enc)
        if back != expect_text[si]:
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
            "padded": padded, "eq": eq_len,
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
    ap.add_argument("--equal-length", nargs="*", metavar="NAME", default=None,
                    help="等长回填模式（不足补 0x20、超长报错），"
                         "不带参数默认 NAMEIN；f8 锚点不移动")
    args = ap.parse_args()

    eq_names = None if args.equal_length is None else (args.equal_length or ["NAMEIN"])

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
        r = patch_script(name, enc, con, zh_col, to_hans, out_dir,
                         args.dry_run, eq_len=bool(eq_names and name in eq_names))
        results.append(r)

    print(f"\n=== 隐藏闲聊回填 ({zh_col}, {'dry-run' if args.dry_run else '写盘'}) ===")
    all_ok = True
    for r in results:
        if r["ok"]:
            eq = " 等长" if r.get("eq") else ""
            pad = f" 补格{r['padded']}" if r.get("padded") else ""
            print(f"  {r['name']}: 替换 {r['replaced']} 段  "
                  f"raw {r['dec_old']}->{r['dec_new']} ({r['delta']:+d}){eq}{pad}  "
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
