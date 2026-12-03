#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隐藏容器 v2：内容感知配对 + 试点锚点回填准备。

与 v1 的区别：
  - 容器配对不看「状态面板/宏行」结构包，只对含 ≥2 汉字的对白做
    片段投票 + TF-IDF 袋余弦，候选进 DP 后用 IDF 覆盖率定序；
  - XP/DC 双侧都先剔除 EVX 头、MAPoff、open*/%宏/日数等公共行；
  - 默认只读；--apply-db 只按锚点表重切指定容器的非 applied 行，
    不自动写入其它对白（试点阶段先验证 1–2 句）。

用法::

  # 只读配对 + 段图
  python3 tools/realign_hidden_containers_v2.py --containers 67,84

  # 试点：重切 #67/#84 非 applied 行，写入锚点译文与 seg/ok
  python3 tools/realign_hidden_containers_v2.py --containers 67,84 \
      --anchors data/text/p1_pilot_anchors.json --apply-db
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import shutil
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from align_hidden_containers import (  # noqa: E402
    align_dp, load_alloc, load_dc_containers, load_xp_files, text_sim, _norm_jp,
)
from patch_evx_text import SjisEncoder  # noqa: E402
from patch_hidden_fill import CHAR_OVERRIDES, PUNCT, ctrl_sig  # noqa: E402

CJK = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
ESC = re.compile(r"\x1b(?:%[A-Za-z0-9_]+|#[0-9A-Fa-f]{2}|[^\x00]{1,3})")
META = re.compile(
    r"(EVX|MAPoff|SetLineError|open[A-Za-z]+|%[A-Za-z0-9_]{2,}|日数|日のうち)"
)

CONTENT_MIN = 2       # 参与配对的最少汉字种数
MARGIN = 1.30         # 第一/第二覆盖率最小倍数（011 §2.6）
COV_FLOOR = 0.03      # 低于此覆盖率视为无文本信号
BAND = 12
VOTE_TOPK = 4
BAG_TOPK = 4
RARE_DF_MAX = 30

DEFAULT_DB = ROOT / "data/text/pm_text.sqlite3"
DEFAULT_DISC = ROOT / "out/pm3-zht/Princess Maker Collection (Japan) (Track 5).bin"
DEFAULT_ALLOC = ROOT / "data/text/alloc_zht.csv"
DEFAULT_FONT = ROOT / "reference/dc-game-extracted/FONT"
DEFAULT_ANCHORS = ROOT / "data/text/p1_pilot_anchors.json"
DEFAULT_OUT = ROOT / "work/hidden-align"


def clean_text(t: str) -> str:
    return ESC.sub("", t)


def content_chars(text: str, jp: bool, minn: int = CONTENT_MIN):
    t = clean_text(text)
    if META.search(t):
        return None
    if jp:
        t = _norm_jp(t)
    cs = set(CJK.findall(t))
    return cs if len(cs) >= minn else None


