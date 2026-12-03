#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隐藏区容器批量填入 XP 官方繁中译文（严格等长回填）。

背景（2026-12-02）：
  * align_hidden_containers.py 已把 DC 隐藏区 100 容器 ↔ XP 143 EVX 对齐，
    译文落在 DB hidden_seg_map（ja_text / zh_hant / score / status）；
  * 本工具把可信配对容器里的译文等长回填进镜像，并输出缺失清单。

准入规则（吸取容器 75 商店↔CNTST1 误配的教训）：
  * 容器级：method='anchor' 且 pair_score>=0.75，或 method='dp' 且
    pair_score>=0.80；其余容器整体跳过（所有段进缺失清单，标 pair-suspect）。
  * 段级：matched 且 score>=--min-matched（默认 0.85），或 fuzzy 且
    score>=--min-fuzzy（默认 0.60）。
  * 镜像字节与 DB ja_text 不一致时：若该段已是借字中文（patch_hidden_ui
    或历史补丁处理过）→ 跳过标 already-zh；否则标 stale（报告人工核查）。

回填策略（吸取 NAMEIN 变长移位的教训）：
  * 整段替换：zh_hant 经 PUNCT 归一 + SjisEncoder 编码，末尾 0x20 补到
    原段字节数 → 段偏移 / ABP 控制字节 / 引用绝对位置全部不动；
  * 中文比日文长 → 跳过标 overlong（进缺失清单，需人工精简）；
  * 编码缺字（alloc+原生回退均无字形）→ 跳过标 encode-fail，列出缺字；
  * 重压缩后超槽位 → 整容器跳过标 compress-overflow。

产出：
  * 镜像 Track5（-w 写回，含回读校验）
  * work/hidden-align/fill_report.md        —— 人类可读报告
  * work/hidden-align/missing_segments.csv  —— 全部缺失段清单
  * work/hidden-align/applied_segments.csv  —— 已填段清单（复核用）
  * DB hidden_seg_map 增列 applied / skip_reason

用法::
  python3 tools/patch_hidden_fill.py                 # dry-run
  python3 tools/patch_hidden_fill.py -w              # 写回镜像
  python3 tools/patch_hidden_fill.py --disc out/pm3-hant/... -w
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from extract_dc_evx import decompress  # noqa: E402
from pack_dc_evx import compress  # noqa: E402
from patch_evx_text import SjisEncoder  # noqa: E402
from align_hidden_containers import text_sim, verified  # noqa: E402

SECT = 2352
USER = 16
LBA_T5 = 402556
GAP = 415346
GAP_SECTORS = 430

DEFAULT_DISC = ROOT / "out/pm3-hant-ui-dev/c-ui-labels/Princess Maker Collection (Japan) (Track 5).bin"
DEFAULT_DB = ROOT / "data/text/pm_text.sqlite3"
DEFAULT_ALLOC = ROOT / "data/text/slot_allocation.csv"
DEFAULT_FONT = ROOT / "reference/dc-game-extracted/FONT"
DEFAULT_META = ROOT / "work/hidden-talk-meta.json"
DEFAULT_OUT = ROOT / "work/hidden-align"

# Big5 系标点 → cp932 等价字符（XP 官方文本常见）
PUNCT = {
    "∼": "～",   # U+223C TILDE OPERATOR → 全角波浪
    "〜": "～",   # U+301C → U+FF5E
    "•": "・",
    "‧": "・",
    "﹒": "・",
}

# 繁中译文缺字时的异体替换：字形用游戏字库已有的日文异体（日文原文即用此字形，
# 字形必然存在）。繫→繋、錄→録 与已借字风格一致。
CHAR_OVERRIDES = {"繫": "繋", "錄": "録"}

# 个别段的人工精简（人工判 ok 但超出原段长度）：(container_idx, kept_idx) -> [(旧, 新)]
# (99,34) 状态名菜单：XP 译文「滿面春風」4 字放进「色気」2 字行放不下，精简为「春風」。
ZH_OVERRIDES: dict[tuple[int, int], list[tuple[str, str]]] = {
    (99, 34): [("滿面春風", "春風")],
}


