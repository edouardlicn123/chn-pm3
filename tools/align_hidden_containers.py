#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DC 隐藏区容器 ↔ XP 繁中 EVX 结构对齐，并把官方译文写入数据库。

背景：
  DC 繁中版常规区仅 44 个 EVX（日文，已在 DB 与 XP 中文按 seq 对齐）；
  隐藏区另有 100 个 ABP 容器。其中 4 个（93/96/97/98）是官方繁中
  （借字编码：SJIS 码位 → 中文字形，须用 slot_allocation.csv 解码），
  其余 96 个是日文。XP 繁中版 PM3SYS0.FPA 含 143 个 EVX（Big5 官方
  译文，DB 源 pm3xp），其中 99 个在 DC 常规区无对应——其 DC 侧文本
  就在隐藏容器里。

对齐原理（两层）：
  1. 容器↔文件配对：「过滤段数 + 控制码序列多重集 + ASCII 片段」
     签名打分取候选，再做逐段 DP 对齐验证。
  2. 段↔段对齐：双侧同一 keep-filter（seq 口径一致），带状 DP
     （gap 罚分、|i-j|<=band），相似度 = 控制码 0.5 + ASCII 0.3 +
     宽度 0.2（Big5/SJIS 汉字均 2 字节，宽度可比）；中文容器另有
     文本精确匹配加成。

产出：
  work/hidden-align/pairs.csv / segmap.csv
  DB 表 hidden_files / hidden_seg_map（--apply）