class Index:
    def __init__(self, xps: dict, band: int = BAND):
        self.xps = xps
        self.band = band
        self.cs = {}
        self.bag = {}
        df = Counter()
        df_files = Counter()
        for name, kept in xps.items():
            arr = []
            seen = set()
            cb = Counter()
            for _seq, _seg, f in kept:
                cs = content_chars(f["text"], jp=False)
                arr.append(cs)
                if cs:
                    cb.update(cs)
                    seen.update(cs)
            self.cs[name] = arr
            self.bag[name] = cb
            df.update(cb)
            df_files.update(seen)
        n = len(xps)
        self.idf = {ch: math.log((n + 1) / (1 + df_files[ch])) for ch in df_files}
        self.rare = {ch for ch, k in df.items() if k <= RARE_DF_MAX}
        self.inv = defaultdict(list)
        for name, arr in self.cs.items():
            for j, cs in enumerate(arr):
                if cs:
                    for ch in cs:
                        self.inv[ch].append((name, j))

    def dc_content(self, c):
        return [(i, cs) for i, (_ri, _seg, f) in enumerate(c["kept"])
                if (cs := content_chars(f["text"], jp=True))]

    def votes(self, c):
        v, strength = Counter(), Counter()
        for _i, cs in self.dc_content(c):
            rare = [ch for ch in cs if ch in self.rare]
            if not rare:
                continue
            cand = set()
            for ch in rare:
                cand.update(self.inv[ch])
            per = defaultdict(float)
            for name, j in cand:
                s = text_sim(c["kept"][_i][2]["text"], self.xps[name][j][2]["text"]) or 0.0
                if s > per[name]:
                    per[name] = s
            if not per:
                continue
            ranked = sorted(per.items(), key=lambda kv: -kv[1])
            (bn, bs), *rest = ranked
            if bs >= 0.45 and (not rest or bs - rest[0][1] >= 0.10):
                v[bn] += 1
                strength[bn] += bs
        return v, strength

    def bag_cos(self, c):
        cb = Counter()
        for _i, cs in self.dc_content(c):
            cb.update(cs)
        n1 = math.sqrt(sum((x * self.idf.get(ch, 0)) ** 2 for ch, x in cb.items()))
        out = {}
        for name, xb in self.bag.items():
            if not n1 or not xb:
                out[name] = 0.0
                continue
            inter = sum(min(x, xb.get(ch, 0)) * self.idf.get(ch, 0) ** 2
                        for ch, x in cb.items())
            n2 = math.sqrt(sum((x * self.idf.get(ch, 0)) ** 2 for ch, x in xb.items()))
            out[name] = inter / (n1 * n2) if n2 else 0.0
        return out

    def score(self, c, name):
        a_idx = self.dc_content(c)
        b_idx = [(j, cs) for j, cs in enumerate(self.cs[name]) if cs]
        if len(a_idx) < 2 or len(b_idx) < 2:
            return 0.0, 0, []
        ka = [c["kept"][i] for i, _ in a_idx]
        kb = [self.xps[name][j] for j, _ in b_idx]
        detail = align_dp(ka, kb, band=self.band)
        den = sum(sum(self.idf.get(ch, 0) for ch in cs) for _, cs in a_idx)
        num, hits = 0.0, 0
        pairs = []
        for ia, jb, s in detail:
            if ia is None or jb is None or s < 0.30:
                continue
            i, j = a_idx[ia][0], b_idx[jb][0]
            if not self.cs[name][j]:
                continue
            w = sum(self.idf.get(ch, 0) for ch in a_idx[ia][1])
            num += w * s
            hits += 1
            pairs.append((i, j, s))
        return (num / den if den else 0.0), hits, pairs


def analyze(c, index: Index, current: str):
    v, _ = index.votes(c)
    bg = index.bag_cos(c)
    short = {n for n, _ in v.most_common(VOTE_TOPK)}
    short |= set(sorted(bg, key=lambda n: -bg[n])[:BAG_TOPK])
    if current in index.xps:
        short.add(current)
    scored = []
    for name in short:
        cov, hits, pairs = index.score(c, name)
        scored.append((cov, hits, name, pairs))
    scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
    if not scored:
        return dict(action="keep", reason="no-candidate", best=None, res=[], short=short)
    best = scored[0]
    second = scored[1][0] if len(scored) > 1 else 0.0
    margin = best[0] / second if second > 0 else 99.0
    if len(index.dc_content(c)) < 2:
        action, reason = "keep", "no-content"
    elif best[0] < COV_FLOOR:
        action, reason = "keep", "no-signal"
    elif best[2].upper() == current.upper():
        action, reason = "keep", "current-best"
    elif margin < MARGIN:
        action, reason = "suspect", f"margin {margin:.2f}"
    else:
        action, reason = "reassign", "ok"
    return dict(action=action, reason=reason, best=best, res=scored,
                short=short, margin=margin)


def norm_zh(zh: str) -> str:
    for a, b in PUNCT.items():
        zh = zh.replace(a, b)
    for a, b in CHAR_OVERRIDES.items():
        zh = zh.replace(a, b)
    return zh


def norm_flat(t: str) -> str:
    return re.sub(r"[\s\u3000]+", "", t or "")


def strong_evidence(ja: str, zh: str, min_sim: float):
    """批量自动配对的最小文本证据：至少 2 个共同汉字，或单字但相似度 ≥0.60。"""
    if norm_flat(ja) == norm_flat(zh):
        return 1.0
    a = set(CJK.findall(_norm_jp(ja)))
    b = set(CJK.findall(zh))
    inter = a & b
    sim = text_sim(ja, zh) or 0.0
    if len(inter) >= 2 and sim >= min_sim:
        return sim
    if len(inter) >= 1 and sim >= 0.60:
        return sim
    return None


# ---------- v3 逐句全库检索 + 同序块填充 ----------
# 容器名与场景内容常不一致（#51→HOSTESS、#73→SAKABA…），单文件配对会漏掉
# 散落在多份 EVX 的同一场景台词。v3 对每条未翻译对白在全部 143 份 XP 文件
# 里检索，再按「已验证锚点之间的等量块」补位。

KANA = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")


