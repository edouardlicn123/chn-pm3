#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PM3.EXE 商品描述表等长回填（DC 0x3941c ← XP PM3WIN.exe 0x5f6e4 官方繁中）。

- DC 表 24 槽，4 字节对齐，槽内 = 文本 + NUL + 零填充；
- XP 官方繁中 24 条同序；控制码保持（\\x1b n / 0x0A），超长槽用人工收紧文本；
- 译文编码后不足原文本长度时以半角空格补齐，NUL 位置与槽长不变；
- 只允许改动 24 个槽内字节，槽外逐字节校验；写前备份、写后回读。

用法::
  python3 tools/patch_exe_item_desc.py                 # dry-run
  python3 tools/patch_exe_item_desc.py --write
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from patch_evx_text import SjisEncoder  # noqa: E402
from patch_hidden_fill import ctrl_sig  # noqa: E402

SECT, USER, LBA_T5 = 2352, 16, 402556
TRACK5_NAME = "Princess Maker Collection (Japan) (Track 5).bin"
MANIFEST = ROOT / "data/file_manifest.csv"
DEFAULT_DISC_DIR = ROOT / "out/pm3-zht"
DEFAULT_ALLOC = ROOT / "data/text/alloc_zht.csv"
DEFAULT_FONT = ROOT / "reference/dc-game-extracted/FONT"
DEFAULT_XP = ROOT / "reference/pm3winxp-extracted/PM3WIN.exe"

DC_BASE, DC_N = 0x3941C, 24
XP_BASE, XP_N = 0x5F6E4, 24
ALIGN = 4
DEFAULT_OUT = ROOT / "work/dbg/itemdesc-report.json"

# 官方繁中超出原槽位时的收紧文本（含义保持，控制码与原文同型）
OVERRIDES = {
    7: "雖然沒錢，心裡卻很富裕。\n嘻，笑一個。",
    10: "以傳說的兔妖精為樣本設計的服裝。",
    11: "利用妖精女王施過魔法的朝露製成的營養劑。",
    14: "很久以前，賜人類法規秩序的傳說種子。",
    15: "傳說中，偉大的『森林之王』之魂棲息之泉。",
    17: "妖精把隨風傳來的詩詞音樂，配上鮮花做出的\x1bn果子。",
    19: "聽說北方之國的武神所用的三叉劍。",
    20: "一開始就有的服裝。\n任何季節都能穿。",
    23: "世界某處有個貓王國，那是進口的舶來品。",
}


def readext(f, lba, size):
    out = bytearray()
    sec, rem = lba - LBA_T5, size
    while rem:
        f.seek(sec * SECT + USER)
        take = min(2048, rem)
        out += f.read(take)
        rem -= take
        sec += 1
    return bytes(out)


def writeext(f, lba, data):
    sec, pos, rem = lba - LBA_T5, 0, len(data)
    while rem:
        chunk = data[pos:pos + min(2048, rem)]
        f.seek(sec * SECT + USER)
        f.write(chunk)
        pos += len(chunk)
        rem -= len(chunk)
        sec += 1