"""
import argparse
import csv
import re
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from extract_dc_evx import decompress  # noqa: E402
from export_hidden_containers import read_region  # noqa: E402

CJK = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
GAP_PEN = -0.18
MATCH_MIN = 0.40  # DP 中低于此值的配对按折扣计分


# ---------- 借字解码 ----------

def load_alloc(csv_path):
    """sjis_code -> char（仅 kind='borrow' 的借字行，559 个）。"""
    alloc = {}
    with open(csv_path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["kind"] == "borrow":
                alloc[int(r["sjis_code"], 16)] = r["char"]
    return alloc


def decode_borrow(seg, alloc):
    """借字编码解码：双字节码查 alloc，查不到按 cp932。"""
    out = []
    i, n = 0, len(seg)
    while i < n:
        b = seg[i]
        if (0x81 <= b <= 0x9F or 0xE0 <= b <= 0xFC) and i + 1 < n:
            code = (b << 8) | seg[i + 1]
            out.append(alloc.get(code) or bytes(seg[i:i + 2]).decode("cp932", "replace"))
            i += 2
        elif 0xA1 <= b <= 0xDF:
            out.append(bytes([b]).decode("cp932", "replace"))
            i += 1
        else:
            out.append(chr(b))
            i += 1
    return "".join(out)


def count_borrow_hits(segs, alloc):
    total = hits = 0
    for s in segs:
        i, n = 0, len(s)
        while i < n:
            b = s[i]
            if (0x81 <= b <= 0x9F or 0xE0 <= b <= 0xFC) and i + 1 < n:
                total += 1
                if ((b << 8) | s[i + 1]) in alloc:
                    hits += 1
                i += 2
            else:
                i += 1
    return hits, total


# ---------- 段过滤（与 export_pm3xp_text 口径一致） ----------

def is_keep(seg, text):
    if not text:
        return False
    if seg.startswith(b"EVX0"):
        return False
    if any(b < 0x20 and b not in (9, 10, 13, 0x1B) for b in seg):
        return False
    if seg[:1] == b"\x0c":
        return False
    if CJK.search(text):
        return True
    return len(seg) >= 2 and all(0x20 <= b <= 0x7E or b in (9, 10, 13, 0x1B) for b in seg)


def decode_big5(seg):
    for enc in ("big5", "cp950", "big5hkscs"):
        try:
            return seg.decode(enc)
        except UnicodeDecodeError:
            continue
    return seg.decode("big5", "replace")


# ---------- 段特征 ----------

def ctrl_seqs(seg):
    out = []
    i, n = 0, len(seg)
    while i < n:
        if seg[i] == 0x1B:
            j = i + 1
            if j < n and seg[j] == 0x25:  # \x1b%macro
                j += 1
                while j < n and (chr(seg[j]).isalnum() or seg[j] == 0x5F):
                    j += 1
                out.append(seg[i:j])
                i = j
                continue
            while j < n and not (0x40 <= seg[j] <= 0x7E):
                j += 1
            if j < n:
                out.append(seg[i:j + 1])
                i = j + 1
            else:
                break
        else:
            i += 1
    return tuple(out)


def ascii_runs(seg):
    skip = set()
    for s in ctrl_seqs(seg):
        k = seg.find(s)
        while k >= 0:
            skip.update(range(k, k + len(s)))
            k = seg.find(s, k + 1)
    clean = bytes(b for i, b in enumerate(seg) if i not in skip)
    return tuple(m.group() for m in re.finditer(rb"[\x20-\x7e]+", clean))


def width_of(seg):
    """显示宽度（去尾部补格）：汉字 2，ASCII 1。"""
    s = seg.rstrip(b" \x81\x40\x20")
    a = sum(1 for b in s if 0x20 <= b <= 0x7E or b in (9, 10, 13, 0x1B))
    return a + (len(s) - a)


def features(seg, text):
    return {
        "ctrl": ctrl_seqs(seg),
        "ascii": ascii_runs(seg),
        "width": width_of(seg),
        "text": text,
    }


def norm_text(t):
    return re.sub(r"[\s\u3000]+", "", t)


# ---------- 文本相似度（2026-12-02 修：原 sim 对短标签/对话完全文本盲） ----------
# 旧 sim = 控制码0.5+ASCII0.3+宽度0.2。课程名这类无 ASCII、控制码相同的
# 2-4 字标签，所有候选都拿满分 → DP 只能按位置硬配，而 XP 列表顺序与 DC
# 不同 → 系统性错位（実証：料理→舞蹈、鉱山→女傭、音楽→料理，46 容器全错）。
#
# 新判据：日文汉字（jp2t 归一为繁体字形）与中文译文的双向覆盖率 F1，
#         叠加平行语料词典命中（常规区 44 EVX 的 5090 组精确句对统计）。
#         正负样本标定（1500 正 / 1500 随机负）：阈值 0.30 时正样本通过
#         26%、负样本误通过 0%，是近乎零误报的判据。

_JP2T = None
_LEX = None


def _load_text_resources():
    global _JP2T, _LEX
    if _JP2T is None:
        p = ROOT / "data/text/jp2t_chars.json"
        _JP2T = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        p2 = ROOT / "data/text/ja_zh_lexicon.json"
        _LEX = json.loads(p2.read_text(encoding="utf-8")) if p2.exists() else {}


def _norm_jp(t: str) -> str:
    _load_text_resources()
    return "".join(_JP2T.get(c, c) for c in t)


def text_sim(ja: str, zh: str):
    """日文原文 ↔ 中文译文 的可验证相似度。

    返回 None 表示「无文本判据」（一侧完全无汉字，如纯假名台词），
    调用方不应把 None 当作匹配证据。
    """
    if not ja or not zh:
        return None
    a = set(CJK.findall(_norm_jp(ja)))
    b = set(CJK.findall(zh))
    if not a or not b:
        return None
    cov = len(a & b) / len(a)      # 日文汉字被译文覆盖
    prec = len(a & b) / len(b)     # 译文汉字被日文覆盖
    s = 2 * cov * prec / (cov + prec) if (cov + prec) else 0.0
    # 词典命中：日文里的汉字词，其平行语料高频译文出现在候选里
    _load_text_resources()
    for w in re.findall(r"[\u4e00-\u9fff]{2,4}", ja):
        ent = _LEX.get(w)
        if ent and ent["zh"] in zh:
            s = min(1.0, s + 0.5)
            break
    return s


# 文本可验证阈值：低于此值不能作为配对证据（正负样本标定，负样本误通过 0%）
TEXT_MIN = 0.30
# 仅供对齐骨架用的结构权重（文本不可验证时权重很低，避免"假满分"）
STRUCT_ONLY_CAP = 0.35


def sim(a, b, exact_bonus=True):
    t = text_sim(a["text"], b["text"])
    ca, cb = a["ctrl"], b["ctrl"]
    s_ctrl = 1.0 if ca == cb else (sum(1 for x, y in zip(ca, cb) if x == y)
                                   / max(len(ca), len(cb), 1))
    aa, ab = a["ascii"], b["ascii"]
    if aa or ab:   # 双方都空时不算信息（旧实现给满分 0.3，是系统性错位主因）
        A, B = Counter(aa), Counter(ab)
        s_ascii = sum((A & B).values()) / max(1, sum((A | B).values()))
    else:
        s_ascii = 0.0
    wa, wb = a["width"], b["width"]
    s_w = 1 - abs(wa - wb) / max(wa, wb, 1)
    s_struct = 0.30 * s_ctrl + 0.15 * s_ascii + 0.10 * s_w
    if t is None:
        s = min(STRUCT_ONLY_CAP, s_struct + 0.20)   # 无文本判据：封顶，不足以当作证据
    else:
        s = s_struct + 0.45 * t
    if exact_bonus and a["text"] and norm_text(a["text"]) == norm_text(b["text"]):
        s = 1.0
    return min(s, 1.0)


def verified(a, b) -> bool:
    """配对是否具备文本证据（用于写盘前的最后一道闸）。"""
    if a["text"] and norm_text(a["text"]) == norm_text(b["text"]):
        return True
    t = text_sim(a["text"], b["text"])
    return t is not None and t >= TEXT_MIN


# ---------- 数据加载 ----------

def load_dc_containers(disc_path, alloc):
    reg = read_region(Path(disc_path))
    hits = [m.start() for m in re.finditer(b"ABP_", reg)]
    out = []
    for i, h in enumerate(hits):
        nh = hits[i + 1] if i + 1 < len(hits) else len(reg)
        chunk = reg[h:nh]
        declared = int.from_bytes(chunk[4:6], "little")
        try:
            raw = decompress(chunk, 0x18, 2, 0, expected=declared)
        except Exception as e:
            out.append(dict(idx=i, off=h, raw=None, err=str(e)[:40]))
            continue
        all_segs = raw.split(b"\x00")
        bh, bt = count_borrow_hits(all_segs, alloc)
        is_zh = bt > 0 and bh / bt > 0.10
        kept = []
        for ri, s in enumerate(all_segs):
            if not s:
                continue
            if is_zh:
                text = decode_borrow(s, alloc)
            else:
                text = bytes(s).decode("cp932", "replace")
            if is_keep(s, text):
                kept.append((ri, s, features(s, text)))
        out.append(dict(idx=i, off=h, raw=raw, segs=all_segs, kept=kept,
                        is_zh=is_zh, borrow_ratio=(bh / bt if bt else 0), err=None))
    return out


def load_xp_files(db_path, exclude_shared=True):
    con = sqlite3.connect(db_path)
    files = {}
    if exclude_shared:
        # DC 常规区已有的 44 个文件已按文件名与 XP 对齐，排除防止误占
        shared = {r[0].upper() for r in con.execute(
            "SELECT f.rel_path FROM files f JOIN sources s "
            "ON s.source_id=f.source_id WHERE s.code='dc'")}
    else:
        shared = set()
    rows = con.execute(
        "SELECT f.file_id, f.rel_path FROM files f JOIN sources s "
        "ON s.source_id=f.source_id WHERE s.code='pm3xp' ORDER BY f.rel_path"
    ).fetchall()
    for fid, rel in rows:
        if rel.upper() in shared:
            continue
        units = con.execute(
            "SELECT seq, text, raw_hex FROM units WHERE file_id=? ORDER BY seq",
            (fid,)).fetchall()
        kept = []
        for seq, text, hx in units:
            seg = bytes.fromhex(hx)
            kept.append((seq, seg, features(seg, decode_big5(seg))))
        files[rel] = kept
    con.close()
    return files


def bag(feat_list):
    c = Counter()
    for _, _, f in feat_list:
        c.update(f["ctrl"])
        c.update(f["ascii"])
    return c


def bag_sim(b1, b2):
    inter = sum((b1 & b2).values())
    union = sum((b1 | b2).values())
    return inter / union if union else 0.0


# ---------- 带状 DP 对齐 ----------

def align_dp(kept_a, kept_b, band=24):
    """返回 detail: [(i_a, j_b|None, sim)]，允许双向 gap。

    2026-12-02 修：只在**具备文本证据**时才允许 diag 配对，否则一律走 gap。
    旧版对所有候选给近似满分 → 一旦 XP 侧多一段就整体串位（课程名/对话
    全错）。现在宁可留空（进缺失清单），也不产生无证据配对。
    """
    n, m = len(kept_a), len(kept_b)
    NEG = float("-inf")
    dp = [[NEG] * (m + 1) for _ in range(n + 1)]
    bt = [[None] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0.0
    for i in range(n + 1):
        # 边界列 j=0/j=m 必算，保证回溯有路
        cols = set(range(max(0, i - band), min(m, i + band) + 1)) | {0, m}
        for j in sorted(cols):
            if i == 0 and j == 0:
                continue
            best, src = NEG, None
            if i > 0 and dp[i - 1][j] > NEG:
                v = dp[i - 1][j] + GAP_PEN
                if v > best:
                    best, src = v, "up"
            if j > 0 and dp[i][j - 1] > NEG:
                v = dp[i][j - 1] + GAP_PEN
                if v > best:
                    best, src = v, "left"
            if i > 0 and j > 0 and dp[i - 1][j - 1] > NEG:
                fa, fb = kept_a[i - 1][2], kept_b[j - 1][2]
                if verified(fa, fb):
                    s = sim(fa, fb)
                    v = dp[i - 1][j - 1] + s
                    if v > best:
                        best, src = v, "diag"
            dp[i][j] = best
            bt[i][j] = src
    # 回溯
    i, j = n, m
    pairs = []
    while (i > 0 or j > 0) and i >= 0 and j >= 0:
        src = bt[i][j]
        if src == "diag" and i > 0 and j > 0:
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif src == "up" and i > 0:
            pairs.append((i - 1, None))
            i -= 1
        elif j > 0:  # left 或 None 兜底
            pairs.append((None, j - 1))
            j -= 1
        else:  # i>0 且无路可走
            pairs.append((i - 1, None))
            i -= 1
    pairs.reverse()
    detail = []
    for ia, jb in pairs:
        if ia is not None and jb is not None:
            s = sim(kept_a[ia][2], kept_b[jb][2])
            detail.append((ia, jb, s))
        elif ia is not None:
            detail.append((ia, None, 0.0))
        else:
            detail.append((None, jb, 0.0))
    return detail


def pair_stats(detail, n_a, n_b):
    """只统计有效 diag 匹配（s>=MATCH_MIN），XP-only 不计入。"""
    good = [s for ia, jb, s in detail
            if ia is not None and jb is not None and s >= MATCH_MIN]
    cov_a = len(good) / n_a if n_a else 0.0
    avg = sum(good) / len(good) if good else 0.0
    xp_only = sum(1 for ia, _, _ in detail if ia is None)
    return avg, cov_a, xp_only


def pair_containers(dc_list, xp_files, topk=6, force_map=None):
    """每个容器取 top-k 候选做 DP 验证，然后全局一对一贪心分配。

    force_map: {container_idx: xp_file} 语义锚点（人工/关键词裁决），优先占位。
    """
    xp_bags = {name: bag(kept) for name, kept in xp_files.items()}
    cand_map = {}
    for c in dc_list:
        if c.get("raw") is None:
            cand_map[c["idx"]] = []
            continue
        forced = (force_map or {}).get(c["idx"])
        cb = bag(c["kept"])
        cands = []
        for name, kept in xp_files.items():
            if forced and name != forced:
                continue
            kc, kx = len(c["kept"]), len(kept)
            if kc == 0 or kx == 0:
                continue
            size_score = 1 - abs(kc - kx) / max(kc, kx)
            bs = bag_sim(cb, xp_bags[name])
            v = size_score * 0.5 + bs * 0.5
            if v < 0.3 and not forced:
                continue
            cands.append((v, name))
        cands.sort(reverse=True)
        scored = []
        for _, name in cands[:1 if forced else topk]:
            detail = align_dp(c["kept"], xp_files[name])
            avg, cov, _ = pair_stats(detail, len(c["kept"]), len(xp_files[name]))
            scored.append((avg * 0.6 + cov * 0.4, name, detail))
        scored.sort(key=lambda x: -x[0])
        cand_map[c["idx"]] = scored
    # 全局一对一贪心：锚点先占位，其余按分数降序
    used_c, used_f = set(), set()
    assign = {}
    for idx, name in (force_map or {}).items():
        if cand_map.get(idx):
            assign[idx] = cand_map[idx][0]
            used_c.add(idx)
            used_f.add(name)
    all_cands = []
    for idx, scored in cand_map.items():
        if idx in used_c:
            continue
        for sc, name, detail in scored:
            all_cands.append((sc, idx, name, detail))
    all_cands.sort(key=lambda x: -x[0])
    for sc, idx, name, detail in all_cands:
        if idx in used_c or name in used_f:
            continue
        assign[idx] = (sc, name, detail)
        used_c.add(idx)
        used_f.add(name)
    results = []
    for c in dc_list:
        sc, name, detail = assign.get(c["idx"], (0.0, None, None))
        method = ("anchor" if c["idx"] in (force_map or {}) and name
                  else ("dp" if name else "unmatched"))
        results.append((c, name, sc, detail, method))
    return results


# ---------- 主流程 ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--disc", default=str(ROOT / "out/pm3-hant-v1/Princess Maker Collection (Japan) (Track 5).bin"))
    ap.add_argument("--db", default=str(ROOT / "data/text/pm_text.sqlite3"))
    ap.add_argument("--alloc", default=str(ROOT / "data/text/slot_allocation.csv"))
    ap.add_argument("--out", default=str(ROOT / "work/hidden-align"))
    ap.add_argument("--threshold", type=float, default=0.55)
    ap.add_argument("--force-map", default=None,
                    help="语义锚点 JSON：{container_idx: xp_file}（见 data/text/hidden_force_map.json）")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    alloc = load_alloc(args.alloc)

    print("加载 DC 隐藏容器 ...")
    dc_list = load_dc_containers(args.disc, alloc)
    ok_dc = [c for c in dc_list if c.get("raw") is not None]
    zh_n = sum(1 for c in ok_dc if c["is_zh"])
    print(f"  {len(ok_dc)}/{len(dc_list)} 解压成功；借字中文容器 {zh_n} 个")

    print("加载 XP 繁中文件（DB pm3xp）...")
    xp_files = load_xp_files(args.db)
    print(f"  {len(xp_files)} 个文件")

    print("配对与 DP 对齐 ...")
    force_map = {}
    if args.force_map and Path(args.force_map).exists():
        force_map = {int(k): v for k, v in json.loads(Path(args.force_map).read_text()).items()}
        print(f"语义锚点 {len(force_map)} 个")
    results = pair_containers(dc_list, xp_files, force_map=force_map)

    matched_n = sum(1 for _, name, _, _, _ in results if name)
    print(f"\n配对成功: {matched_n} / {len(ok_dc)}")
    print(f"{'idx':>4} {'off':>9} {'lang':>5} {'keptDC':>6} {'XP文件':<15} {'keptXP':>6} {'匹配':>5} {'独DC':>5} {'独XP':>5} {'分':>5}")

    seg_rows, pair_rows = [], []
    for c, name, sc, detail, method in sorted(results, key=lambda x: x[0]["idx"]):
        if not name:
            pair_rows.append(dict(container_idx=c["idx"], off=hex(c["off"]),
                                  lang="zh" if c.get("is_zh") else "ja",
                                  kept_dc=len(c["kept"]), xp_file="", kept_xp=0,
                                  matched=0, dc_only=len(c["kept"]), xp_only=0,
                                  pair_score=0.0, method="unmatched"))
            for i, (_, seg, f) in enumerate(c["kept"]):
                seg_rows.append(dict(container_idx=c["idx"], kept_idx=i,
                                     raw_idx=c["kept"][i][0], ja=f["text"],
                                     xp_file="", xp_seq="", zh_hant="",
                                     score=0.0, status="dc-only"))
            continue
        kept_xp = xp_files[name]
        j2seq = {jj: kept_xp[jj][0] for jj in range(len(kept_xp))}
        # 仅统计通过阈值的匹配，低分配对两侧都算"独有"
        matched_j = {jb for _, jb, s in detail if jb is not None and s >= args.threshold}
        n_match = n_dc = n_xp = 0
        # DC 段
        dmap = {ia: (jb, s) for ia, jb, s in detail
                if ia is not None and jb is not None and s >= args.threshold}
        for i, (_, seg, f) in enumerate(c["kept"]):
            jb, s = dmap.get(i, (None, 0.0))
            if jb is not None and s >= args.threshold:
                seq = j2seq[jb]
                zh = kept_xp[jb][2]["text"]
                n_match += 1
                seg_rows.append(dict(container_idx=c["idx"], kept_idx=i,
                                     raw_idx=c["kept"][i][0], ja=f["text"],
                                     xp_file=name, xp_seq=seq, zh_hant=zh,
                                     score=round(s, 3),
                                     status="matched" if s >= 0.8 else "fuzzy"))
            else:
                n_dc += 1
                seg_rows.append(dict(container_idx=c["idx"], kept_idx=i,
                                     raw_idx=c["kept"][i][0], ja=f["text"],
                                     xp_file=name, xp_seq="", zh_hant="",
                                     score=round(s, 3), status="dc-only"))
        # XP 独有段
        for jj in range(len(kept_xp)):
            if jj not in matched_j:
                n_xp += 1
                seq, _, fx = kept_xp[jj]
                seg_rows.append(dict(container_idx=c["idx"], kept_idx="",
                                     raw_idx="", ja="", xp_file=name,
                                     xp_seq=seq, zh_hant=fx["text"],
                                     score=0.0, status="xp-only"))
        pair_rows.append(dict(container_idx=c["idx"], off=hex(c["off"]),
                              lang="zh" if c.get("is_zh") else "ja",
                              kept_dc=len(c["kept"]), xp_file=name,
                              kept_xp=len(kept_xp), matched=n_match,
                              dc_only=n_dc, xp_only=n_xp,
                              pair_score=round(sc, 3), method=method))
        print(f"{c['idx']:>4} {hex(c['off']):>9} {'zh' if c.get('is_zh') else 'ja':>5} "
              f"{len(c['kept']):>6} {name:<15} {len(kept_xp):>6} {n_match:>5} "
              f"{n_dc:>5} {n_xp:>5} {sc:>5.2f}")

    with (outdir / "pairs.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(pair_rows[0].keys()))
        w.writeheader()
        w.writerows(pair_rows)
    with (outdir / "segmap.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["container_idx", "kept_idx", "raw_idx",
                                          "ja", "xp_file", "xp_seq", "zh_hant",
                                          "score", "status"])
        w.writeheader()
        for r in seg_rows:
            w.writerow({k: r[k] for k in w.fieldnames})

    if args.apply:
        con = sqlite3.connect(args.db)
        con.execute("DROP TABLE IF EXISTS hidden_files")
        con.execute("DROP TABLE IF EXISTS hidden_seg_map")
        con.execute("""CREATE TABLE hidden_files (
            container_idx INTEGER PRIMARY KEY, container_off TEXT, lang TEXT,
            kept_dc INTEGER, xp_file TEXT, kept_xp INTEGER,
            matched INTEGER, dc_only INTEGER, xp_only INTEGER,
            pair_score REAL, method TEXT)""")
        con.execute("""CREATE TABLE hidden_seg_map (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            container_idx INTEGER, kept_idx INTEGER, raw_idx INTEGER,
            ja_text TEXT, xp_file TEXT, xp_seq INTEGER, zh_hant TEXT,
            score REAL, status TEXT)""")
        con.executemany("INSERT INTO hidden_files VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        [(r["container_idx"], r["off"], r["lang"], r["kept_dc"],
                          r["xp_file"], r["kept_xp"], r["matched"], r["dc_only"],
                          r["xp_only"], r["pair_score"], r["method"])
                         for r in pair_rows])
        con.executemany("INSERT INTO hidden_seg_map "
                        "(container_idx,kept_idx,raw_idx,ja_text,xp_file,xp_seq,"
                        "zh_hant,score,status) VALUES (?,?,?,?,?,?,?,?,?)",
                        [(r["container_idx"], r["kept_idx"], r["raw_idx"],
                          r["ja"], r["xp_file"], r["xp_seq"], r["zh_hant"],
                          r["score"], r["status"]) for r in seg_rows])
        con.commit()
        n1 = con.execute("SELECT COUNT(*) FROM hidden_seg_map WHERE status='matched'").fetchone()[0]
        n2 = con.execute("SELECT COUNT(*) FROM hidden_seg_map WHERE status='dc-only'").fetchone()[0]
        n3 = con.execute("SELECT COUNT(*) FROM hidden_seg_map WHERE status='xp-only'").fetchone()[0]
        print(f"\nDB 写入: matched={n1} dc-only={n2} xp-only={n3}")
        con.close()
    print(f"报告: {outdir}/pairs.csv, {outdir}/segmap.csv")


if __name__ == "__main__":
    main()