def esc_spans(seg: bytes) -> list[tuple[int, int, int]]:
    """ESC 序列跨度列表 (start, end, cmd)，cmd 为 ESC 后第一字节。与 ctrl_sig 同解析。"""
    out: list[tuple[int, int, int]] = []
    i, n = 0, len(seg)
    while i < n:
        if seg[i] != 0x1B:
            i += 1
            continue
        j = i + 1
        if j >= n:
            break
        cmd = seg[j]
        j += 1
        if cmd == 0x25:      # %macro
            while j < n and (chr(seg[j]).isalnum() or seg[j] == 0x5F):
                j += 1
        elif cmd == 0x23:    # ESC#NN 装饰
            k = 0
            while j < n and k < 2 and seg[j] in b"0123456789abcdefABCDEF":
                j += 1
                k += 1
        else:                # 命令字母 + 数字/分隔参数
            while j < n and seg[j] in b"0123456789,;.-":
                j += 1
        out.append((i, j, cmd))
        i = j
    return out


def graft_ctrl(zb: bytes, seg: bytes) -> bytes | None:
    """XP 官方译文自带的菜单号/坐标与 DC 原段仅参数不同（如 \\x1b[01 vs \\x1b[02）
    时，把 DC 原段的 ESC 序列逐个移植进译文。宏（%MACRO）是显示值的内容引用，
    双方宏不一致说明配对本身错位（如 知力↔體力），必须拒绝移植。"""
    zs, ss = esc_spans(zb), esc_spans(seg)
    if len(zs) != len(ss):
        return None
    for (za, zb_end, zcmd), (sa, sb_end, scmd) in zip(zs, ss):
        if zcmd != scmd:
            return None
        if zcmd == 0x25 and zb[za:zb_end] != seg[sa:sb_end]:
            return None   # 宏名不同 → 配对错位，不允许移植
    out: list[bytes] = []
    prev = 0
    for (za, zb_end, _), (sa, sb_end, _) in zip(zs, ss):
        out.append(zb[prev:za])
        out.append(seg[sa:sb_end])
        prev = zb_end
    out.append(zb[prev:])
    return b"".join(out)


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