def parse_slots(buf: bytes, base: int, n: int) -> list[dict]:
    out, o = [], base
    for _ in range(n):
        e = buf.find(b"\x00", o)
        if e < 0:
            raise SystemExit(f"槽位解析失败：0x{o:x} 后无 NUL")
        out.append({"start": o, "text": buf[o:e]})
        o = (e + 1 + ALIGN - 1) // ALIGN * ALIGN
    for i in range(n - 1):
        out[i]["span"] = out[i + 1]["start"] - out[i]["start"]
    out[-1]["span"] = len(out[-1]["text"]) + 1  # 末槽不做长度约束外的回填
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="PM3.EXE 商品描述等槽回填")
    ap.add_argument("--disc-dir", default=str(DEFAULT_DISC_DIR))
    ap.add_argument("--allocation", default=str(DEFAULT_ALLOC))
    ap.add_argument("--font-dir", default=str(DEFAULT_FONT))
    ap.add_argument("--xp", default=str(DEFAULT_XP))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    enc = SjisEncoder(Path(args.allocation), Path(args.font_dir))
    xp = Path(args.xp).read_bytes()
    xp_slots = parse_slots(xp, XP_BASE, XP_N)
    official = [s["text"].decode("big5") for s in xp_slots]

    lba = size = None
    for r in csv.DictReader(open(MANIFEST, encoding="utf-8-sig")):
        if r["type"] == "FILE" and r["path"] == "PM3.EXE":
            lba, size = int(r["lba"]), int(r["size"])
    if lba is None:
        raise SystemExit("manifest 中缺少 PM3.EXE")

    disc = Path(args.disc_dir) / TRACK5_NAME
    with disc.open("rb") as f:
        cur = bytearray(readext(f, lba, size))
    dc_slots = parse_slots(cur, DC_BASE, DC_N)

    rows, fails = [], []
    new = bytearray(cur)
    for i, ds in enumerate(dc_slots):
        ja_b = ds["text"]
        zh = OVERRIDES.get(i, official[i])
        zb = enc.encode(zh)
        cap = ds["span"] - 1
        if len(zb) > len(ja_b):
            fails.append(f"slot {i}: 译文 {len(zb)}B > 原文本 {len(ja_b)}B（NUL 位置上移，违反等长）")
            continue
        if len(zb) > cap:
            fails.append(f"slot {i}: 译文 {len(zb)}B > 槽容量 {cap}B")
            continue
        if ctrl_sig(zb) != ctrl_sig(ja_b):
            fails.append(f"slot {i}: ESC 控制码不一致 {ctrl_sig(ja_b)!r} -> {ctrl_sig(zb)!r}")
            continue
        if zb.count(b"\x0a") != ja_b.count(b"\x0a"):
            fails.append(f"slot {i}: 0x0A 换行数不一致")
            continue
        pad = len(ja_b) - len(zb)
        blob = zb + b" " * pad + b"\x00" * (ds["span"] - len(ja_b))
        assert len(blob) == ds["span"], (i, len(blob), ds["span"])
        new[ds["start"]:ds["start"] + ds["span"]] = blob
        rows.append({
            "slot": i, "start": f"0x{ds['start']:x}", "span": ds["span"],
            "ja_len": len(ja_b), "zh_len": len(zb), "pad": pad,
            "source": "manual" if i in OVERRIDES else "xp",
            "ja": ja_b.decode("cp932", "replace"), "zh": zh,
        })

    changed = [i for i in range(len(cur)) if cur[i] != new[i]]
    allowed = set()
    for ds in dc_slots:
        allowed.update(range(ds["start"], ds["start"] + ds["span"]))
    leak = [i for i in changed if i not in allowed]
    if leak:
        fails.append(f"槽外字节变化 {len(leak)} 个，首个 0x{leak[0]:x}")

    for r in rows:
        print(f"  slot {r['slot']:2d} {r['source']:6s} {r['ja_len']:2d}B->{r['zh_len']:2d}B pad{r['pad']:2d}  {r['zh']}")
    print(f"槽位 {len(rows)}/{DC_N}；变化字节 {len(changed)}；槽外泄漏 {len(leak)}")
    for f_ in fails:
        print("[FAIL]", f_)

    report = {"disc": str(disc), "pm3_lba": lba, "pm3_size": size,
              "slots": rows, "changed_bytes": len(changed), "fails": fails}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if fails:
        print("→ 未写盘（存在硬失败）")
        return 1
    if not args.write:
        print("(dry-run，加 --write 落盘)")
        return 0

    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = ROOT / "work/dbg" / f"Track5-before-itemdesc-{stamp}.bin"
    shutil.copy2(disc, bak)
    with disc.open("r+b") as f:
        writeext(f, lba, bytes(new))
        f.flush()
        back = readext(f, lba, size)
    if back != bytes(new):
        raise SystemExit("回读校验失败")
    print(f"已写回 {disc}（备份 {bak}）；回读 PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
