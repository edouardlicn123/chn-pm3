#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""商店 / 招呼菜单 / 行商人 / 生日礼物 / 商人剧情行 —— 对齐与 DB 写入。

只做两件事：
  1. --dry（默认）：从当前镜像取目标段，按映射表取 XP 官方繁中或人工文本，
     逐段预检（编码缺字 / 长度 / 控制码 / 菜单可见宽度），输出
     work/shop-align/report.md + rows.csv；有硬失败则退出码 1。
  2. --apply-db：先备份 data/text/pm_text.sqlite3，再写 hidden_seg_map /
     review_verdicts / hidden_files（容器 075）。**不写镜像**。

镜像回填仍由 tools/patch_hidden_fill.py 负责（见 devdocs/010 §2 Phase 2）。

用法::
  python3 tools/apply_shop_alignment.py --dry
  python3 tools/apply_shop_alignment.py --apply-db
"""
from __future__ import annotations

import argparse
import csv
import re
import shutil
import sqlite3
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from patch_hidden_fill import (  # noqa: E402
    CHAR_OVERRIDES,
    PUNCT,
    ZH_OVERRIDES,
    ctrl_sig,
    graft_ctrl,
    load_alloc,
    read_region,
)
from patch_evx_text import SjisEncoder  # noqa: E402
from extract_dc_evx import decompress  # noqa: E402

DEFAULT_DISC = ROOT / "out/pm3-zht/Princess Maker Collection (Japan) (Track 5).bin"
DEFAULT_DB = ROOT / "data/text/pm_text.sqlite3"
DEFAULT_ALLOC = ROOT / "data/text/alloc_zht.csv"
DEFAULT_FONT = ROOT / "reference/dc-game-extracted/FONT"
DEFAULT_OUT = ROOT / "work/shop-align"

TARGET_CI = (12, 32, 33, 47, 74, 75, 80, 84)

# DC 商品名 → SCDLSUB.EVX seq（按名称逐条核对；XP 比 DC 多 9 件，见 devdocs/010 §0.2）
ITEM_SEQ = {
    "詩集": 3, "花束": 4, "動きやすい服": 6, "豪華なドレス": 7, "おしゃれな服": 8,
    "新しい靴": 11, "靴下": 12, "算盤": 14, "手帳": 15, "万年筆": 16,
    "フェルトの帽子": 18, "横笛": 19, "托鉢袋": 20, "数珠": 21, "法衣": 22,
    "家紋入りのテーブルクロス": 24, "羽根飾り": 25, "短剣": 26, "剣の柄飾り": 27,
    "楯": 28, "白いギター": 29, "黒い皮のジャンパー": 30, "赤いネッカチーフ": 31,
    "闇のスーツ": 32, "南国のドレス": 33, "妖精の蜜": 35, "知恵の実": 36,
    "栄光の果実": 37, "秩序の種": 38, "高貴なる泉水": 39, "芸術の水飴": 41,
    "魅惑の香水": 42, "武神の剣": 43, "普段着": 44, "すずしい服": 45,
    "あたたかい服": 46, "チーマーの服": 47, "※名称不明(\x1b%100)※": 49,
}

# DC 赠送反应 12 条 → SCDLSUB 52/54-61/64-66（XP 多 4 条变体，未用）
REACT = {
    42: 52, 43: 54, 44: 55, 45: 56, 46: 57, 47: 58, 48: 59,
    49: 60, 50: 61, 51: 64, 52: 65, 53: 66,
}

DEBT75 = {57 + i: 72 + i for i in range(8)}   # SCDLSUB 72-79
DEBT47 = {61 + i: 72 + i for i in range(8)}

# 075 微笑/招呼 + 购买流程
SHOP75 = {
    65: 80, 66: 81, 67: 82, 68: 84, 69: 86, 70: 87, 71: 89, 72: 91,
    73: 93, 74: 97, 75: 98, 76: 99, 77: 100, 78: 101, 79: 102, 80: 103,
    81: 106, 85: 110, 87: None, 88: 114, 89: 115, 90: 116,
}
SHOP75 = {k: v for k, v in SHOP75.items() if v is not None}

# 047 行商人（首访 84-102，再访 104-119）
PEDDLER47 = {
    69: 84, 70: 85, 75: 90, 77: 92, 78: 93, 80: 95, 82: 97, 83: 98,
    84: 99, 87: 102, 89: 104, 90: 105, 92: 107, 94: 109, 95: 110,
    97: 112, 99: 114, 100: 115, 101: 116, 104: 119,
}

# 人工文本 / 因原段太窄而精简的官方文本（长度以原段为准）
MANUAL = {
    (74, 99): "\x1bn\x1b/040\x1bG0100 \x1b[01打招呼\x1b]\n \x1b[02溫柔地\x1b]\n \x1b[03嚴厲地\x1b]\x1bs01",
    (75, 86): "您要買下它嗎？\n \x1b%100Ｇ。",
    (47, 80): "要買嗎？\n \x1b%100Ｇ喔。",
    (47, 97): "要買嗎？\n \x1b%100Ｇ喔。",
    (75, 35): "便服", (47, 35): "便服", (80, 33): "便服",
    (75, 10): "手冊", (47, 10): "手冊", (80, 8): "手冊",
    (75, 68): "剛剛那個也賣？",
    (75, 70): "微笑是心靈的禮物喔。",
    (75, 80): "嘻嘻，真怪。",
    (75, 79): "好棒的笑容喲。",
    (12, 116): "雖然他和我的年紀差很多，但您別擔心，",
    (75, 43): "好高興……。", (47, 43): "好高興……。",
    (75, 46): "唉…越來越窮了……但很高興。", (47, 46): "唉…越來越窮了……但很高興。",
    (75, 88): "謝謝！還要買嗎？", (75, 89): "謝謝！還要買嗎？",
    (47, 75): "您怎麼不說話？不快點的話，我就要回去了喔！要買嗎？",
    (47, 92): "您怎麼不說話？不快點的話，我就要回去了喔！要買嗎？",
    (47, 83): "還要買嗎？", (47, 100): "還要買嗎？",
    (84, 214): "\n度假地的行商人",
}

# 指定 XP 源（容器内唯一 / dc-only 的行）
EXTRA = {
    (74, 99): ("SCDL.EVX", 87),
    (80, 38): ("TEST2.EVX", 48),
    (80, 40): ("TEST2.EVX", 50),
    (12, 116): ("EN063.EVX", 138),
    (12, 117): ("EN063.EVX", 139),
    (12, 118): ("EN063.EVX", 140),
    (12, 119): ("EN063.EVX", 141),
    (32, 97): ("EN123.EVX", 111),
    (33, 67): ("EN124.EVX", 77),
}

MENU_ROWS = {(74, 99), (75, 90), (47, 84), (47, 101)}


def vis_widths(text: str) -> list[int]:
    """按行累计可见宽度（全角/宽字符 2，ASCII 1，ESC 序列不计）。"""
    lines: list[list[int]] = [[]]
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\x1b":
            j = i + 1
            if j < n:
                cmd = text[j]
                j += 1
                if cmd == "%":
                    while j < n and (text[j].isalnum() or text[j] == "_"):
                        j += 1
                elif cmd == "#":
                    k = 0
                    while j < n and k < 2 and text[j] in "0123456789abcdefABCDEF":
                        j += 1
                        k += 1
                else:
                    while j < n and text[j] in "0123456789,;.-":
                        j += 1
            i = j
            continue
        if c == "\n":
            lines.append([])
        else:
            lines[-1].append(2 if unicodedata.east_asian_width(c) in "WF" else 1)
        i += 1
    return [sum(x) for x in lines]


def load_units(con: sqlite3.Connection) -> dict[tuple[str, int], str]:
    out = {}
    for rel, seq, text in con.execute(
            "SELECT f.rel_path, u.seq, u.text FROM units u JOIN files f ON f.file_id=u.file_id "
            "WHERE f.source_id=3"):
        out[(rel, seq)] = text
    return out


def build_specs(rows: list[sqlite3.Row]) -> dict[tuple[int, int], dict]:
    """rows: hidden_seg_map 目标容器行。返回 (ci, kept) -> {src/seq/manual}。"""
    by = {(r["container_idx"], r["kept_idx"]): r for r in rows}
    specs: dict[tuple[int, int], dict] = {}

    def put(ci, kept, src=None, seq=None, manual=None):
        specs[(ci, kept)] = {"src": src or "manual", "seq": seq, "manual": manual}

    for (ci, kept), r in by.items():
        ja = r["ja_text"] or ""
        src = seq = None
        if (ci, kept) in EXTRA:
            src, seq = EXTRA[(ci, kept)]
        elif ci in (47, 75, 80) and ja in ITEM_SEQ:
            src, seq = "SCDLSUB.EVX", ITEM_SEQ[ja]
        elif ci in (47, 75) and kept in REACT:
            src, seq = "SCDLSUB.EVX", REACT[kept]
        elif ci == 75 and kept in DEBT75:
            src, seq = "SCDLSUB.EVX", DEBT75[kept]
        elif ci == 47 and kept in DEBT47:
            src, seq = "SCDLSUB.EVX", DEBT47[kept]
        elif ci == 75 and kept in SHOP75:
            src, seq = "SCDLSUB.EVX", SHOP75[kept]
        elif ci == 47 and kept in PEDDLER47:
            src, seq = "EVTPHASE.EVX", PEDDLER47[kept]
        elif (ci, kept) == (75, 85) or (ci, kept) == (47, 54):
            src, seq = "SCDLSUB.EVX", 110
        manual = MANUAL.get((ci, kept))
        if src is not None or manual is not None:
            put(ci, kept, src, seq, manual)

    # 074 raw99 不在 kept 列表，单独建行
    if (74, 99) not in specs:
        specs[(74, 99)] = {"src": "SCDL.EVX", "seq": 87, "manual": MANUAL[(74, 99)]}
    return specs


def main() -> int:
    ap = argparse.ArgumentParser(description="商店/菜单/行商人对齐（只读报告 / 写 DB）")
    ap.add_argument("--disc", default=str(DEFAULT_DISC))
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--allocation", default=str(DEFAULT_ALLOC))
    ap.add_argument("--font-dir", default=str(DEFAULT_FONT))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--dry", action="store_true", help="只读检查并出报告（默认）")
    ap.add_argument("--apply-db", action="store_true", help="备份 DB 后写 hidden_seg_map")
    args = ap.parse_args()
    if not args.apply_db:
        args.dry = True

    con = sqlite3.connect(args.db)
    con.row_factory = sqlite3.Row
    units = load_units(con)
    qmarks = ",".join("?" * len(TARGET_CI))
    rows = con.execute(
        f"SELECT * FROM hidden_seg_map WHERE container_idx IN ({qmarks}) "
        "AND status!='xp-only' ORDER BY container_idx, kept_idx", TARGET_CI).fetchall()
    specs = build_specs(rows)

    reg = read_region(Path(args.disc))
    hits = [m.start() for m in re.finditer(b"ABP_", reg)]
    seg_cache: dict[int, list[bytes]] = {}

    def segs_of(ci: int) -> list[bytes]:
        if ci not in seg_cache:
            h = hits[ci]
            nh = hits[ci + 1] if ci + 1 < len(hits) else len(reg)
            chunk = bytes(reg[h:nh])
            declared = int.from_bytes(chunk[4:6], "little")
            raw = decompress(chunk, 0x18, 2, 0, expected=declared)
            seg_cache[ci] = raw.split(b"\x00")
        return seg_cache[ci]

    enc = SjisEncoder(Path(args.allocation), Path(args.font_dir))
    alloc = load_alloc(Path(args.allocation))

    out_rows = []
    fails = 0
    n_already = 0
    n_ok = 0
    n_identical = 0
    passed_anchor: dict[int, int] = {}

    targets = sorted(specs)
    for ci, kept in targets:
        spec = specs[(ci, kept)]
        r = next((x for x in rows if x["container_idx"] == ci and x["kept_idx"] == kept), None)
        if r is None:
            idx = kept  # 074 raw99
            ja_text = None
        else:
            idx = r["raw_idx"]
            ja_text = r["ja_text"]

        segs = segs_of(ci)
        if idx is None or not isinstance(idx, int) or idx >= len(segs) or not segs[idx]:
            out_rows.append([ci, kept, idx, "stale", spec["src"], spec["seq"], "", "", 0, 0, "", "", "no-segment"])
            fails += 1
            continue
        seg = segs[idx]
        decoded = seg.decode("cp932", "replace")
        if ja_text is None:
            ja_text = decoded

        # 已翻译段：跳过（镜像可能来自旧批次，语义已定）
        if decoded != ja_text:
            has_kana = bool(re.search(r"[\u3040-\u30ff]", decoded))
            has_cjk = bool(re.search(r"[\u4e00-\u9fff]", decoded))
            if has_cjk and not has_kana:
                n_already += 1
                out_rows.append([ci, kept, idx, "already-zh", spec["src"], spec["seq"],
                                 ja_text, decoded, len(seg), len(seg), "ok", "", "already-zh"])
                continue
            out_rows.append([ci, kept, idx, "stale", spec["src"], spec["seq"],
                             ja_text, decoded, len(seg), len(seg), "", "", "byte-mismatch"])
            fails += 1
            continue

        if spec["manual"] is not None:
            zh = spec["manual"]
        else:
            key = (spec["src"], spec["seq"])
            if key not in units:
                out_rows.append([ci, kept, idx, "no-source", spec["src"], spec["seq"],
                                 ja_text, "", 0, len(seg), "", "", f"missing unit {key}"])
                fails += 1
                continue
            zh = units[key].rstrip()

        for a, b in ZH_OVERRIDES.get((ci, kept), []):
            zh = zh.replace(a, b)
        for k, v in PUNCT.items():
            zh = zh.replace(k, v)
        for k, v in CHAR_OVERRIDES.items():
            zh = zh.replace(k, v)

        enc.unk.clear()
        try:
            zb = enc.encode(zh)
        except ValueError as exc:
            enc.unk.update(zh)
            zb = b""
            err = f"encode-error {exc}"
        else:
            err = ""
        if enc.unk:
            chars = " ".join(f"{c}(U+{ord(c):04X})" for c in enc.unk)
            out_rows.append([ci, kept, idx, "encode-fail", spec["src"], spec["seq"],
                             ja_text, zh, 0, len(seg), "", "", f"missing glyph: {chars}"])
            fails += 1
            continue
        if err:
            out_rows.append([ci, kept, idx, "encode-fail", spec["src"], spec["seq"],
                             ja_text, zh, 0, len(seg), "", "", err])
            fails += 1
            continue
        if len(zb) > len(seg):
            out_rows.append([ci, kept, idx, "overlong", spec["src"], spec["seq"],
                             ja_text, zh, len(zb), len(seg), "", "", "overlong"])
            fails += 1
            continue
        ctrl = "ok"
        if ctrl_sig(zb) != ctrl_sig(seg):
            g = graft_ctrl(zb, seg)
            if g is not None and len(g) <= len(seg):
                zb = g
            if ctrl_sig(zb) != ctrl_sig(seg):
                out_rows.append([ci, kept, idx, "ctrl-mismatch", spec["src"], spec["seq"],
                                 ja_text, zh, len(zb), len(seg), "bad", "", "ctrl-mismatch"])
                fails += 1
                continue
            ctrl = "graft"
        mw = ""
        if (ci, kept) in MENU_ROWS:
            w_ja, w_zh = vis_widths(ja_text), vis_widths(zh)
            if len(w_ja) != len(w_zh) or any(b > a for a, b in zip(w_ja, w_zh)):
                out_rows.append([ci, kept, idx, "menu-width", spec["src"], spec["seq"],
                                 ja_text, zh, len(zb), len(seg), ctrl, f"{w_ja}->{w_zh}",
                                 "menu-width"])
                fails += 1
                continue
            mw = f"{w_ja}->{w_zh}"
        if zb == seg:
            n_identical += 1
            verdict = "identical"
        else:
            n_ok += 1
            verdict = "ok"
        if spec["manual"] is None:
            passed_anchor[ci] = passed_anchor.get(ci, 0) + 1
        out_rows.append([ci, kept, idx, "check", spec["src"], spec["seq"],
                         ja_text, zh, len(zb), len(seg), ctrl, mw, verdict])

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "rows.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["container", "kept", "raw", "kind", "src", "seq", "ja", "zh",
                    "zb_len", "seg_len", "ctrl", "menu_w", "verdict"])
        w.writerows(out_rows)

    L = ["# 商店 / 菜单 / 行商人 对齐报告（Phase 0）", "",
         f"- 镜像: `{args.disc}`", f"- DB: `{args.db}`",
         f"- 目标行: {len(targets)}；可填 {n_ok}；同文 {n_identical}；已翻译跳过 {n_already}；硬失败 {fails}", ""]
    bad = [r for r in out_rows if r[3] in ("stale", "encode-fail", "overlong", "ctrl-mismatch",
                                           "menu-width", "no-source", "no-segment")]
    if bad:
        L.append("## 失败行")
        L += ["- c{0}:{1} [{3}] {12} | ja={6!r} zh={7!r} ({8}B/{9}B)".format(*r) for r in bad]
        L.append("")
    L.append("## 明细")
    L.append("| 容器 | kept | raw | 源 | 判定 | 字节 | 控制码 | 折行 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for r in out_rows:
        L.append(f"| {r[0]} | {r[1]} | {r[2]} | {r[4]}:{r[5]} | {r[12]} | {r[8]}/{r[9]} | {r[10]} | {r[11]} |")
    (out_dir / "report.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"目标 {len(targets)} 行：ok={n_ok} identical={n_identical} already={n_already} fail={fails}")
    print(f"报告: {out_dir/'report.md'} / {out_dir/'rows.csv'}")

    if args.apply_db:
        if fails:
            print("存在硬失败，拒绝写 DB。")
            return 1
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = Path(args.db).with_suffix(Path(args.db).suffix + f".bak-shop-{stamp}")
        shutil.copy2(args.db, bak)
        print(f"DB 备份: {bak}")
        n_upd = n_ins = 0
        try:
            con.execute("BEGIN")
            for (ci, kept), spec in specs.items():
                r = next((x for x in out_rows if x[0] == ci and x[1] == kept), None)
                if r is None or r[12] in ("stale", "encode-fail", "overlong",
                                          "ctrl-mismatch", "menu-width", "no-source", "no-segment"):
                    continue
                if r[12] == "already-zh":
                    # 已翻译段不改 zh，仅补源信息
                    con.execute(
                        "UPDATE hidden_seg_map SET xp_file=?, xp_seq=?, applied=NULL, skip_reason=NULL "
                        "WHERE container_idx=? AND kept_idx=?",
                        (spec["src"], spec["seq"], ci, kept))
                    continue
                zh = r[7]
                ja = r[6]
                cur = con.execute(
                    "UPDATE hidden_seg_map SET zh_hant=?, xp_file=?, xp_seq=?, applied=NULL, "
                    "skip_reason=NULL WHERE container_idx=? AND kept_idx=?",
                    (zh, spec["src"], spec["seq"], ci, kept))
                if cur.rowcount:
                    n_upd += 1
                else:
                    con.execute(
                        "INSERT INTO hidden_seg_map(container_idx, kept_idx, raw_idx, ja_text, "
                        "xp_file, xp_seq, zh_hant, score, status) VALUES(?,?,?,?,?,?,?,0,'dc-only')",
                        (ci, kept, r[2], ja, spec["src"], spec["seq"], zh))
                    n_ins += 1
                con.execute(
                    "INSERT OR REPLACE INTO review_verdicts(kind, container_idx, kept_idx, verdict, "
                    "ja_text, zh_hant) VALUES('seg',?,?, 'ok', ?, ?)",
                    (ci, kept, ja, zh))
            con.execute(
                "INSERT OR REPLACE INTO review_verdicts(kind, container_idx, kept_idx, verdict) "
                "VALUES('ps', 75, -1, 'ok')")
            m75 = passed_anchor.get(75, 0)
            con.execute(
                "UPDATE hidden_files SET xp_file='SCDLSUB.EVX', method='manual', matched=? "
                "WHERE container_idx=75", (m75,))
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        print(f"DB 写入: update={n_upd} insert={n_ins}；container75 matched={m75} ps=ok")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