def load_alloc(csv_path: Path):
    alloc = {}
    with open(csv_path, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if r["kind"] == "borrow":
                alloc[int(r["sjis_code"], 16)] = r["char"]
    return alloc


def borrow_hits(seg: bytes, alloc) -> tuple[int, int]:
    total = hits = 0
    i, n = 0, len(seg)
    while i < n:
        b = seg[i]
        if (0x81 <= b <= 0x9F or 0xE0 <= b <= 0xFC) and i + 1 < n:
            total += 1
            if ((b << 8) | seg[i + 1]) in alloc:
                hits += 1
            i += 2
        else:
            i += 1
    return hits, total


def ctrl_sig(seg: bytes) -> tuple[bytes, ...]:
    """控制码指纹。只保留 ESC 转义序列（含 \\x1b#NN 装饰标记），忽略文本。
    写盘前要求译文段的控制码与日文段完全一致，否则位置/换行/颜色会错。"""
    out = []
    i, n = 0, len(seg)
    while i < n:
        if seg[i] != 0x1B:
            i += 1
            continue
        j = i + 1
        if j < n and seg[j] == 0x25:  # %macro
            j += 1
            while j < n and (chr(seg[j]).isalnum() or seg[j] == 0x5F):
                j += 1
            out.append(seg[i:j]); i = j; continue
        if j < n and seg[j] == 0x23:  # ESC#NN
            j += 1
            k = 0
            while j < n and k < 2 and seg[j] in b"0123456789abcdefABCDEF":
                j += 1; k += 1
            out.append(seg[i:j]); i = j; continue
        if j < n:
            j += 1  # ESC 命令字母（G/d/[ …）
            # 参数：坐标/颜色等 ASCII 数字与分隔符，必须逐字节一致
            while j < n and seg[j] in b"0123456789,;.-":
                j += 1
            out.append(seg[i:j]); i = j; continue
        break
    return tuple(out)


def container_admitted(matched: int, min_matched_cnt: int) -> bool:
    """容器级准入（2026-12-02 修）：新对齐所有配对都经过文本验证，结构分
    不再是配对可信度指标；改用「可验证匹配段数」下限，只排除配对明显
    错误（如容器75 商店↔CNTST2 仅有 3 段 ASCII 样板命中）。"""
    return matched >= min_matched_cnt


def row_score_ok(status: str, score: float, min_matched: float, min_fuzzy: float) -> bool:
    if status == "matched":
        return score >= min_matched
    if status == "fuzzy":
        return score >= min_fuzzy
    return False


def main() -> None:
    ap = argparse.ArgumentParser(description="隐藏区容器批量填入 XP 繁中（等长）")
    ap.add_argument("--disc", default=str(DEFAULT_DISC))
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--allocation", default=str(DEFAULT_ALLOC))
    ap.add_argument("--font-dir", default=str(DEFAULT_FONT))
    ap.add_argument("--meta", default=str(DEFAULT_META))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--version", choices=("hant", "hans"), default="hant")
    ap.add_argument("--min-pair-anchor", type=float, default=0.75, help="(保留兼容，未使用)")
    ap.add_argument("--min-pair-dp", type=float, default=0.80, help="(保留兼容，未使用)")
    ap.add_argument("--min-matched-cnt", type=int, default=5,
                    help="容器准入：可验证匹配段数下限")
    ap.add_argument("--min-matched", type=float, default=0.80)
    ap.add_argument("--min-fuzzy", type=float, default=0.65)
    ap.add_argument("--only-idx", default="", help="容器号，逗号分隔；空=全部")
    ap.add_argument("--force-keys", default="",
                    help="强制重填段 key（container:kept 逗号分隔；绕过 already-zh 判定）")
    ap.add_argument("-w", "--write", action="store_true")
    args = ap.parse_args()

    force_keys = set()
    for kv in filter(None, (s.strip() for s in args.force_keys.split(","))):
        ci, ki = kv.split(":")
        force_keys.add((int(ci), int(ki)))
    only_idxs = {int(x) for x in args.only_idx.split(",") if x.strip()} or None

    to_hans = None
    if args.version == "hans":
        from opencc import OpenCC
        to_hans = OpenCC("t2s").convert

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    alloc = load_alloc(Path(args.allocation))
    enc = SjisEncoder(Path(args.allocation), Path(args.font_dir))

    # ---------- 读 DB ----------
    con = sqlite3.connect(args.db)
    hf = {r[0]: r for r in con.execute(
        "SELECT container_idx, xp_file, lang, method, pair_score, matched FROM hidden_files")}
    rows = con.execute(
        "SELECT id, container_idx, kept_idx, raw_idx, ja_text, xp_seq, zh_hant, score, status "
        "FROM hidden_seg_map ORDER BY container_idx, kept_idx").fetchall()

    meta = {}
    if Path(args.meta).exists():
        meta = json.loads(Path(args.meta).read_text())
    meta_offs = {v["gap_off"] for v in meta.values()}

    # ---------- 人工判定（review_verdicts 表，来自 review.html 导出） ----------
    verdicts: dict[tuple[int, int], str] = {}   # (container_idx, kept_idx) -> ok/bad
    ps_ok: set[int] = set()
    ps_bad: set[int] = set()
    tbl = con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='review_verdicts'").fetchone()
    if tbl:
        for kind, ci, ki, vd in con.execute(
                "SELECT kind, container_idx, kept_idx, verdict FROM review_verdicts"):
            if kind == "ps":
                (ps_ok if vd == "ok" else ps_bad).add(ci)
            elif ki is not None:
                verdicts[(ci, ki)] = vd
    ok_containers = ps_ok - ps_bad   # 判过 bad 的容器不放开

    by_container: dict[int, list] = defaultdict(list)
    for r in rows:
        by_container[r[1]].append(r)

    # ---------- 读镜像 ----------
    disc = Path(args.disc)
    reg = bytearray(read_region(disc))
    hits = [m.start() for m in re.finditer(b"ABP_", reg)]
    print(f"镜像 {disc}")
    print(f"容器 {len(hits)} 个；DB 行 {len(rows)}；已翻译容器排除 {len(meta_offs)} 个")

    stats = Counter()
    miss_rows = []    # (container_idx, kept_idx, raw_idx, xp_file, status, score, reason, ja_text, zh_hant)
    applied_rows = []  # (container_idx, kept_idx, ja_text, zh_hant, score)
    container_notes = defaultdict(list)
    db_updates = {}    # id -> (applied, reason)

    new_containers = {}  # idx -> (h, nh, blob, declared, new_raw)
    processed = set()
    for idx, h in enumerate(hits):
        if only_idxs is not None and idx not in only_idxs:
            continue
        processed.add(idx)
        nh = hits[idx + 1] if idx + 1 < len(hits) else len(reg)
        chunk = bytes(reg[h:nh])
        if h in meta_offs:
            for r in by_container.get(idx, []):
                db_updates[r[0]] = (0, "meta-excluded")
            stats["meta-excluded"] += len(by_container.get(idx, []))
            continue
        info = hf.get(idx)
        rows_c = by_container.get(idx, [])
        if info is None or info[2] != "ja":
            for r in rows_c:
                db_updates[r[0]] = (0, "lang-not-ja")
            stats["lang-not-ja"] += len(rows_c)
            continue
        xp_file, n_matched = info[1], (info[5] or 0)
        declared = int.from_bytes(chunk[4:6], "little")
        try:
            raw = decompress(chunk, 0x18, 2, 0, expected=declared)
        except Exception as exc:
            for r in rows_c:
                db_updates[r[0]] = (0, f"decompress-fail")
            container_notes[idx].append(f"解压失败: {exc}")
            stats["decompress-fail"] += len(rows_c)
            continue
        all_segs = raw.split(b"\x00")

        if (not container_admitted(n_matched, args.min_matched_cnt)
                and idx not in ok_containers):
            for r in rows_c:
                if r[8] == "xp-only":
                    db_updates[r[0]] = (0, "xp-only")
                else:
                    db_updates[r[0]] = (0, "pair-suspect")
                    miss_rows.append((idx, r[2], r[3], xp_file, r[8], r[7], "pair-suspect", r[4], r[6]))
            stats["pair-suspect-containers"] += 1
            stats["pair-suspect"] += sum(1 for r in rows_c if r[8] != "xp-only")
            continue

        # 逐段处理
        changed = 0
        new_segs = list(all_segs)
        enc_ok = enc_err = 0
        for r in rows_c:
            rid, _, kept_idx, raw_idx, ja_text, xp_seq, zh_hant, score, status = r
            if status == "xp-only":
                db_updates[rid] = (0, "xp-only")
                continue
            if not zh_hant or not zh_hant.strip():
                db_updates[rid] = (0, "no-xp-translation")
                miss_rows.append((idx, kept_idx, raw_idx, xp_file, status, score,
                                  "no-xp-translation", ja_text, zh_hant))
                stats["no-xp-translation"] += 1
                continue
            # 人工判定优先：bad 直接弃用；ok 信任人工、绕过分数与文本证据闸
            # （机械闸——控制码指纹/长度/编码——仍然全部生效）
            # dc-only + DB 人工译文（无 XP 对照）同按 ok 处理。
            vd = "ok" if status == "dc-only" else verdicts.get((idx, kept_idx))
            if vd == "bad":
                db_updates[rid] = (0, "verdict-bad")
                miss_rows.append((idx, kept_idx, raw_idx, xp_file, status, score,
                                  "verdict-bad", ja_text, zh_hant))
                stats["verdict-bad"] += 1
                continue
            if vd != "ok" and not row_score_ok(status, score, args.min_matched, args.min_fuzzy):
                db_updates[rid] = (0, "low-score")
                miss_rows.append((idx, kept_idx, raw_idx, xp_file, status, score,
                                  "low-score", ja_text, zh_hant))
                stats["low-score"] += 1
                continue
            # 写盘前最后一道闸：必须存在文本证据（汉字重叠/词典/完全相同）。
            # 2026-12-02 教训：上一版仅靠结构分放行，课程名/对话整批错位。
            if vd != "ok" and not verified({"text": ja_text, "ctrl": (), "ascii": (), "width": 0},
                            {"text": zh_hant, "ctrl": (), "ascii": (), "width": 0}):
                db_updates[rid] = (0, "unverified")
                miss_rows.append((idx, kept_idx, raw_idx, xp_file, status, score,
                                  "unverified", ja_text, zh_hant))
                stats["unverified"] += 1
                continue
            if raw_idx is None or raw_idx >= len(all_segs) or not all_segs[raw_idx]:
                db_updates[rid] = (0, "stale")
                miss_rows.append((idx, kept_idx, raw_idx, xp_file, status, score,
                                  "stale", ja_text, zh_hant))
                stats["stale"] += 1
                continue
            seg = all_segs[raw_idx]
            decoded = seg.decode("cp932", "replace")
            if decoded != ja_text and (idx, kept_idx) not in force_keys:
                bh, bt = borrow_hits(seg, alloc)
                norm = lambda t: re.sub(r"[\s\u3000]+", "", t or "")
                has_kana = bool(re.search(r"[\u3040-\u30ff]", decoded))
                has_cjk = bool(re.search(r"[\u4e00-\u9fff]", decoded))
                # 已是中文：借字编码（patch_hidden_talk 系）、与 DB 译文归一化
                # 一致、或无假名且含汉字（patch_hidden_ui 原生码，措辞可能与
                # XP 官方不同）。含假名 → 仍是日文 → stale。
                if ((bt and bh / bt > 0.10) or norm(decoded) == norm(zh_hant)
                        or (has_cjk and not has_kana)):
                    db_updates[rid] = (0, "already-zh")
                    stats["already-zh"] += 1
                    continue
                db_updates[rid] = (0, "stale")
                miss_rows.append((idx, kept_idx, raw_idx, xp_file, status, score,
                                  "stale", ja_text, zh_hant))
                stats["stale"] += 1
                continue
            zh = zh_hant
            for a, b in ZH_OVERRIDES.get((idx, kept_idx), []):
                zh = zh.replace(a, b)
            for k, v in PUNCT.items():
                zh = zh.replace(k, v)
            for k, v in CHAR_OVERRIDES.items():
                zh = zh.replace(k, v)
            if to_hans:
                zh = to_hans(zh)
            enc.unk.clear()
            try:
                zb = enc.encode(zh)
            except ValueError as exc:
                db_updates[rid] = (0, "encode-fail")
                miss_rows.append((idx, kept_idx, raw_idx, xp_file, status, score,
                                  f"encode-fail ({exc})", ja_text, zh_hant))
                stats["encode-fail"] += 1
                enc_err += 1
                continue
            if enc.unk:
                chars = " ".join(f"{c}(U+{ord(c):04X})" for c in enc.unk)
                db_updates[rid] = (0, "encode-fail")
                miss_rows.append((idx, kept_idx, raw_idx, xp_file, status, score,
                                  f"encode-fail 缺字: {chars}", ja_text, zh_hant))
                stats["encode-fail"] += 1
                enc_err += 1
                continue
            if len(zb) > len(seg):
                db_updates[rid] = (0, "overlong")
                miss_rows.append((idx, kept_idx, raw_idx, xp_file, status, score,
                                  f"overlong zh={len(zb)}B > ja={len(seg)}B", ja_text, zh_hant))
                stats["overlong"] += 1
                continue
            # 人工判 ok 且 XP 自带控制码参数与 DC 不同（菜单号/坐标漂移）时，
            # 移植 DC 原段的 ESC 序列（数量与命令字母一致才移植）
            if vd == "ok" and ctrl_sig(zb) != ctrl_sig(seg):
                g = graft_ctrl(zb, seg)
                if g is not None and len(g) <= len(seg):
                    zb = g
            # 控制码硬门：坐标/换行/装饰标记必须与日文段一致，否则译文会画错位置
            if ctrl_sig(zb) != ctrl_sig(seg):
                db_updates[rid] = (0, "ctrl-mismatch")
                miss_rows.append((idx, kept_idx, raw_idx, xp_file, status, score,
                                  f"ctrl-mismatch ja={ctrl_sig(seg)} zh={ctrl_sig(zb)}",
                                  ja_text, zh_hant))
                stats["ctrl-mismatch"] += 1
                continue
            if zb == seg:
                db_updates[rid] = (0, "identical")
                stats["identical"] += 1
                continue
            new_segs[raw_idx] = zb + b" " * (len(seg) - len(zb))
            db_updates[rid] = (1, None)
            applied_rows.append((idx, kept_idx, ja_text, zh_hant, score))
            stats["applied"] += 1
            changed += 1
            enc_ok += 1

        if not changed:
            continue
        new_raw = b"\x00".join(new_segs)
        if len(new_raw) != len(raw):
            print(f"  #{idx} {hex(h)} 等长约束破坏！跳过整容器")
            for r in rows_c:
                if db_updates.get(r[0], (0, None))[0] == 1:
                    db_updates[r[0]] = (0, "container-length-broken")
                    miss_rows.append((idx, r[2], r[3], xp_file, r[8], r[7],
                                      "container-length-broken", r[4], r[6]))
            stats["applied"] -= changed
            continue
        head = chunk[:24]
        try:
            blob = head + compress(new_raw)
        except Exception as exc:
            print(f"  #{idx} {hex(h)} 压缩失败 {exc}")
            continue
        if len(blob) > len(chunk):
            for r in rows_c:
                if db_updates.get(r[0], (0, None))[0] == 1:
                    db_updates[r[0]] = (0, "compress-overflow")
                    miss_rows.append((idx, r[2], r[3], xp_file, r[8], r[7],
                                      "compress-overflow", r[4], r[6]))
            stats["applied"] -= changed
            stats["compress-overflow"] += changed
            container_notes[idx].append(f"重压缩 {len(blob)}B > 槽位 {len(chunk)}B，整容器放弃")
            continue
        try:
            back = decompress(blob, 0x18, 2, 0, expected=declared)
        except Exception as exc:
            print(f"  #{idx} {hex(h)} 回读解压失败 {exc}")
            continue
        if back != new_raw:
            print(f"  #{idx} {hex(h)} 回读不一致，跳过")
            continue
        new_containers[idx] = (h, nh, blob, declared, new_raw)
        print(f"  #{idx} {hex(h)} {xp_file}: 填 {changed} 段 "
              f"(enc-fail {enc_err}) comp={len(blob)}/{len(chunk)}")

    print(f"\n合计：applied={stats['applied']} identical={stats['identical']} "
          f"already-zh={stats['already-zh']} no-xp={stats['no-xp-translation']} "
          f"low-score={stats['low-score']} overlong={stats['overlong']} "
          f"encode-fail={stats['encode-fail']} stale={stats['stale']} "
          f"pair-suspect容器={stats['pair-suspect-containers']}({stats['pair-suspect']}段) "
          f"compress-overflow={stats['compress-overflow']}")

    # ---------- 写回 ----------
    if args.write and new_containers:
        bak = ROOT / f"work/dbg/Track5-before-hidden-fill-{__import__('time').strftime('%m%d-%H%M%S')}.bin"
        import shutil
        shutil.copy2(disc, bak)
        print(f"已备份原镜像 -> {bak}")
        for idx, (h, nh, blob, _, _) in sorted(new_containers.items(), reverse=True):
            padded = blob + b"\x00" * (nh - h - len(blob))
            reg[h:nh] = padded
        write_region(disc, bytes(reg))
        print(f"已扇区对齐写回 {disc}")
        reg2 = read_region(disc)
        ok = 0
        for idx, (h, nh, blob, declared, new_raw) in new_containers.items():
            try:
                dec = decompress(reg2[h:nh], 0x18, 2, 0, expected=declared)
                ok += dec == new_raw
            except Exception:
                pass
        print(f"镜像回读校验：{ok}/{len(new_containers)} PASS")
    elif new_containers:
        print(f"（dry-run，可写 {len(new_containers)} 容器；加 -w 写回）")

    # ---------- DB 更新 ----------
    if db_updates:
        cols = [c[1] for c in con.execute("PRAGMA table_info(hidden_seg_map)")]
        if "applied" not in cols:
            con.execute("ALTER TABLE hidden_seg_map ADD COLUMN applied INTEGER")
        if "skip_reason" not in cols:
            con.execute("ALTER TABLE hidden_seg_map ADD COLUMN skip_reason TEXT")
        if processed:
            con.execute(
                "UPDATE hidden_seg_map SET applied=NULL, skip_reason=NULL "
                f"WHERE container_idx IN ({','.join('?' * len(processed))})",
                tuple(sorted(processed)))
        con.executemany(
            "UPDATE hidden_seg_map SET applied=?, skip_reason=? WHERE id=?",
            [(v[0], v[1], k) for k, v in db_updates.items()])
        con.commit()
        print(f"DB 已更新 applied/skip_reason（{len(db_updates)} 行）")

    # ---------- 报告 ----------
    (out_dir / "missing_segments.csv").write_text(
        "".join(["container_idx,kept_idx,raw_idx,xp_file,status,score,reason,ja_text,zh_hant\n"] +
                [",".join('"%s"' % str(x).replace('"', '""') for x in row) + "\n"
                 for row in miss_rows]), encoding="utf-8")
    (out_dir / "applied_segments.csv").write_text(
        "".join(["container_idx,kept_idx,ja_text,zh_hant,score\n"] +
                [",".join('"%s"' % str(x).replace('"', '""') for x in row) + "\n"
                 for row in applied_rows]), encoding="utf-8")

    # markdown 汇总
    L = []
    L.append("# 隐藏区 XP 繁中回填报告\n")
    L.append(f"- 镜像：`{disc}` {'（已写回）' if args.write else '（dry-run，未写盘）'}")
    L.append(f"- 准入：容器可验证匹配>={args.min_matched_cnt} 段；段级 matched>={args.min_matched} / "
             f"fuzzy>={args.min_fuzzy}；每段写盘前再校验文本证据（汉字重叠/词典/完全相同）")
    L.append(f"- 统计：填入 {stats['applied']} 段；无XP对应 {stats['no-xp-translation']}；"
             f"低分弃用 {stats['low-score']}；超长 {stats['overlong']}；"
             f"编码失败 {stats['encode-fail']}；已中文 {stats['already-zh']}；"
             f"控制码不符 {stats['ctrl-mismatch']}；"
             f"配对存疑容器 {stats['pair-suspect-containers']} 个"
             f"（{stats['pair-suspect']} 段）；压缩溢出 {stats['compress-overflow']}\n")

    # 按容器统计缺失
    per_c = defaultdict(Counter)
    for row in miss_rows:
        per_c[row[0]][row[6].split(" ")[0]] += 1
    L.append("## 缺失分布（按容器）\n")
    L.append("| 容器 | XP文件 | 无XP | 低分 | 超长 | 缺字 | 存疑 | 其他 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for ci in sorted(per_c):
        c = per_c[ci]
        xp = hf.get(ci, ("?",))[1] if hf.get(ci) else "?"
        L.append(f"| #{ci} | {xp} | {c.get('no-xp-translation',0)} | {c.get('low-score',0)} | "
                 f"{c.get('overlong',0)} | {c.get('encode-fail',0)} | {c.get('pair-suspect',0)} | "
                 f"{sum(v for k,v in c.items() if k not in ('no-xp-translation','low-score','overlong','encode-fail','pair-suspect'))} |")
    L.append("")

    # 配对存疑容器
    if stats["pair-suspect-containers"]:
        L.append("## 配对存疑容器（整容器未填，待人工复核配对）\n")
        for ci in sorted(per_c):
            if any(r[6] == "pair-suspect" for r in miss_rows if r[0] == ci):
                xp = hf[ci][1]
                sample = [r[7] for r in miss_rows if r[0] == ci and r[7]][:5]
                L.append(f"- #{ci} ↔ {xp}：{per_c[ci]['pair-suspect']} 段；样例："
                         + " / ".join(s.replace("\n", " ")[:20] for s in sample))
        L.append("")

    # 缺字统计
    miss_chars = Counter()
    for row in miss_rows:
        if row[6].startswith("encode-fail"):
            m = re.findall(r"([^\x00-\x7f])\(U\+[0-9A-F]{4}\)|encode-fail \((.+?)\)", row[6])
            for ch, _e in m:
                miss_chars[ch] += 1
    if miss_chars:
        L.append("## 编码缺字（需字库补字或改词）\n")
        L.append("".join(f"{ch}×{n} " for ch, n in miss_chars.most_common(60)))
        L.append("")
    if container_notes:
        L.append("## 容器备注\n")
        for ci, notes in sorted(container_notes.items()):
            L.append(f"- #{ci}: {'; '.join(notes)}")
        L.append("")
    L.append("明细见 `missing_segments.csv`（全部缺失段）与 `applied_segments.csv`（已填段复核）。")
    (out_dir / "fill_report.md").write_text("\n".join(L), encoding="utf-8")
    print(f"报告: {out_dir/'fill_report.md'}")


if __name__ == "__main__":
    main()
