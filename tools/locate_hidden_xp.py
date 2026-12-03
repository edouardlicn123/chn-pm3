#!/usr/bin/env python3
"""锚点约束的 XP 顺序定位（只读）。

对 Track5 隐藏区尚未写盘（applied=0）的行，用 DB 里已写盘行作为固定锚点，
在锚点所属 XP 文件的对应区段内做顺序 DP；锚点覆盖不到的部分，再用逐句
检索的候选文件窗口做 DP。

产物：
  work/hidden-align/locate-v4.csv          逐行映射（container, kept, ja→XP file/seq/zh, sim, method）
  work/hidden-align/locate-v4-summary.csv  按容器统计

只读，不修改 DB / 镜像。
"""
import argparse
import csv
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import align_hidden_containers as A
import realign_hidden_containers_v2 as V

KANA = V.KANA
CJK = V.CJK

DEFAULT_EXCLUDES = ("49:74,49:96,57:78,60:65,60:75,60:145,60:148,60:152,"
                    "63:55,72:63,67:84,67:86,88:37,25:83")

DIAG_MIN = 0.15        # DP 内允许配对的最低相似度
OK_SIM = 0.30          # 视为"已定位"的证据线
STRONG_SIM = 0.55
GAP_JA = -0.10
GAP_ZH = -0.025


def parse_excludes(s):
    out = set()
    for kv in filter(None, (x.strip() for x in s.split(","))):
        a, b = kv.split(":")
        out.add((int(a), int(b)))
    return out


def load_applied(db):
    con = sqlite3.connect(db)
    rows = {}
    for ci, ki, f, seq, zh, ja in con.execute(
            "SELECT container_idx, kept_idx, xp_file, xp_seq, zh_hant, ja_text "
            "FROM hidden_seg_map WHERE coalesce(applied,0)=1"):
        rows[(ci, ki)] = (f, seq, zh, ja)
    con.close()
    return rows


def dp_align(ja_rows, zh_rows, soft=False):
    """全局顺序 DP，允许双向 gap。返回 [(i, j, t)] 对角配对。

    soft=True 时用于硬锚点之间的等量块：即使无文本证据也允许 1:1 落位，
    只把明显有证据的错位点留给 gap。
    """
    n, m = len(ja_rows), len(zh_rows)
    if not n or not m:
        return []
    NEG = -1e9
    S = [[0.0] * (m + 1) for _ in range(n + 1)]
    T = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        S[i][0] = S[i - 1][0] + GAP_JA
        T[i][0] = 1
    for j in range(1, m + 1):
        S[0][j] = S[0][j - 1] + GAP_ZH
        T[0][j] = 2
    sims = {}
    gja, gzh = (GAP_JA, -0.01) if soft else (GAP_JA, GAP_ZH)
    for i in range(1, n + 1):
        ja = ja_rows[i - 1]["text"]
        la = len(V.norm_flat(V.clean_text(ja)))
        for j in range(1, m + 1):
            zr = zh_rows[j - 1]
            key = (i - 1, j - 1)
            t = A.text_sim(ja, zr["text"]) if zr.get("valid", True) else None
            if soft:
                t = 0.12 + max(t or 0.0, 0.0) if zr.get("valid", True) else -0.05
            elif t is None:
                t = -1.0
            elif t < DIAG_MIN:
                t = -1.0
            else:
                lz = len(V.norm_flat(V.clean_text(zr["text"])))
                ratio = lz / la if la else 0
                if not (0.20 <= ratio <= 2.8):
                    t = -0.4
                else:
                    t = t - 0.15
            sims[key] = t
            d = S[i - 1][j - 1] + t
            u = S[i - 1][j] + gja
            l = S[i][j - 1] + gzh
            if d >= u and d >= l:
                S[i][j] = d
                T[i][j] = 0
            elif u >= l:
                S[i][j] = u
                T[i][j] = 1
            else:
                S[i][j] = l
                T[i][j] = 2
    out = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and T[i][j] == 0:
            t = sims[(i - 1, j - 1)]
            if soft:
                out.append((i - 1, j - 1, t - 0.12))
            elif t >= DIAG_MIN - 0.15:
                out.append((i - 1, j - 1, t + 0.15))
            i -= 1
            j -= 1
        elif i > 0 and (j == 0 or T[i][j] == 1):
            i -= 1
        else:
            j -= 1
    out.reverse()
    return out


def zh_is_text(t):
    """XP 侧行是否像对白译文（去掉控制码后汉字占比够高）。"""
    s = V.ESC.sub("", t)
    n = len(s.strip())
    if n < 2:
        return False
    return len(CJK.findall(s)) / n >= 0.5


def xp_lines(xps, name):
    out = []
    for s, _seg, f in xps[name]:
        t = f["text"]
        out.append(dict(seq=s, text=t, kanji=set(CJK.findall(t)),
                        valid=zh_is_text(t)))
    return out


