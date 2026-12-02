#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出隐藏区 100 个 ABP 容器的段文本，供 UI 翻译工程建立映射表。

用法::

  python3 tools/export_hidden_containers.py --disc out/pm3-hant-v1 \
      --out work/ui-containers

产出：
  work/ui-containers/containers.csv   容器清单（off/size/declared/段数/文本占比/图片标记）
  work/ui-containers/<off>.txt        每容器逐段文本（含控制符转义）
"""
import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from extract_dc_evx import decompress  # noqa: E402

SECT = 2352
USER = 16
LBA_T5 = 402556
GAP = 415346
GAP_SECTORS = 430

# 画面归属关键字（SJIS 可编码的）
SCREEN_KEYS = {
    "状态/属性": ["知力", "気力", "体力", "モラル", "気品", "魅力", "信頼度", "ナリ", "スル"],
    "状态菜单": ["時を刻む", "時を戻す", "コンフィグ", "初期画面"],
    "存档": ["娘の名前", "記録日時", "年齢", "No Data", "セーブ", "ロード"],
    "商店": ["いらっしゃい", "品物", "ドレス", "買う", "売る", "所持金"],
    "日历/身体": ["誕生日", "身長", "体重", "ハスト", "ウエスト", "ヒップ", "職業"],
    "旁白/结局": ["記憶", "時の狭間", "エンディング", "終わり"],
    "帮助/说明": ["説明", "ヘルプ", "使い方", "決定", "キャンセル"],
}


def read_region(path):
    out = bytearray()
    with path.open("rb") as f:
        f.seek((GAP - LBA_T5) * SECT + USER)
        for _ in range(GAP_SECTORS):
            out += f.read(2048)
            f.seek(SECT - 2048, 1)
    return bytes(out)


def seg_text(seg):
    """把一段字节转成可读文本（控制符转义、SJIS 解码）。"""
    out = []
    i = 0
    while i < len(seg):
        b = seg[i]
        if b == 0x1B:
            # 转义序列：\x1b + 后续直到 0x40-0x7e
            j = i + 1
            while j < len(seg) and not (0x40 <= seg[j] <= 0x7E):
                j += 1
            seq = seg[i:j + 1]
            out.append("<" + "".join(f"{c:02X}" for c in seq) + ">")
            i = j + 1
            continue
        if 0x81 <= b <= 0x9F or 0xE0 <= b <= 0xFC:
            # SJIS 双字节（首字节）
            if i + 1 < len(seg):
                try:
                    out.append(seg[i:i + 2].decode("cp932"))
                except Exception:
                    out.append(f"<{b:02X}?>")
                i += 2
                continue
        if 0xA1 <= b <= 0xDF:
            # SJIS 单字节片假名
            try:
                out.append(bytes([b]).decode("cp932"))
            except Exception:
                out.append(f"<{b:02X}>")
            i += 1
            continue
        if b == 0x0A:
            out.append("\\n")
        elif 0x20 <= b <= 0x7E:
            out.append(chr(b))
        elif b < 0x20:
            out.append(f"<{b:02X}>")
        else:
            out.append(f"<{b:02X}>")
        i += 1
    return "".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--disc", default=str(ROOT / "out/pm3-hant-v1/Princess Maker Collection (Japan) (Track 5).bin"))
    ap.add_argument("--out", default=str(ROOT / "work/ui-containers"))
    args = ap.parse_args()

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    reg = read_region(Path(args.disc))
    hits = [m.start() for m in re.finditer(b"ABP_", reg)]

    rows = []
    for i, h in enumerate(hits):
        nh = hits[i + 1] if i + 1 < len(hits) else len(reg)
        chunk = reg[h:nh]
        declared = int.from_bytes(chunk[4:6], "little")
        try:
            raw = decompress(chunk, 0x18, 2, 0, expected=declared)
        except Exception as e:
            rows.append(dict(idx=i, off=hex(h), size=nh - h, declared=declared,
                             segs=0, text_ratio=0, screen="DECOMP_FAIL:" + str(e)[:30],
                             note=""))
            continue
        segs = raw.split(b"\x00")
        texts = [seg_text(s) for s in segs if s]
        # 文本占比：可打印 SJIS/ASCII 字节数 / 总字节
        printable = 0
        for s in segs:
            for b in s:
                if 0x20 <= b <= 0x7E or 0x81 <= b <= 0xFC:
                    printable += 1
        ratio = printable / len(raw) if raw else 0
        # 画面归属
        joined = "\n".join(texts)
        screen = []
        for name, keys in SCREEN_KEYS.items():
            if any(k in joined for k in keys):
                screen.append(name)
        screen_s = "+".join(screen) if screen else "未归类"
        note = "图片?" if ratio < 0.25 else ""
        rows.append(dict(idx=i, off=hex(h), size=nh - h, declared=declared,
                         segs=len(segs), text_ratio=round(ratio, 3),
                         screen=screen_s, note=note))
        # 写每容器文本
        with (outdir / f"{i:03d}_{h:06x}.txt").open("w", encoding="utf-8") as f:
            f.write(f"# container idx={i} off={hex(h)} declared={declared} segs={len(segs)}\n")
            for j, t in enumerate(texts):
                f.write(f"[{j}] {t}\n")

    with (outdir / "containers.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["idx", "off", "size", "declared", "segs", "text_ratio", "screen", "note"])
        w.writeheader()
        w.writerows(rows)

    # 汇总
    from collections import Counter
    print("containers", len(rows))
    print("screens:", Counter(r["screen"] for r in rows))
    print("image-suspect:", sum(1 for r in rows if r["note"] == "图片?"))
    print("out:", outdir)


if __name__ == "__main__":
    main()