def build_unit_index(xps):
    units = []          # (file, seq, text, frozenset(kanji))
    inv = defaultdict(list)
    seqpos = {}         # file -> {seq: j}
    for name, kept in xps.items():
        seqpos[name] = {seq: j for j, (seq, _s, _f) in enumerate(kept)}
        for seq, _s, f in kept:
            cs = content_chars(f["text"], jp=False)
            if not cs:
                continue
            uid = len(units)
            units.append((name, seq, f["text"], frozenset(cs)))
            for ch in cs:
                inv[ch].append(uid)
    return units, inv, seqpos


def retrieve_line(ja, units, inv, topk=120):
    ks = set(CJK.findall(_norm_jp(clean_text(ja))))
    if not ks:
        return []
    cand = Counter()
    for ch in ks:
        for uid in inv.get(ch, ())[:800]:
            cand[uid] += 1
    out = []
    for uid, _c in cand.most_common(topk):
        name, seq, zh, uks = units[uid]
        cov = len(ks & uks) / len(ks)
        s = text_sim(ja, zh) or 0.0
        out.append((s, cov, uid))
    out.sort(key=lambda x: (-x[0], -x[1]))
    return out


def pick_candidate(ja, cands, units):
    """返回 (uid, sim, cov) 或 None。

    证据门：完全相同 / text_sim>=0.50 / 汉字覆盖率>=0.67 且 sim>=0.30（>=3 字）。
    同分候选（不同中文文本）差距 <0.05 视为歧义，弃用。
    """
    ks = set(CJK.findall(_norm_jp(clean_text(ja))))
    for s, _cov, uid in cands:
        if norm_flat(ja) == norm_flat(units[uid][2]):
            return uid, 1.0, 1.0
    best = None
    for s, cov, uid in cands:
        ok = s >= 0.55 or (cov == 1.0 and s >= 0.45 and len(ks) >= 4)
        if not ok:
            continue
        if best is None or (s, cov) > (best[1], best[2]):
            best = (uid, s, cov)
    if best is None:
        return None
    zh0 = norm_flat(units[best[0]][2])
    for s, cov, uid in cands:
        if uid == best[0]:
            continue
        ok = s >= 0.55 or (cov == 1.0 and s >= 0.45 and len(ks) >= 4)
        if ok and norm_flat(units[uid][2]) != zh0 and best[1] - s < 0.05:
            return None
    return best


def preflight_target(c, i, seg, zh, enc):
    z = norm_zh(zh)
    enc.unk.clear()
    try:
        zb = enc.encode(z)
    except ValueError as exc:
        return None, f"encode-fail({exc})"
    if enc.unk:
        return None, "encode 缺字"
    if len(zb) > len(seg):
        return None, f"overlong {len(zb)}>{len(seg)}"
    if ctrl_sig(zb) != ctrl_sig(seg):
        return None, "ctrl"
    if zb.count(b"\x0a") != seg.count(b"\x0a"):
        return None, "0x0A 不一致"
    if zb == seg:
        return None, "identical"
    return dict(zb_len=len(zb)), None