def locate(args):
    excludes = parse_excludes(args.exclude)
    ids = set(int(x) for x in args.containers.split(",")) if args.containers else None
    dc = A.load_dc_containers(Path(args.disc), V.load_alloc(Path(args.alloc)))
    xps = A.load_xp_files(args.db)
    applied = load_applied(args.db)
    dup = {}
    for (_ci, _ki), (f, seq, zh, ja) in applied.items():
        if not (ja and zh and KANA.search(ja) and zh_is_text(zh)):
            continue
        key = V.norm_flat(V.clean_text(ja))
        if key and key not in dup:
            dup[key] = (zh, f, seq)
    units, inv, seqpos = V.build_unit_index(xps)
    zh_cache = {}

    def zhfile(name):
        if name not in zh_cache:
            zh_cache[name] = xp_lines(xps, name)
        return zh_cache[name]

    out_rows, sum_rows = [], []
    for c in dc:
        idx = c["idx"]
        if ids and idx not in ids:
            continue
        rem = []
        for i, (raw_i, seg, f) in enumerate(c["kept"]):
            if (idx, i) in applied or (idx, i) in excludes:
                continue
            t = V.clean_text(f["text"])
            if not t.strip():
                continue
            kana = bool(KANA.search(t))
            kanji = set(CJK.findall(V._norm_jp(t)))
            ascii_only = all(ord(ch) < 0x80 for ch in t)
            if ascii_only or V.META.search(t):
                continue
            rem.append(dict(ki=i, raw=raw_i, text=t, kana=kana,
                            kanji=kanji, seg_len=len(seg)))
        if not rem:
            continue
        dp_rows = [r for r in rem if r["kana"] or len(r["kanji"]) >= 2]
        assigned = {}       # ki -> dict(file, seq, zh, t, method)
        covered = set()

        # ---- 锚点分区 ----
        groups = defaultdict(list)
        for (ci, ki), (f, seq, _zh, _ja) in applied.items():
            if ci != idx or f not in xps or seq not in seqpos.get(f, {}):
                continue
            groups[f].append((ki, seq))
        # 镜像里已是中文、但未记账的行：XP 中唯一精确对应 → 免费锚点
        pseudo = []
        for r in rem:
            if r["kana"] or len(r["kanji"]) < 2:
                continue
            cands = V.retrieve_line(r["text"], units, inv, topk=30)
            hits = set()
            for _s, _cov, uid in cands:
                name, seq, zh, _uks = units[uid]
                if (zh_is_text(zh)
                        and V.norm_flat(V.clean_text(r["text"])) == V.norm_flat(zh)):
                    hits.add((name, seq))
            if len(hits) == 1:
                f, seq = hits.pop()
                if f in xps and (not groups or f in groups):
                    pseudo.append((r["ki"], f, seq))
        for ki, f, seq in pseudo:
            groups[f].append((ki, seq))
        for f in list(groups):
            groups[f].sort()
            keep, last = [], -1
            for ki, seq in groups[f]:
                if seq < last:
                    continue
                keep.append((ki, seq))
                last = seq
            groups[f] = keep
            if not groups[f]:
                del groups[f]

        def region_dp(file, ja_rows, zlo, zhi, need=1, block_ok=False):
            zrows = zhfile(file)[zlo:zhi]
            pairs = dp_align(ja_rows, zrows)
            good = [(i, j, t) for i, j, t in pairs if t >= OK_SIM]
            if len(good) < need:
                # 两侧都是硬锚点的等量块：无文本证据也按顺序 1:1 落位
                if block_ok and ja_rows and zrows and abs(len(ja_rows) - len(zrows)) <= 3:
                    soft = dp_align(ja_rows, zrows, soft=True)
                    n_fill = 0
                    for i, j, t in soft:
                        r = ja_rows[i]
                        if r["ki"] in assigned:
                            continue
                        zr = zrows[j]
                        tt = A.text_sim(r["text"], zr["text"]) or 0.0
                        assigned[r["ki"]] = dict(file=file, seq=zr["seq"], zh=zr["text"],
                                                 t=tt, method="pos_block")
                        covered.add(r["ki"])
                        n_fill += 1
                    return n_fill
                return 0
            for i, j, t in pairs:
                r = ja_rows[i]
                zr = zrows[j]
                method = "direct" if t >= STRONG_SIM else ("ordered" if t >= OK_SIM else "weak")
                cur = assigned.get(r["ki"])
                if cur is None or t > cur["t"]:
                    assigned[r["ki"]] = dict(file=file, seq=zr["seq"],
                                             zh=zr["text"], t=t, method=method)
                covered.add(r["ki"])
            # 锚点之间的等量填空（含纯假名行）
            bound = [(-1, -1)] + [(i, j) for i, j, t in pairs if t >= OK_SIM] + [(len(ja_rows), len(zrows))]
            for (i1, j1), (i2, j2) in zip(bound, bound[1:]):
                js = list(range(i1 + 1, i2))
                zs = list(range(j1 + 1, j2))
                if not js or not zs or abs(len(js) - len(zs)) > 2:
                    continue
                sub = dp_align([ja_rows[a] for a in js], [zrows[b] for b in zs], soft=True)
                for a, b, _t in sub:
                    r = ja_rows[js[a]]
                    if r["ki"] in assigned:
                        continue
                    zr = zrows[zs[b]]
                    tt = A.text_sim(r["text"], zr["text"]) or 0.0
                    assigned[r["ki"]] = dict(file=file, seq=zr["seq"], zh=zr["text"],
                                             t=tt, method="pos_block")
                    covered.add(r["ki"])
            return len(good)

        for f, grp in groups.items():
            pos = seqpos[f]
            # 锚点之间
            for (k1, s1), (k2, s2) in zip(grp, grp[1:]):
                ja_rows = [r for r in dp_rows if k1 < r["ki"] < k2 and r["ki"] not in covered]
                if not ja_rows:
                    continue
                region_dp(f, ja_rows, pos[s1] + 1, pos[s2], need=1, block_ok=True)
            # 前缀 / 后缀
            k0, s0 = grp[0]
            ja_rows = [r for r in dp_rows if r["ki"] < k0 and r["ki"] not in covered]
            if ja_rows:
                region_dp(f, ja_rows, max(0, pos[s0] - args.prefix), pos[s0], need=2)
            k1, s1 = grp[-1]
            ja_rows = [r for r in dp_rows if r["ki"] > k1 and r["ki"] not in covered]
            if ja_rows:
                zrows = zhfile(f)
                region_dp(f, ja_rows, pos[s1] + 1,
                          min(len(zrows), pos[s1] + 1 + args.suffix), need=2)

        # ---- 锚点未覆盖：候选文件窗口 DP ----
        left = [r for r in dp_rows if r["ki"] not in covered]
        if left:
            votes = Counter()
            best_pos = defaultdict(list)
            for r in left:
                cands = V.retrieve_line(r["text"], units, inv, topk=args.topk)
                for s, _cov, uid in cands:
                    name, seq, zh, _uks = units[uid]
                    if not zh_is_text(zh):
                        continue
                    if s >= OK_SIM:
                        votes[name] += 1
                    if s >= DIAG_MIN:
                        best_pos[name].append(seqpos[name].get(seq, 0))
            cand_files = [n for n, _ in votes.most_common(4)]
            for name in cand_files:
                ps = best_pos.get(name)
                if not ps:
                    continue
                zlo = max(0, min(ps) - args.prefix)
                zhi = min(len(zhfile(name)), max(ps) + args.suffix)
                region_dp(name, left, zlo, zhi, need=2)

        # ---- 重复句词典（已写盘日→中，精确同文）----
        for r in rem:
            if not r["kana"]:
                continue
            hit = dup.get(V.norm_flat(V.clean_text(r["text"])))
            if not hit:
                continue
            cur = assigned.get(r["ki"])
            if cur is not None and cur["t"] >= 0.999:
                continue
            zh, f, seq = hit
            assigned[r["ki"]] = dict(file=f, seq=seq, zh=zh, t=1.0, method="dup")
            covered.add(r["ki"])

        # ---- 输出 ----
        for r in rem:
            if not r["kana"]:
                continue
            a = assigned.get(r["ki"])
            out_rows.append(dict(
                container=idx, kept_idx=r["ki"], raw_idx=r["raw"],
                ja=r["text"],
                xp_file=(a or {}).get("file", ""),
                xp_seq=(a or {}).get("seq", ""),
                zh=(a or {}).get("zh", ""),
                sim=round((a or {}).get("t", 0.0), 3),
                method=(a or {}).get("method", "none"),
                n_kanji=len(r["kanji"]),
            ))

    # ---- 跨容器重复句传播：同一日文行在别处已有强映射 ----
    gmap = {}
    for r in out_rows:
        if r["sim"] >= STRONG_SIM and r["method"] in ("direct", "ordered", "dup"):
            key = V.norm_flat(V.clean_text(r["ja"]))
            ent = gmap.setdefault(key, Counter())
            ent[(r["zh"], r["xp_file"], r["xp_seq"])] += 1
    for r in out_rows:
        if r["sim"] >= STRONG_SIM or r["method"] not in ("none", "weak", "pos", "pos_block"):
            continue
        ent = gmap.get(V.norm_flat(V.clean_text(r["ja"])))
        if not ent:
            continue
        (zh, f, seq), _n = ent.most_common(1)[0]
        r.update(xp_file=f, xp_seq=seq, zh=zh, sim=0.9, method="dup_x")

    # ---- 同一容器/文件内保证顺序单调：保留最长非降链，其余降级 ----
    groups = defaultdict(list)
    for r in out_rows:
        if r["method"] in ("none", "dup", "dup_x"):
            continue
        groups[(r["container"], r["xp_file"])].append(r)
    dropped = 0
    for (_ci, _f), rs in groups.items():
        rs.sort(key=lambda x: int(x["kept_idx"]))
        n = len(rs)
        if n < 2:
            continue
        w = {"direct": 3.0, "ordered": 2.0, "weak": 1.5, "pos": 1.0, "pos_block": 1.0}
        dp = [None] * n
        best_i, best_v = -1, (0, 0.0)
        for i in range(n):
            cur = (1, w.get(rs[i]["method"], 1.0))
            prev = -1
            si = int(rs[i]["xp_seq"])
            for j in range(i):
                if int(rs[j]["xp_seq"]) < si:
                    cand = (dp[j][0][0] + 1, dp[j][0][1] + cur[1])
                    if cand > cur:
                        cur, prev = cand, j
            dp[i] = (cur, prev)
            if cur > best_v:
                best_i, best_v = i, cur
        keep = set()
        i = best_i
        while i >= 0:
            keep.add(i)
            i = dp[i][1]
        for i, r in enumerate(rs):
            if i not in keep:
                r.update(xp_file="", xp_seq="", zh="", sim=0.0, method="none")
                dropped += 1
    if dropped:
        print(f"[mono] 降级 {dropped} 行（顺序冲突）")

    # ---- 统计（以最终映射为准）----
    sum_rows = []
    for idx in sorted({r["container"] for r in out_rows}):
        rs = [r for r in out_rows if r["container"] == idx]
        n_dlg = len(rs)
        s_direct = sum(1 for r in rs if r["sim"] >= OK_SIM and r["method"] != "none")
        s_pos = sum(1 for r in rs if r["method"] in ("pos", "pos_block"))
        s_tot = sum(1 for r in rs if r["method"] != "none")
        sum_rows.append(dict(container=idx, dlg=n_dlg, direct=s_direct, pos=s_pos,
                             total=s_tot,
                             pct=round(100.0 * s_tot / n_dlg, 1) if n_dlg else 0.0))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["container", "kept_idx", "raw_idx", "ja",
                                           "xp_file", "xp_seq", "zh", "sim", "method",
                                           "n_kanji"])
        w.writeheader()
        w.writerows(out_rows)
    sout = out.with_name(out.stem + "-summary.csv")
    with sout.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["container", "dlg", "direct", "pos", "total", "pct"])
        w.writeheader()
        w.writerows(sum_rows)

    tot = sum(r["dlg"] for r in sum_rows)
    dri = sum(r["direct"] for r in sum_rows)
    pos = sum(r["pos"] for r in sum_rows)
    allc = sum(r["total"] for r in sum_rows)
    print(f"容器 {len(sum_rows)}  对白行 {tot}  证据定位 {dri} ({100*dri/tot:.1f}%)  "
          f"顺序pos {pos}  合计落位 {allc} ({100*allc/tot:.1f}%)")
    print("按区段：")
    for lo, hi, label in ((0, 45, "0-45"), (46, 73, "46-73"), (74, 99, "74-99")):
        rs = [r for r in sum_rows if lo <= r["container"] <= hi]
        t = sum(r["dlg"] for r in rs)
        d = sum(r["direct"] for r in rs)
        p = sum(r["pos"] for r in rs)
        a = sum(r["total"] for r in rs)
        print(f"  {label}: 对白 {t}  证据 {d} ({100*d/t if t else 0:.1f}%)  pos {p}  合计 {a}")
    print(f"明细 -> {out}\n汇总 -> {sout}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--disc", default=str(ROOT / "out/pm3-zht/Princess Maker Collection (Japan) (Track 5).bin"))
    ap.add_argument("--db", default=str(ROOT / "data/text/pm_text.sqlite3"))
    ap.add_argument("--alloc", default=str(ROOT / "data/text/alloc_zht.csv"))
    ap.add_argument("--out", default=str(ROOT / "work/hidden-align/locate-v4.csv"))
    ap.add_argument("--containers", default="", help="逗号分隔；空=全部")
    ap.add_argument("--exclude", default=DEFAULT_EXCLUDES)
    ap.add_argument("--prefix", type=int, default=250)
    ap.add_argument("--suffix", type=int, default=300)
    ap.add_argument("--topk", type=int, default=60)
    args = ap.parse_args()
    return locate(args)


if __name__ == "__main__":
    raise SystemExit(main())