def run_per_line(args, dc, xps, ids, out_dir, excludes):
    con = sqlite3.connect(args.db)
    cur_xp = {r[0]: r[1] for r in con.execute(
        "SELECT container_idx, xp_file FROM hidden_files")}
    applied = defaultdict(set)
    for ci, ki in con.execute(
            "SELECT container_idx, kept_idx FROM hidden_seg_map "
            "WHERE COALESCE(applied,0)=1"):
        applied[ci].add(ki)
    con.close()

    units, inv, seqpos = build_unit_index(xps)
    uid_of = {(u[0], u[1]): k for k, u in enumerate(units)}
    xp_content = defaultdict(list)
    for k, u in enumerate(units):
        xp_content[u[0]].append((u[1], k))
    for v in xp_content.values():
        v.sort()
    index = Index(xps, args.band)
    enc = SjisEncoder(Path(args.alloc), Path(args.font_dir))

    def len_ok(ja: str, zh: str, lo: float, hi: float) -> bool:
        a = len(norm_flat(clean_text(ja)))
        b = len(norm_flat(clean_text(zh)))
        return bool(a and b) and lo <= b / a <= hi

    stats = Counter()
    plan_by_idx = {}
    fill_by_idx = {}
    claim_by_idx = defaultdict(dict)   # idx -> i -> (s, name, seq)
    for idx in ids:
        c = dc[idx]
        if c.get("raw") is None:
            stats["container-unreadable"] += 1
            continue
        fill = [i for i, (_ri, _seg, f) in enumerate(c["kept"])
                if i not in applied[idx] and (idx, i) not in excludes
                and content_chars(f["text"], jp=True)
                and KANA.search(clean_text(f["text"]))]
        fill_by_idx[idx] = fill
        fset = set(fill)
        res = analyze(c, index, cur_xp.get(idx, ""))
        names = [x[2] for x in res.get("res", [])][:6]
        for name in names:
            _cov, _hits, pairs = index.score(c, name)
            for i, j, s in pairs:
                if i not in fset:
                    continue
                ja = c["kept"][i][2]["text"]
                seq, _xs, xf = xps[name][j]
                zh = xf["text"]
                if not len_ok(ja, zh, 0.45, 2.2):
                    continue
                if s >= 0.55 or (s >= 0.45 and len(set(CJK.findall(_norm_jp(ja)))) >= 4
                                 and len_ok(ja, zh, 0.8, 1.3)):
                    cur = claim_by_idx[idx].get(i)
                    if cur is None or s > cur[0]:
                        claim_by_idx[idx][i] = (s, name, seq)

    assign = defaultdict(dict)   # idx -> i -> (uid, how, sim, cov)
    for idx, claims in claim_by_idx.items():
        # 同容器内某文件只有 1–2 条孤立命中时，多为跨场景同词误配；除非近精确
        sup = Counter(name for _s, name, _seq in claims.values())
        for i, (s, name, seq) in claims.items():
            if sup[name] < 3 and s < 0.85:
                continue
            uid = uid_of.get((name, seq))
            if uid is not None:
                assign[idx][i] = (uid, "direct", s, s)

    for idx in ids:
        c = dc[idx]
        if idx not in fill_by_idx:
            continue
        fill = fill_by_idx[idx]
        # 同序块填充：已验证锚点之间，两侧可填行数相等则逐位配对
        by_file = defaultdict(list)
        for i, (uid, how, s, cov) in assign[idx].items():
            by_file[units[uid][0]].append((i, units[uid][1]))
        added = 0
        for name, anc in by_file.items():
            anc.sort()
            xseqs = [seq for seq, _k in xp_content.get(name, [])]
            bounds = [(-1, -1)] + anc + [(10 ** 9, 10 ** 9)]
            for (ka, sa), (kb, sb) in zip(bounds, bounds[1:]):
                dcgap = [k for k in fill if ka < k < kb and k not in assign[idx]]
                xgap = [s for s in xseqs if sa < s < sb]
                if not dcgap or len(dcgap) != len(xgap) or len(dcgap) > args.gap_max:
                    continue
                for k, seq in zip(dcgap, xgap):
                    uid = uid_of.get((name, seq))
                    if uid is None:
                        continue
                    ja, seg = c["kept"][k][2]["text"], c["kept"][k][1]
                    zh = units[uid][2]
                    sim = text_sim(ja, zh) or 0.0
                    if sim < 0.30 or not len_ok(ja, zh, 0.45, 2.2):
                        continue
                    if preflight_target(c, k, seg, zh, enc)[0] is None:
                        continue
                    assign[idx][k] = (uid, "ordered", sim, sim)
                    added += 1
        stats["ordered"] += added

        plan, rejected = {}, Counter()
        for k in sorted(assign[idx]):
            uid, how, s, cov = assign[idx][k]
            name, seq, zh, _uks = units[uid]
            raw_idx, seg, feat = c["kept"][k]
            ok, err = preflight_target(c, k, seg, zh, enc)
            if err:
                rejected[err.split("(")[0].split(" ")[0]] += 1
                continue
            score = s if s > 0 else cov
            plan[k] = dict(kept_idx=k, raw_idx=raw_idx, xp_file=name, xp_seq=seq,
                           ja=feat["text"], zh=zh, score=score,
                           status=("matched" if score >= 0.8 else "fuzzy"),
                           zb_len=ok["zb_len"], seg_len=len(seg), evidence=f"v3-{how}")
        # 同容器内重复译文：保留分数高者
        groups = defaultdict(list)
        for p in plan.values():
            groups[norm_flat(p["zh"])].append(p)
        for g in groups.values():
            if len(g) > 1 and len({norm_flat(p["ja"]) for p in g}) > 1:
                g.sort(key=lambda p: -p["score"])
                for p in g[1:]:
                    plan.pop(p["kept_idx"], None)
                    rejected["dup-target"] += 1
        plan_by_idx[idx] = [plan[k] for k in sorted(plan)]
        stats["fillable"] += len(fill)
        stats["plan"] += len(plan)
        stats["direct"] += sum(1 for p in plan.values() if p["evidence"] == "v3-direct")
        stats["containers"] += 1
        print(f"#{idx:3d} 可填 {len(fill):3d} 计划 {len(plan):3d} "
              f"(direct {sum(1 for p in plan.values() if p['evidence']=='v3-direct'):3d}"
              f" ordered {sum(1 for p in plan.values() if p['evidence']=='v3-ordered'):3d})"
              f" 跳过 {dict(rejected)}")
        for p in plan.values():
            pass

    # 输出明细
    rows = []
    for idx in sorted(plan_by_idx):
        for p in plan_by_idx[idx]:
            rows.append({"container": idx, **{k: p[k] for k in (
                "kept_idx", "raw_idx", "ja", "zh", "xp_file", "xp_seq", "score",
                "status", "evidence")}})
    with (out_dir / "v3-per-line.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["container"])
        w.writeheader()
        w.writerows(rows)

    print(f"\n合计：容器 {stats['containers']} 可填 {stats['fillable']} "
          f"计划 {stats['plan']}（direct {stats['direct']} ordered {stats['ordered']}）")

    if not args.apply_db:
        print(f"只读：明细 -> {out_dir/'v3-per-line.csv'}")
        return 0

    containers = {}
    for idx, plan in plan_by_idx.items():
        if not plan:
            continue
        prim = Counter(p["xp_file"] for p in plan).most_common(1)[0][0]
        containers[idx] = dict(dc=dc[idx], xp_file=prim, cov=len(plan) / max(1, len(fill_by_idx[idx])),
                               hits=len(plan), pairs=[], plan=plan, method="v3-per-line")
    if not containers:
        print("无可写容器")
        return 0
    bak = apply_db(args, containers, xps, {i: {} for i in containers})
    con = sqlite3.connect(args.db)
    print(f"\nDB 已更新（备份 {bak}）")
    for idx in sorted(containers):
        st = con.execute(
            "SELECT status,COUNT(*) FROM hidden_seg_map WHERE container_idx=? "
            "GROUP BY status", (idx,)).fetchall()
        print(f"  #{idx} rows {st} plan={len(containers[idx]['plan'])}")
    con.close()
    return 0


def preflight_pair(c, i, xp_units, j, enc):
    raw_idx, seg, feat = c["kept"][i]
    if not re.search(r"[\u3040-\u30ff]", feat["text"]) and CJK.search(feat["text"]):
        return None, "already-zh"
    seq, _xseg, xf = xp_units[j]
    zh = xf["text"]
    z = norm_zh(zh)
    enc.unk.clear()
    try:
        zb = enc.encode(z)
    except ValueError as exc:
        return None, f"encode-fail({exc})"
    if enc.unk:
        return None, "encode 缺字"
    if len(zb) > len(seg):
        return None, f"overlong {len(zb)}>{len(seg)}"
    if ctrl_sig(zb) != ctrl_sig(seg):
        return None, f"ctrl {ctrl_sig(seg)}->{ctrl_sig(zb)}"
    if zb.count(b"\x0a") != seg.count(b"\x0a"):
        return None, "0x0A 不一致"
    if zb == seg:
        return None, "identical"
    return dict(
        kept_idx=i, raw_idx=raw_idx, xp_seq=seq, ja=feat["text"], zh=zh,
        zb_len=len(zb), seg_len=len(seg),
    ), None



def validate_anchor(c, entry, xp_units, enc):
    k = entry["kept_idx"]
    if not (0 <= k < len(c["kept"])):
        return None, f"kept_idx {k} 越界"
    raw_idx, seg, feat = c["kept"][k]
    units = {seq: (seg, f) for seq, seg, f in xp_units}
    seq = entry["xp_seq"]
    if seq not in units:
        return None, f"XP seq {seq} 不存在"
    xseg, xf = units[seq]
    zh = norm_zh(xf["text"])
    enc.unk.clear()
    try:
        zb = enc.encode(zh)
    except ValueError as exc:
        return None, f"encode-fail: {exc}"
    if enc.unk:
        return None, "encode 缺字: " + " ".join(
            f"{ch}(U+{ord(ch):04X})" for ch in enc.unk)
    if len(zb) > len(seg):
        return None, f"overlong {len(zb)}B > {len(seg)}B"
    if ctrl_sig(zb) != ctrl_sig(seg):
        return None, f"ctrl {ctrl_sig(seg)} -> {ctrl_sig(zb)}"
    if zb.count(b"\x0a") != seg.count(b"\x0a"):
        return None, "0x0A 数不一致"
    if zb == seg:
        return None, "编码结果与原文相同"
    score = text_sim(feat["text"], xf["text"]) or 0.0
    return dict(
        kept_idx=k, raw_idx=raw_idx, xp_file=entry["xp_file"], xp_seq=seq,
        ja=feat["text"], zh=xf["text"], zh_norm=zh, zb_len=len(zb),
        seg_len=len(seg), score=score,
        status="matched" if score >= 0.8 else "fuzzy",
        evidence=entry.get("evidence", ""),
    ), None


def load_anchors(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    return {int(k): v for k, v in data.items() if not k.startswith("_")}


def apply_db(args, containers, xps, rows_info):
    db = Path(args.db)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tag = "batch" if args.full else "pilot"
    bak = ROOT / "work/dbg" / f"pm_text-before-p1-{tag}-{stamp}.sqlite3"
    bak.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(db, bak)

    con = sqlite3.connect(db)
    try:
        with con:
            for idx in containers:
                c = containers[idx]["dc"]
                plan = containers[idx]["plan"]
                old = con.execute(
                    "SELECT xp_file, matched, dc_only, pair_score, method "
                    "FROM hidden_files WHERE container_idx=?", (idx,)).fetchone()
                if old is None:
                    raise RuntimeError(f"#{idx} hidden_files 缺行")
                applied = con.execute(
                    "SELECT kept_idx FROM hidden_seg_map "
                    "WHERE container_idx=? AND COALESCE(applied,0)=1", (idx,)).fetchall()
                keep = {r[0] for r in applied}
                clash = keep & {p["kept_idx"] for p in plan}
                if clash:
                    raise RuntimeError(f"#{idx} 计划覆盖已 applied 段 {sorted(clash)}")
                con.execute(
                    "DELETE FROM hidden_seg_map WHERE container_idx=? AND COALESCE(applied,0)=0",
                    (idx,))
                for k, (raw_idx, _seg, feat) in enumerate(c["kept"]):
                    if k in keep:
                        continue
                    con.execute(
                        "INSERT INTO hidden_seg_map(container_idx,kept_idx,raw_idx,ja_text,"
                        "xp_file,xp_seq,zh_hant,score,status,applied,skip_reason) "
                        "VALUES(?,?,?,?,?,?,?,?,?,0,NULL)",
                        (idx, k, raw_idx, feat["text"], "", None, "", 0.0, "dc-only"))
                for p in plan:
                    con.execute(
                        "UPDATE hidden_seg_map SET xp_file=?, xp_seq=?, zh_hant=?, "
                        "score=?, status=? WHERE container_idx=? AND kept_idx=?",
                        (p["xp_file"], p["xp_seq"], p["zh"], p["score"], p["status"],
                         idx, p["kept_idx"]))
                    if p.get("verdict_ok"):
                        con.execute(
                            "INSERT INTO review_verdicts(kind,container_idx,kept_idx,verdict,"
                            "ja_text,zh_hant,judged_at) VALUES('seg',?,?,?,?,?,"
                            "datetime('now','localtime')) "
                            "ON CONFLICT(kind,container_idx,kept_idx) DO UPDATE SET "
                            "verdict=excluded.verdict,ja_text=excluded.ja_text,"
                            "zh_hant=excluded.zh_hant,judged_at=excluded.judged_at",
                            (idx, p["kept_idx"], "ok", p["ja"], p["zh"]))
                info = containers[idx]
                matched = len(plan)
                kept_xp = len(xps[info["xp_file"]])
                con.execute(
                    "UPDATE hidden_files SET xp_file=?, kept_dc=?, kept_xp=?, matched=?, "
                    "dc_only=?, xp_only=?, pair_score=?, method=? "
                    "WHERE container_idx=?",
                    (info["xp_file"], len(c["kept"]), kept_xp, matched,
                     len(c["kept"]) - matched,
                     max(0, kept_xp - matched), info["cov"],
                     info.get("method", "v2-dp-full"), idx))
                rows_info[idx]["db"] = dict(
                    old=old, preserved_applied=len(keep),
                    fresh_rows=len(c["kept"]) - len(keep),
                    plan=len(plan))
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return bak


def main() -> int:
    ap = argparse.ArgumentParser(description="隐藏容器 v2 内容感知配对 + 回填准备")
    ap.add_argument("--containers", default="",
                    help="逗号分隔容器号，如 67,84；/--per-line/ 为空时=全部")
    ap.add_argument("--per-line", action="store_true",
                    help="v3：逐句全库检索 + 同序块填充（多文件合并）")
    ap.add_argument("--topk", type=int, default=120, help="逐句检索候选数")
    ap.add_argument("--gap-max", type=int, default=40, help="同序块填充最大块长")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--disc", default=str(DEFAULT_DISC))
    ap.add_argument("--alloc", default=str(DEFAULT_ALLOC))
    ap.add_argument("--font-dir", default=str(DEFAULT_FONT))
    ap.add_argument("--anchors", default=str(DEFAULT_ANCHORS))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--full", action="store_true",
                    help="批量模式：写入全部强文本证据的 DP 配对（非仅锚点）")
    ap.add_argument("--min-sim", type=float, default=0.30,
                    help="批量模式共同汉字 ≥2 时的最低 text_sim")
    ap.add_argument("--band", type=int, default=BAND,
                    help=f"内容段 DP 带宽（默认 {BAND}；批量建议 24）")
    ap.add_argument("--exclude", default="", help="人工排除 container:kept，逗号分隔")
    ap.add_argument("--apply-db", action="store_true")
    args = ap.parse_args()

    ids = [int(x) for x in args.containers.split(",") if x.strip()]
    excludes = set()
    for kv in filter(None, (s.strip() for s in args.exclude.split(","))):
        a, b = kv.split(":")
        excludes.add((int(a), int(b)))
    if args.full and args.apply_db and not ids:
        raise SystemExit("--full 需要非空 --containers")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    alloc = load_alloc(Path(args.alloc))
    dc = load_dc_containers(Path(args.disc), alloc)
    if args.per_line:
        if not ids:
            ids = [c["idx"] for c in dc if c.get("raw") is not None]
        xps = load_xp_files(Path(args.db))
        return run_per_line(args, dc, xps, ids, out_dir, excludes)
    xps = load_xp_files(Path(args.db))
    index = Index(xps, args.band)
    con = sqlite3.connect(args.db)
    current = {r[0]: r[1] for r in con.execute(
        "SELECT container_idx, xp_file FROM hidden_files")}
    con.close()

    anchors = load_anchors(Path(args.anchors)) if (args.apply_db and not args.full) else {}
    enc = SjisEncoder(Path(args.alloc), Path(args.font_dir)) if (args.apply_db or args.full) else None

    containers, info_by_idx, fails = {}, {}, []
    pair_rows, seg_rows = [], []
    for idx in ids:
        if idx >= len(dc) or dc[idx].get("raw") is None:
            fails.append(f"#{idx} 容器不可读")
            continue
        c = dc[idx]
        cur = current.get(idx, "")
        res = analyze(c, index, cur)
        best = res["best"]
        name = best[2] if best else cur
        containers[idx] = dict(dc=c, xp_file=name,
                               cov=(best[0] if best else 0.0),
                               hits=(best[1] if best else 0),
                               pairs=(best[3] if best else []),
                               plan=[], method=("v2-dp-full" if args.full else "v2-dp-pilot"))
        info_by_idx[idx] = res
        pair_rows.append({
            "container": idx, "old": cur, "best": best[2] if best else "",
            "cov": f"{best[0]:.4f}" if best else "0",
            "second": (f"{res['res'][1][0]:.4f}" if len(res["res"]) > 1 else "0"),
            "margin": (f"{res['margin']:.2f}" if "margin" in res else ""),
            "hits": best[1] if best else 0, "action": res["action"],
            "reason": res["reason"],
        })
        print(f"#{idx:3d} old={cur:14s} best={(best[2] if best else '-'):14s} "
              f"cov={best[0] if best else 0:.3f} hits={best[1] if best else 0:2d} "
              f"m={res.get('margin', 0):4.1f} -> {res['action']} ({res['reason']})")

        if args.full:
            if res["action"] not in ("reassign", "keep") or best is None:
                fails.append(f"#{idx} 配对未达自动采纳（{res['action']}），拒绝批量")
                continue
            plan, rejected = {}, Counter()
            for i, j, _s in best[3]:
                p, err = preflight_pair(c, i, xps[name], j, enc)
                if err:
                    rejected[err] += 1
                    continue
                ev = strong_evidence(p["ja"], p["zh"], args.min_sim)
                if ev is None:
                    rejected["weak-text"] += 1
                    continue
                p.update(xp_file=name, score=ev,
                         status=("matched" if ev >= 0.8 else "fuzzy"),
                         evidence="v2-dp")
                plan[i] = p
            groups = defaultdict(list)
            for p in plan.values():
                groups[norm_flat(p["zh"])].append(p)
            for g in groups.values():
                if len(g) > 1 and len({norm_flat(p["ja"]) for p in g}) > 1:
                    g.sort(key=lambda p: -p["score"])
                    for p in g[1:]:
                        plan.pop(p["kept_idx"], None)
                        rejected["dup-target"] += 1
            for k in [k for k in plan if (idx, k) in excludes]:
                plan.pop(k)
                rejected["excluded"] += 1
            containers[idx]["plan"] = [plan[k] for k in sorted(plan)]
            print(f"  full plan {len(plan)} 段；跳过 {dict(rejected)}")
            for p in containers[idx]["plan"]:
                seg_rows.append({
                    "container": idx, "kept_idx": p["kept_idx"],
                    "raw_idx": p["raw_idx"], "ja": p["ja"],
                    "xp_file": p["xp_file"], "xp_seq": p["xp_seq"],
                    "score": f"{p['score']:.3f}", "status": "full-dp",
                    "evidence": p["evidence"],
                })
            if not plan:
                fails.append(f"#{idx} 批量计划为空")
            continue

        if args.apply_db:
            if idx not in anchors:
                fails.append(f"#{idx} 无锚点，试点模式拒绝写库")
                continue
            if res["action"] not in ("reassign", "keep"):
                fails.append(f"#{idx} v2 配对未达自动采纳（{res['action']}），拒绝试点写库")
                continue
            if best is None or best[2].upper() != anchors[idx][0]["xp_file"].upper():
                fails.append(f"#{idx} 锚点文件 {anchors[idx][0]['xp_file']} "
                             f"与 v2 最佳 {best[2] if best else '-'} 不一致")
                continue

        # 段图：仅内容 DP + 锚点，供人工审阅
        for i, j, s in containers[idx]["pairs"]:
            seg_rows.append({
                "container": idx, "kept_idx": i,
                "raw_idx": c["kept"][i][0], "ja": c["kept"][i][2]["text"],
                "xp_file": containers[idx]["xp_file"],
                "xp_seq": xps[containers[idx]["xp_file"]][j][0],
                "score": f"{s:.3f}", "status": "dp", "evidence": "",
            })

    if not args.full:
        for idx in sorted(anchors):
            if idx not in containers:
                fails.append(f"锚点容器 #{idx} 不在 --containers 中")
                continue
            c = containers[idx]["dc"]
            plan = {}
            for entry in anchors[idx]:
                a, err = validate_anchor(c, entry, xps[entry["xp_file"]], enc)
                if err:
                    fails.append(f"#{idx} k{entry['kept_idx']}: {err}")
                    continue
                a["xp_file"] = entry["xp_file"]
                a["verdict_ok"] = True
                plan[a["kept_idx"]] = a
                seg_rows.append({
                    "container": idx, "kept_idx": a["kept_idx"],
                    "raw_idx": a["raw_idx"], "ja": a["ja"],
                    "xp_file": a["xp_file"], "xp_seq": a["xp_seq"],
                    "score": f"{a['score']:.3f}", "status": "pilot-manual",
                    "evidence": a["evidence"],
                })
                print(f"  anchor #{idx} k{a['kept_idx']} {a['seg_len']}B "
                      f"<- {a['xp_file']}:{a['xp_seq']} ({len(a['zh'].encode('utf-8'))}B "
                      f"zh, score {a['score']:.2f})")
            containers[idx]["plan"] = [plan[k] for k in sorted(plan)]

    with (out_dir / "v2-pairs.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(pair_rows[0].keys()) if pair_rows else ["container"])
        w.writeheader()
        w.writerows(pair_rows)
    with (out_dir / "v2-segmap.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(seg_rows[0].keys()) if seg_rows else ["container"])
        w.writeheader()
        w.writerows(seg_rows)

    if fails:
        print("\n[FAIL]")
        for x in fails:
            print(" -", x)
        return 1
    if not args.apply_db:
        print(f"\n只读：pairs {len(pair_rows)} 行，segmap {len(seg_rows)} 行 -> {out_dir}")
        return 0

    bak = apply_db(args, containers, xps, info_by_idx)
    con = sqlite3.connect(args.db)
    print(f"\nDB 已更新（备份 {bak}）")
    for idx in ids:
        if idx not in containers:
            continue
        st = con.execute(
            "SELECT status,COUNT(*) FROM hidden_seg_map WHERE container_idx=? "
            "GROUP BY status", (idx,)).fetchall()
        print(f"  #{idx} rows {st} plan={len(containers[idx]['plan'])}")
    con.close()
    report = {
        "db": str(args.db), "backup": str(bak), "mode": "full" if args.full else "pilot",
        "containers": {str(i): {
            "old": current.get(i, ""),
            "pair": containers[i]["xp_file"], "cov": containers[i]["cov"],
            "hits": containers[i]["hits"], "action": info_by_idx[i]["action"],
            "plan": len(containers[i]["plan"]),
            **info_by_idx[i].get("db", {}),
        } for i in ids if i in containers},
        "anchors": {str(i): v for i, v in anchors.items()},
    }
    (out_dir / "v2-pilot-db.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告 {out_dir/'v2-pilot-db.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
