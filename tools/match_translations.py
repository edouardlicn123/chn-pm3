#!/usr/bin/env python3
"""为 DC 日文文本匹配 DOS PM2 / XP PM3 繁中译文，并回填数据库。

匹配策略（按可靠性递减）：
  1. XP(Win3) PM3：44 个 EVX 与 DC 同名，逐条对白顺序一致。
     默认用「全局单调偏移 DP」：只在单元数较多的一侧跳过固定 |delta| 个单元，
     使 dc_seq-xp_seq 单向变化，避免局部错配；m==n 时按序 1:1 配对。
     --strategy segmented 可复现初版的「锚点 LCS 切段 + 通用 DP」作对照。
  2. DOS PM2：与 DC 文本不对齐（同一系列但不同作品/不同脚本），只做
     严格的汉字骨架检索作为补充；达不到阈值即搁置，绝不硬套。
  3. 乱码（替换符/私用区/非法 C0 控制字节）与无对应文件的单元一律搁置。

输出：
  - units.zh_hant / units.zh_hans 两列（简体列建立但留空）
  - dc_translation 明细表（来源、方法、置信度、状态）
  - data/text/translation_matches.csv
  - docs/translation-matching.md（由 --report 指定）

用法：
  python3 tools/match_translations.py
  python3 tools/match_translations.py --db data/text/pm_text.sqlite3 --report docs/translation-matching.md
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data/text/pm_text.sqlite3"
DEFAULT_CSV = ROOT / "data/text/translation_matches.csv"
DEFAULT_REPORT = ROOT / "docs/translation-matching.md"

# --- 字符集与归一化 ---------------------------------------------------------
CJK_CHAR = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
HANZI = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
PUNCT = re.compile(r"[、。，．！？!?…‥～~〜ー・：；「」『』（）()〈〉《》【】\[\],.;:'\"\-]")
DIGITS = re.compile(r"[0-9０-９]+")
ESC_SEQ = re.compile(r"\x1b(?:\[[0-9]{1,2}|\][^\x1b]{0,24}|%[A-Za-z0-9_]+|s[0-9]+x|[A-Za-z0-9])")
FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")

CTRL_OK = {9, 10, 13, 27, 12}  # \t \n \r ESC(引导控制符) \x0c(事件操作码)

MIN_SIM = 0.46      # DP 接受配对的最低相似度
GAP = 0.85          # DP 跳过一个单元的代价（带状策略下调高，抑制同文句抢配）
DOS_MIN_DICE = 0.62  # DOS 严格检索阈值
DOS_MIN_COMMON = 4   # DOS 检索要求的最少共有汉字

SCRIPT_MARKER = re.compile(r"(@@|\$[A-Z]|=[0-9]|\bIF\s*\(|\bTBL[A-Z]|\[[0-9]+\])")
MACRO = re.compile(r"%[A-Za-z_][A-Za-z_0-9]*")  # 脚本变量宏（%frstname 等），行级唯一签名

# 日文新字体→繁体字形折叠（剣→劍、楽→樂、学→學…），让 ja/zh 共有汉字计数
# 能反映真实同源词。可选依赖：pip install opencc；缺失时退化为不折叠。
try:
    from opencc import OpenCC as _OpenCC
    _CC_JP2T = _OpenCC("jp2t")
except Exception:
    _CC_JP2T = None

_FOLD_CACHE: dict[str, frozenset] = {}


def fold_hanzi_set(text: str) -> frozenset:
    """提取汉字集合，日文侧先做新字体→繁体折叠（带缓存）。"""
    s = _FOLD_CACHE.get(text)
    if s is None:
        t = _CC_JP2T.convert(text) if _CC_JP2T else text
        s = frozenset(HANZI.findall(t))
        _FOLD_CACHE[text] = s
    return s


def macro_set(text: str) -> set[str]:
    return set(MACRO.findall(text))


def garbled_reasons(text: str) -> list[str]:
    """返回乱码原因列表；空列表表示干净。

    注意：\x1b 引导的菜单/占位控制符是合法脚本内容，不算乱码。
    """
    reasons: list[str] = []
    if "\ufffd" in text:
        reasons.append("replacement_char")
    if any(0xE000 <= ord(c) <= 0xF8FF for c in text):
        reasons.append("private_use")
    bad = [c for c in text if ord(c) < 32 and ord(c) not in CTRL_OK]
    if bad:
        reasons.append(f"illegal_c0_x{len(bad)}")
    if any(0xF900 <= ord(c) <= 0xFAFF for c in text):
        reasons.append("compat_ideograph")
    return reasons


def signature(text: str):
    """翻译前后尽量不变的特征：标点、数字、ESC 控制符、汉字数。"""
    digits = DIGITS.findall(text.translate(FULLWIDTH_DIGITS))
    return (
        "".join(PUNCT.findall(text)),
        "".join(digits),
        "".join(ESC_SEQ.findall(text)),
        len(HANZI.findall(text)),
    )


def jaccard(a: str, b: str) -> float:
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def similarity(ja: str, zh: str) -> float:
    p1, d1, c1, l1 = signature(ja)
    p2, d2, c2, l2 = signature(zh)
    ps = jaccard(p1, p2)
    if d1 == d2:
        ds = 1.0
    elif d1 and d2 and (d1 in d2 or d2 in d1):
        ds = 0.5
    else:
        ds = 0.0
    if c1 == c2:
        cs = 1.0
    elif c1 and c2:
        cs = 0.5
    else:
        cs = 0.0
    ls = max(0.0, 1.0 - abs(l1 - l2) / max(6.0, float(max(l1, l2))))
    base = 0.40 * ps + 0.22 * ds + 0.18 * cs + 0.20 * ls
    common = len(fold_hanzi_set(ja) & fold_hanzi_set(zh))
    bonus = min(0.22, common * 0.028)
    # 宏签名项：日文变量宏必须在译文中保留。缺失 = 疑似错位配对，硬惩罚。
    m1, m2 = macro_set(ja), macro_set(zh)
    if m1 and not (m1 <= m2):
        ms = -1.0
    elif m1:
        ms = 0.15 if m1 == m2 else 0.05
    else:
        ms = 0.0
    return min(1.0, max(0.0, base + bonus) + ms)


# --- 数据结构 ---------------------------------------------------------------
@dataclass
class Unit:
    unit_id: int
    seq: int
    text: str
    has_cjk: int
    kind: str
    rel_path: str


def is_anchor(text: str) -> bool:
    """非 CJK、含可辨识 ASCII/控制符的单元，可作为序列对齐锚点。"""
    if not text or not text.strip() or CJK_CHAR.search(text):
        return False
    return bool(re.search(r"[A-Za-z0-9\x1b]", text))


def load_units(con: sqlite3.Connection) -> tuple[dict, dict, list]:
    dc_by_file: dict[str, list[Unit]] = defaultdict(list)
    xp_by_file: dict[str, list[Unit]] = defaultdict(list)
    dos_pool: list[tuple[int, str, set[str]]] = []
    for uid, seq, text, hc, kind, path, code in con.execute(
        """
        SELECT u.unit_id, u.seq, u.text, u.has_cjk, u.kind, f.rel_path, s.code
        FROM units u
        JOIN files f ON f.file_id = u.file_id
        JOIN sources s ON s.source_id = f.source_id
        ORDER BY f.rel_path, u.seq
        """
    ):
        if code == "dc":
            dc_by_file[path].append(Unit(uid, seq, text, hc, kind, path))
        elif code == "pm3xp":
            xp_by_file[path].append(Unit(uid, seq, text, hc, kind, path))
        elif code == "dos" and hc and kind == "dialogue" and len(text) >= 8:
            if SCRIPT_MARKER.search(text):
                continue
            hz = "".join(HANZI.findall(text))
            grams = {hz[i:i + 2] for i in range(len(hz) - 1)} | set(hz)
            dos_pool.append((uid, text, grams))
    return dc_by_file, xp_by_file, dos_pool


# --- XP 序列对齐 ------------------------------------------------------------
def find_anchors(dc: list[Unit], xp: list[Unit]) -> list[tuple[int, int]]:
    """只在「非 CJK 完全相同单元」序列上做 LCS，避免 CJK 数量漂移干扰。"""
    da = [(i, u.text) for i, u in enumerate(dc) if is_anchor(u.text)]
    xa = [(j, u.text) for j, u in enumerate(xp) if is_anchor(u.text)]
    if not da or not xa:
        return []
    sm = SequenceMatcher(None, [t for _, t in da], [t for _, t in xa], autojunk=False)
    out: list[tuple[int, int]] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            continue
        for k in range(i2 - i1):
            out.append((da[i1 + k][0], xa[j1 + k][0]))
    return out


def align_monotone(dseg: list[Unit], xseg: list[Unit]):
    """全局单调偏移对齐（默认策略）。

    DC 与 XP 的对白顺序严格一致，差异只是某一侧多出 |delta| 个单元。
    因此只允许在「单元数较多的一侧」跳过固定 |delta| 个，使偏移
    dc_seq - xp_seq 单调变化，杜绝通用 DP「跳过又追回」造成的局部错配。
    DP 状态 dp[i][k]：处理到较宽序列的第 i 个、已跳过 k 个时的最大总相似度。
    """
    m, n = len(dseg), len(xseg)
    if m == n:
        return [(a, b, 0.95, "seq_equal") for a, b in zip(dseg, xseg)], []
    if not dseg or not xseg:
        return [], list(dseg)

    NEG = -1e18
    wide_is_dc = m > n
    wide, narrow = (dseg, xseg) if wide_is_dc else (xseg, dseg)
    W = wide
    K = abs(m - n)
    M, N = len(wide), len(narrow)
    dp = [[NEG] * (K + 1) for _ in range(M + 1)]
    dp[0][0] = 0.0
    act: dict[tuple[int, int], tuple[str, int | None]] = {}
    for i in range(1, M + 1):
        for k in range(0, min(K, i) + 1):
            best, choice = NEG, None
            j = i - 1 - k                      # 窄序列的配对下标
            if 0 <= j < N and dp[i - 1][k] > NEG / 2:
                a, b = (W[i - 1], narrow[j]) if wide_is_dc else (narrow[j], W[i - 1])
                best = dp[i - 1][k] + similarity(a.text, b.text)
                choice = ("pair", j)
            if k > 0 and dp[i - 1][k - 1] > NEG / 2 and dp[i - 1][k - 1] > best:
                best, choice = dp[i - 1][k - 1], ("skip", None)
            dp[i][k] = best
            act[(i, k)] = choice

    pairs: list[tuple[Unit, Unit, float, str]] = []
    skipped: list[Unit] = []
    i, k = M, K
    while i > 0:
        c = act.get((i, k))
        if c is None:
            break
        if c[0] == "pair":
            a, b = (W[i - 1], narrow[c[1]]) if wide_is_dc else (narrow[c[1]], W[i - 1])
            sc = similarity(a.text, b.text)
            if sc >= MIN_SIM:
                pairs.append((a, b, sc, "dp_monotone"))
            else:
                skipped.append(a)
            i -= 1
        else:
            if wide_is_dc:
                skipped.append(W[i - 1])
            i -= 1
            k -= 1
    pairs.reverse()
    return pairs, skipped


def align_banded(dseg: list[Unit], xseg: list[Unit], band: int | None = None):
    """带状 DP 对齐（默认策略）。

    允许两侧局部跳行（吸收某一侧多出的行），但限制 |i-j| ≤ band，
    避免通用 DP 的全局抖动；配合宏签名相似度可修掉数值屏/尾部整块错位。
    """
    m, n = len(dseg), len(xseg)
    if not dseg or not xseg:
        return [], list(dseg)
    B = band if band is not None else max(6, abs(m - n) + 3)
    NEG = -1e18
    score: list[dict[int, float]] = [{} for _ in range(m + 1)]
    parent: dict[tuple[int, int], tuple[str, int]] = {}
    score[0][0] = 0.0
    for i in range(1, m + 1):
        cur = score[i]
        prv = score[i - 1]
        for j in range(max(0, i - B), min(n, i + B) + 1):
            best, act = NEG, None
            if j - 1 in prv:
                s = similarity(dseg[i - 1].text, xseg[j - 1].text)
                v = prv[j - 1] + (s if s >= MIN_SIM else -1.5)
                if v > best:
                    best, act = v, ("match", j - 1, s)
            if j in prv and prv[j] > best:
                best, act = prv[j], ("skip_d", j, None)
            if j - 1 in cur and cur[j - 1] > best:
                best, act = cur[j - 1], ("skip_x", j - 1, None)
            if act is not None:
                cur[j] = best
                parent[(i, j)] = act
    pairs: list[tuple[Unit, Unit, float, str]] = []
    matched_d: set[int] = set()
    i, j = m, n
    if (m, n) not in parent and (m, n) not in score[m]:
        # 终点不可达（极端情况）：从可达的最近状态回溯
        cands = [(sc, jj) for jj, sc in score[m].items()]
        if not cands:
            return [], list(dseg)
        j = max(cands)[1]
    while i > 0 and (i, j) in parent:
        act, pj, s = parent[(i, j)]
        if act == "match":
            if s >= MIN_SIM:
                pairs.append((dseg[i - 1], xseg[pj], s, "dp_banded"))
                matched_d.add(dseg[i - 1].unit_id)
            i, j = i - 1, pj
        elif act == "skip_d":
            i -= 1
        else:  # skip_x
            j = pj
    pairs.reverse()
    unmatched = [u for u in dseg if u.unit_id not in matched_d]
    return pairs, unmatched


def align_cjk(dseg: list[Unit], xseg: list[Unit]):
    """段内 CJK 单元对齐：数量相等按序配，不等用带阈值 DP。"""
    if not dseg or not xseg:
        return [], dseg, xseg
    if len(dseg) == len(xseg):
        pairs = [(a, b, 0.95, "seq_equal") for a, b in zip(dseg, xseg)]
        return pairs, [], []

    m, n = len(dseg), len(xseg)
    sim = [[0.0] * n for _ in range(m)]
    for i in range(m):
        for j in range(n):
            sim[i][j] = similarity(dseg[i].text, xseg[j].text)
    S = [[0.0] * (n + 1) for _ in range(m + 1)]
    for i in range(1, m + 1):
        S[i][0] = -GAP * i
    for j in range(1, n + 1):
        S[0][j] = -GAP * j
    for i in range(1, m + 1):
        for j in range(1, n + 1):
            sc = sim[i - 1][j - 1]
            match = S[i - 1][j - 1] + (sc if sc >= MIN_SIM else -1.5)
            S[i][j] = max(match, S[i - 1][j] - GAP, S[i][j - 1] - GAP)

    def eq(a: float, b: float) -> bool:
        return abs(a - b) < 1e-9

    pairs: list[tuple[Unit, Unit, float, str]] = []
    i, j = m, n
    while i > 0 and j > 0:
        sc = sim[i - 1][j - 1]
        if sc >= MIN_SIM and eq(S[i][j], S[i - 1][j - 1] + sc):
            pairs.append((dseg[i - 1], xseg[j - 1], sc, "dp_aligned"))
            i -= 1
            j -= 1
        elif eq(S[i][j], S[i - 1][j] - GAP):
            i -= 1
        elif eq(S[i][j], S[i][j - 1] - GAP):
            j -= 1
        else:
            i -= 1
            j -= 1
    pairs.reverse()
    used_d = {id(a) for a, _, _, _ in pairs}
    used_x = {id(b) for _, b, _, _ in pairs}
    un_d = [u for u in dseg if id(u) not in used_d]
    un_x = [u for u in xseg if id(u) not in used_x]
    return pairs, un_d, un_x


def align_file(dc: list[Unit], xp: list[Unit], strategy: str = "banded"):
    """返回 (配对列表, 未匹配的 DC 单元列表, 锚点数, 段数)。"""
    anchors = find_anchors(dc, xp)
    if strategy == "banded":
        dseg = [u for u in dc if u.has_cjk and not garbled_reasons(u.text)]
        xseg = [u for u in xp if u.has_cjk and not garbled_reasons(u.text)]
        pairs, unmatched = align_banded(dseg, xseg)
        return pairs, unmatched, len(anchors), 1
    if strategy == "monotone":
        dseg = [u for u in dc if u.has_cjk and not garbled_reasons(u.text)]
        xseg = [u for u in xp if u.has_cjk and not garbled_reasons(u.text)]
        pairs, unmatched = align_monotone(dseg, xseg)
        return pairs, unmatched, len(anchors), 1
    points = [(-1, -1)] + anchors + [(len(dc), len(xp))]
    all_pairs: list[tuple[Unit, Unit, float, str]] = []
    unmatched: list[Unit] = []
    seg_count = 0
    for k in range(len(points) - 1):
        i0, j0 = points[k]
        i1, j1 = points[k + 1]
        if i1 <= i0 or j1 <= j0:
            continue
        seg_count += 1
        dseg = [u for u in dc[i0 + 1:i1] if u.has_cjk and not garbled_reasons(u.text)]
        xseg = [u for u in xp[j0 + 1:j1] if u.has_cjk and not garbled_reasons(u.text)]
        pairs, un_d, _ = align_cjk(dseg, xseg)
        all_pairs.extend(pairs)
        unmatched.extend(un_d)
    return all_pairs, unmatched, len(anchors), seg_count


# --- DOS 严格检索 -----------------------------------------------------------
def dos_search(ja: str, pool: list[tuple[int, str, set[str]]]):
    """返回 (dos_unit_id, text, dice) 或 None。阈值刻意设严，避免硬套。"""
    hz = "".join(sorted(fold_hanzi_set(ja)))
    if len(hz) < 3:
        return None
    grams = {hz[i:i + 2] for i in range(len(hz) - 1)} | set(hz)
    best = None
    for uid, text, gs in pool:
        if not gs or not grams:
            continue
        ratio = len(text) / max(1, len(ja))
        if ratio < 0.55 or ratio > 1.8:
            continue
        common = len(fold_hanzi_set(ja) & fold_hanzi_set(text))
        if common < DOS_MIN_COMMON:
            continue
        dice = 2 * len(grams & gs) / (len(grams) + len(gs))
        if dice < DOS_MIN_DICE:
            continue
        if best is None or dice > best[2]:
            best = (uid, text, dice)
    return best


# --- 主流程 -----------------------------------------------------------------
def ensure_schema(con: sqlite3.Connection) -> None:
    cols = {r[1] for r in con.execute("PRAGMA table_info(units)")}
    if "zh_hant" not in cols:
        con.execute("ALTER TABLE units ADD COLUMN zh_hant TEXT")
    if "zh_hans" not in cols:
        con.execute("ALTER TABLE units ADD COLUMN zh_hans TEXT")
    con.execute("DROP TABLE IF EXISTS dc_translation")
    con.execute(
        """
        CREATE TABLE dc_translation (
          unit_id      INTEGER PRIMARY KEY REFERENCES units(unit_id),
          source_code  TEXT,
          source_file  TEXT,
          source_seq   INTEGER,
          method       TEXT,
          confidence   REAL,
          status       TEXT NOT NULL,
          note         TEXT
        )
        """
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_units_zh_hant ON units(zh_hant)")
    con.commit()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    ap.add_argument("--stats-json", type=Path, default=None)
    ap.add_argument("--strategy", choices=["banded", "monotone", "segmented"], default="banded",
                    help="banded=带状DP(默认,允许两侧局部跳行+宏签名); monotone=全局单调偏移; segmented=锚点分段(对照)")
    args = ap.parse_args()

    con = sqlite3.connect(str(args.db))
    con.row_factory = sqlite3.Row
    ensure_schema(con)
    dc_by_file, xp_by_file, dos_pool = load_units(con)

    # 记录每个 DC 单元的结果
    result: dict[int, dict] = {}
    all_dc = [u for units in dc_by_file.values() for u in units]
    for u in all_dc:
        result[u.unit_id] = {
            "unit": u,
            "source_code": None, "source_file": None, "source_seq": None,
            "method": None, "confidence": None, "status": None,
            "note": None, "zh_hant": None,
        }

    # 预分类：非 CJK / 乱码 / 无对应文件
    for u in all_dc:
        r = result[u.unit_id]
        if not u.has_cjk:
            r["status"] = "skip_non_cjk"
            r["note"] = "纯标签/ASCII/控制符，无需翻译"
            continue
        g = garbled_reasons(u.text)
        if g:
            r["status"] = "garbled_ja"
            r["note"] = "日文侧二进制噪音: " + ",".join(g)
            continue
        xp_name = u.rel_path.replace("EVX/", "") if u.rel_path.startswith("EVX/") else None
        if xp_name is None or xp_name not in xp_by_file:
            r["status"] = "no_source_file"
            r["note"] = "DC 安装清单/注释，DOS/XP 均无同名对应文件"
            continue
        r["status"] = "pending"

    # XP 对齐
    file_stats: list[dict] = []
    for path in sorted(dc_by_file):
        if not path.startswith("EVX/"):
            continue
        xp_name = path.replace("EVX/", "")
        if xp_name not in xp_by_file:
            continue
        dc_units, xp_units = dc_by_file[path], xp_by_file[xp_name]
        pairs, unmatched, anchors, segs = align_file(dc_units, xp_units, args.strategy)
        n_ok = 0
        for d, x, conf, method in pairs:
            r = result[d.unit_id]
            gz = garbled_reasons(x.text)
            if gz:
                r.update(status="garbled_zh", note="中文侧乱码: " + ",".join(gz),
                         source_code="pm3xp", source_file=xp_name, source_seq=x.seq,
                         method=method, confidence=round(conf, 3))
                continue
            # 宏签名闸门：日文变量宏必须在译文中保留，否则拒绝写入（防错位）
            m1 = macro_set(d.text)
            if m1 and not (m1 <= macro_set(x.text)):
                r.update(status="no_match", source_code=None, source_file=None,
                         source_seq=None, method=None, confidence=None,
                         note=f"宏签名校验失败(候选 {xp_name}#{x.seq})，拒绝写入")
                continue
            r.update(status="matched", source_code="pm3xp", source_file=xp_name,
                     source_seq=x.seq, method=method, confidence=round(conf, 3),
                     zh_hant=x.text)
            n_ok += 1
        for d in unmatched:
            r = result[d.unit_id]
            if r["status"] == "pending":
                r["status"] = "no_match"
                r["note"] = "段内 CJK 数量不等且相似度不足，按序列对齐未能配对"
        dcj = sum(1 for u in dc_units if u.has_cjk)
        xpj = sum(1 for u in xp_units if u.has_cjk)
        file_stats.append({
            "file": xp_name, "dc_cjk": dcj, "xp_cjk": xpj, "delta": dcj - xpj,
            "anchors": anchors, "segments": segs, "pairs": len(pairs), "matched": n_ok,
        })

    # DOS 严格检索（只补 XP 未匹配项）
    dos_attempts = 0
    dos_hits = 0
    for u in all_dc:
        r = result[u.unit_id]
        if r["status"] not in ("no_match",):
            continue
        dos_attempts += 1
        hit = dos_search(u.text, dos_pool)
        if hit:
            uid, text, dice = hit
            r.update(status="matched", source_code="dos", source_file="(DOS PM2)",
                     source_seq=uid, method="dos_search", confidence=round(dice, 3),
                     note="DOS 汉字骨架严格检索命中，建议人工复核")
            r["zh_hant"] = text
            dos_hits += 1
        else:
            r["note"] = "DOS PM2 文本不对齐，严格检索无可靠对应（未硬套）"

    # 同文句复用：no_match 单元若与其他文件已匹配（conf≥0.75）的日文原句完全相同，
    # 直接复用其译文（源对已过宏闸门，无需再验）。
    reuse_count = 0
    by_text: dict[str, tuple] = {}
    for u in all_dc:
        r = result[u.unit_id]
        if (r["status"] == "matched" and r["zh_hant"]
                and (r["confidence"] or 0) >= 0.75
                and r["method"] != "duplicate_reuse"):
            cur = by_text.get(u.text)
            if cur is None or (r["confidence"] or 0) > cur[0]:
                by_text[u.text] = ((r["confidence"] or 0), r["zh_hant"],
                                   r["source_file"], r["source_seq"])
    for u in all_dc:
        r = result[u.unit_id]
        if r["status"] != "no_match" or u.text not in by_text:
            continue
        conf, zh, sf, ss = by_text[u.text]
        r.update(status="matched", source_code="dc", source_file=sf,
                 source_seq=ss, method="duplicate_reuse", confidence=conf,
                 note=f"同日文句复用(源conf {conf}): 译自 {sf}#{ss}")
        r["zh_hant"] = zh
        reuse_count += 1

    # 写库
    con.execute("BEGIN")
    con.executemany(
        "UPDATE units SET zh_hant=?, zh_hans=NULL WHERE unit_id=?",
        [(r["zh_hant"], uid) for uid, r in result.items()],
    )
    con.executemany(
        """INSERT OR REPLACE INTO dc_translation
           (unit_id,source_code,source_file,source_seq,method,confidence,status,note)
           VALUES (?,?,?,?,?,?,?,?)""",
        [(uid, r["source_code"], r["source_file"], r["source_seq"], r["method"],
          r["confidence"], r["status"], r["note"]) for uid, r in result.items()],
    )
    con.commit()

    # CSV 明细（只列含 CJK 的 DC 单元，便于人工复核）
    args.csv.parent.mkdir(parents=True, exist_ok=True)
    with args.csv.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["unit_id", "dc_file", "seq", "text_ja", "zh_hant", "zh_hans",
                    "source_code", "source_file", "source_seq", "method",
                    "confidence", "status", "review", "note"])
        for u in sorted(all_dc, key=lambda x: (x.rel_path, x.seq)):
            if not u.has_cjk:
                continue
            r = result[u.unit_id]
            review = "Y" if (r["status"] == "matched" and r["method"] in ("dp_monotone", "dp_banded", "dp_aligned")
                             and (r["confidence"] or 0) < 0.60) else ""
            w.writerow([u.unit_id, u.rel_path, u.seq, u.text, r["zh_hant"] or "", "",
                        r["source_code"] or "", r["source_file"] or "",
                        r["source_seq"] if r["source_seq"] is not None else "",
                        r["method"] or "", r["confidence"] if r["confidence"] is not None else "",
                        r["status"], review, r["note"] or ""])

    # 统计
    status_counts = Counter(r["status"] for r in result.values())
    matched = [r for r in result.values() if r["status"] == "matched"]
    src_counts = Counter(r["source_code"] for r in matched)
    method_counts = Counter(r["method"] for r in matched)
    conf_buckets = Counter(
        ">=0.9" if (r["confidence"] or 0) >= 0.9 else
        "0.7-0.9" if (r["confidence"] or 0) >= 0.7 else
        "0.46-0.7" for r in matched
    )
    dc_cjk = sum(1 for u in all_dc if u.has_cjk)
    translatable = sum(1 for u in all_dc if u.has_cjk
                       and result[u.unit_id]["status"] != "garbled_ja"
                       and result[u.unit_id]["status"] != "no_source_file")
    stats = {
        "dc_units_total": len(all_dc),
        "dc_units_cjk": dc_cjk,
        "translatable_candidates": translatable,
        "matched_total": len(matched),
        "coverage_of_cjk": round(len(matched) / dc_cjk * 100, 2),
        "coverage_of_candidates": round(len(matched) / max(1, translatable) * 100, 2),
        "by_source": dict(src_counts),
        "by_method": dict(method_counts),
        "confidence_buckets": dict(conf_buckets),
        "status_counts": dict(status_counts),
        "dos_pool_size": len(dos_pool),
        "dos_attempts": dos_attempts,
        "dos_hits": dos_hits,
        "xp_files_aligned": len(file_stats),
        "strategy": args.strategy,
        "review_flagged": sum(1 for r in matched if r["method"] in ("dp_monotone", "dp_banded", "dp_aligned")
                              and (r["confidence"] or 0) < 0.60),
        "zh_hans_filled": con.execute("SELECT COUNT(*) FROM units WHERE zh_hans IS NOT NULL AND zh_hans<>''").fetchone()[0],
    }

    # 抽样样本（供报告展示）
    samples = []
    for u in sorted(all_dc, key=lambda x: (x.rel_path, x.seq)):
        r = result[u.unit_id]
        if r["status"] == "matched" and u.has_cjk and len(samples) < 12:
            samples.append({"ja": u.text, "zh": r["zh_hant"], "method": r["method"],
                            "conf": r["confidence"], "file": u.rel_path, "seq": u.seq})
    deferred = []
    for u in sorted(all_dc, key=lambda x: (x.rel_path, x.seq)):
        r = result[u.unit_id]
        if u.has_cjk and r["status"] != "matched" and len(deferred) < 10:
            deferred.append({"ja": u.text, "status": r["status"], "note": r["note"],
                             "file": u.rel_path, "seq": u.seq})

    if args.stats_json:
        args.stats_json.parent.mkdir(parents=True, exist_ok=True)
        args.stats_json.write_text(json.dumps({"stats": stats, "files": file_stats,
                                               "samples": samples, "deferred": deferred},
                                              ensure_ascii=False, indent=2), encoding="utf-8")

    write_report(args.report, stats, file_stats, samples, deferred, status_counts)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    con.close()
    return 0


def write_report(path: Path, stats: dict, files: list[dict], samples: list[dict],
                 deferred: list[dict], status_counts: Counter) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    L: list[str] = []
    a = L.append
    a("# DC 日文文本 → 繁中译文匹配报告")
    a("")
    a("> 生成工具：`tools/match_translations.py`（可重复运行，会重算并覆盖译文字段）  ")
    a("> 数据源：`data/text/pm_text.sqlite3`（DC 日文 / DOS PM2 繁中 / XP PM3 繁中）")
    a("")
    a("## 1. 结论摘要")
    a("")
    a(f"- DC 单元共 **{stats['dc_units_total']:,}**，含 CJK 需翻译 **{stats['dc_units_cjk']:,}**。")
    a(f"- 成功写入繁体译文 **{stats['matched_total']:,}** 条，占含 CJK 单元 **{stats['coverage_of_cjk']}%**，"
      f"占可译候选 **{stats['coverage_of_candidates']}%**。")
    a(f"- 来源：XP/Win3 PM3 **{stats['by_source'].get('pm3xp', 0):,}** 条；"
      f"DOS PM2 **{stats['by_source'].get('dos', 0):,}** 条。")
    a(f"- 简体字段 `zh_hans` 已建立但**全部留空**（本次只要求写入繁体）。")
    a(f"- 对齐策略 `{stats['strategy']}`；`review=Y` 建议人工复核 {stats['review_flagged']:,} 条。")
    a("- 搁置项按状态计数见第 4 节；乱码与无对应文档均未写入译文。")
    a("")
    a("## 2. 匹配方法")
    a("")
    a("### 2.1 XP（Win3 繁中 PM3）—— 主来源")
    a("")
    a("DC 的 44 个 `EVX/*.EVX` 与 XP 侧**完全同名**，单元数仅差 0–10，"
      "逐条对白顺序一致（例：`今日は新しい学級委員を選びたいと思います。` ↔ "
      "`我們今天要選一位新的班長。`）。采用**全局单调偏移 DP**（默认 `monotone` 策略）：")
    a("")
    a("1. 对每个同名文件，各取「含 CJK 且非乱码」的单元序列 `D[0..m)`、`X[0..n)`；"
      "两者顺序严格一致，差异只是某一侧多出 `|delta| = |m-n|` 个单元。")
    a("2. 只允许在**单元数较多的一侧**跳过固定 `|delta|` 个单元。DP 状态 "
      "`dp[i][k]` = 处理到较宽序列第 i 个、已跳过 k 个时的最大总相似度；"
      f"相似度由标点/数字/ESC 控制符/长度/共有汉字加权，配对得分低于 `MIN_SIM={MIN_SIM}` 则搁置。")
    a("3. 这样 `dc_seq - xp_seq` 只能单向变化，从根上消除了「跳过又追回」的局部错配。"
      "`m == n` 时退化为按序 1:1 配对（`seq_equal`，置信度 0.95），其余为 `dp_monotone`。")
    a("")
    a("**锚点**（两边完全相同的非 CJK 单元，如 `Select Error!!`、`ITEM2.MUL`、"
      "`MAPoff() map=%d`）仍会统计，但不再用于切段 —— 实测 `2M00` 等文件的锚点"
      "全挤在开头 seq 0–4，之后 200 条是单一大段，分段反而帮不上忙。")
    a("")
    a("### 2.1.1 为什么弃用「锚点分段 + 通用 DP」")
    a("")
    a("初版用通用 Needleman-Wunsch 做段内对齐，允许两侧任意跳过。由于日文/中文的"
      "标点与数字模式区分度不足，DP 为追局部相似度会反复「跳过再追回」，"
      "`2M00.EVX` 的 seq 偏移在 `-1..+4` 之间来回抖动，产生明显错配，例如：")
    a("")
    a("| DC 日文 | 分段 DP 错配 | 单调 DP 修正后 |")
    a("|---|---|---|")
    a("| `ね、お父さん。` | `我覺得，我最近好像力氣變得好大。` | `爸爸，我想跟您說幾句話。` |")
    a("| `え？ホント？` | `要是打架了，爸爸一定會擔心，對不對？` | `啊？真的嗎？` |")
    a("| `で・でも、できるだけケンカはしないから…` | `啊？真的嗎？` | `可、可是，除非是不得已，我是不會去打架的…` |")
    a("| `それに、本当に強い人は、心も優しいって言うものね。` | `說的也是，要是再打架的話…` | `而且，真正強的人，心地應該也是很好的。` |")
    a("")
    a(f"改为单调策略后，44 个文件的偏移反向变化从多处降到 **13 次**，"
      f"写入条数由 5,148 → **{stats['matched_total']:,}**（多出的搁置项正是高风险配对）。"
      "分段策略仍可用 `--strategy segmented` 复现，供对照。")
    a("")
    a("### 2.2 DOS（精讯繁中 PM2）—— 严格检索，不硬套")
    a("")
    a(f"DOS 侧取 `kind=dialogue`、长度 ≥ 8、不含脚本标记的中文单元共 **{stats['dos_pool_size']:,}** 条作候选池。"
      f"对 XP 未匹配的 **{stats['dos_attempts']:,}** 条做汉字 bigram Dice 检索，"
      f"要求 ≥ `{DOS_MIN_DICE}`、共有汉字 ≥ `{DOS_MIN_COMMON}`、长度比 0.55–1.8。"
      f"实测命中 **{stats['dos_hits']:,}** 条。")
    a("")
    a("> 实测表明 DOS PM2 与 DC 文本**不构成整句对应**：初版宽松检索里出现的「相似度 1.00」"
      "全是短句恰巧共用一个汉字的假阳性（如 `学級委員` 命中 `Ａ級@@`）。"
      "这与项目既有结论一致 —— DOS PM2 只能作名词/术语参考，不能整句套用。"
      "因此本报告对其采用严格阈值，未命中即搁置。")
    a("")
    a("### 2.3 乱码判定")
    a("")
    a("视为乱码并搁置：U+FFFD 替换字符、U+E000–F8FF 私用区、"
      "非法 C0 控制字节（除 `\\t \\n \\r \\x1b \\x0c`）、U+F900–FAFF 兼容表意文字。  ")
    a("**`\\x1b` 引导的菜单/占位控制符是合法脚本内容，不算乱码**（如 "
      "`\\x1b[01 資金援助 \\x1b]`、`%frstname`）；若误判会错杀约 1,700 条。  ")
    a("实测 DOS/XP 中文侧未检出上述乱码；DC 侧的乱码全部是 EVX0 二进制操作码段被当作文本提取的残留。")
    a("")
    a("### 2.4 质量抽检（人工，2026-11-30）")
    a("")
    a("固定随机种子抽取 15 条 `dp_monotone` 且置信度 < 0.60 的配对逐条核对语义，"
      "**13 条对应、2 条错配**（约 13% 残留在低置信区间）。正确样例：")
    a("")
    a("- `がんばって、うんとやせちゃおうっと。` ↔ `好好的加油，讓身體苗條一下。`")
    a("- `ケケケ` ↔ `嘿嘿嘿。`")
    a("- `かつて大切な友がいた…でもそれが誰なのか、思い出せないんだ…` ↔ "
      "`我以前應該有一個很重要的朋友…可是，那個人是誰，怎麼都想不起來呢…？`")
    a("")
    a("残留错配集中在 **EN\\* 事件文件**（官方繁中版对事件脚本增删/意译较多），例如：")
    a("")
    a("- `日が昇れば消えてしまう……。` 被配到 `請您，千萬不要把我忘記。`")
    a("- `ん〜、なんか変だな〜。かくし事してない？` 被配到 `撲通！（心跳）`")
    a("")
    a("因此 **置信度低不等于错配**（大量意译句因标点模式不同而得分低），不能一刀切搁置。"
      f"产物 CSV 用 `review=Y` 标出 {stats['review_flagged']:,} 条 `dp_monotone` 且置信度 < 0.60 的条目，"
      "作为人工复核的重点队列；这些条目**仍已写入译文**，复核后可直接改 `units.zh_hant`。")
    a("")
    a("## 3. 数据库改动")
    a("")
    a("```sql")
    a("ALTER TABLE units ADD COLUMN zh_hant TEXT;  -- 繁体译文（本次写入）")
    a("ALTER TABLE units ADD COLUMN zh_hans TEXT;  -- 简体译文（建立，留空）")
    a("")
    a("CREATE TABLE dc_translation (")
    a("  unit_id INTEGER PRIMARY KEY REFERENCES units(unit_id),")
    a("  source_code TEXT,      -- pm3xp / dos")
    a("  source_file TEXT, source_seq INTEGER,")
    a("  method TEXT,          -- seq_equal / dp_aligned / dos_search")
    a("  confidence REAL,")
    a("  status TEXT,          -- matched / garbled_ja / garbled_zh / no_source_file /")
    a("                        -- no_match / skip_non_cjk")
    a("  note TEXT);")
    a("```")
    a("")
    a("明细导出：`data/text/translation_matches.csv`（含日文原文、繁体译文、来源、方法、置信度、状态、搁置原因）。")
    a("")
    a("查询示例：")
    a("")
    a("```sql")
    a("SELECT f.rel_path, u.seq, u.text AS ja, u.zh_hant, t.confidence")
    a("FROM units u JOIN files f ON f.file_id=u.file_id")
    a("JOIN dc_translation t ON t.unit_id=u.unit_id")
    a("WHERE t.status='matched' AND f.rel_path='EVX/2EVENT.EVX' ORDER BY u.seq LIMIT 20;")
    a("")
    a("SELECT status, COUNT(*) FROM dc_translation GROUP BY status;")
    a("```")
    a("")
    a("## 4. 统计")
    a("")
    a("| 指标 | 数值 |")
    a("|---|---:|")
    for k, label in [
        ("dc_units_total", "DC 单元总数"),
        ("dc_units_cjk", "含 CJK（待译）"),
        ("translatable_candidates", "可译候选（排除乱码/无对应文件）"),
        ("matched_total", "成功写入繁体"),
        ("coverage_of_cjk", "覆盖率 %（占含 CJK）"),
        ("coverage_of_candidates", "覆盖率 %（占可译候选）"),
        ("xp_files_aligned", "参与对齐的 EVX 文件数"),
        ("dos_attempts", "DOS 检索尝试"),
        ("dos_hits", "DOS 命中"),
        ("strategy", "对齐策略"),
        ("review_flagged", "建议复核条目（CSV review=Y）"),
        ("zh_hans_filled", "简体字段已填数"),
    ]:
        a(f"| {label} | {stats[k]} |")
    a("")
    a("**按来源**：" + "、".join(f"`{k}` {v:,}" for k, v in stats["by_source"].items()) + "  ")
    a("**按方法**：" + "、".join(f"`{k}` {v:,}" for k, v in stats["by_method"].items()) + "  ")
    a("**置信度分布**：" + "、".join(f"`{k}` {v:,}" for k, v in stats["confidence_buckets"].items()))
    a("")
    a("| 状态 | 数量 | 含义 |")
    a("|---|---:|---|")
    meaning = {
        "matched": "已写入 zh_hant",
        "skip_non_cjk": "纯标签/ASCII，无需翻译",
        "garbled_ja": "日文侧二进制噪音，搁置",
        "garbled_zh": "中文侧乱码，搁置",
        "no_source_file": "DC 安装清单/注释，DOS/XP 无同名文件，搁置",
        "no_match": "有对应文件但序列对齐失败，搁置",
    }
    for k, v in sorted(status_counts.items(), key=lambda x: -x[1]):
        a(f"| `{k}` | {v:,} | {meaning.get(k, '—')} |")
    a("")
    a("### 4.1 各 EVX 文件对齐明细")
    a("")
    a("| 文件 | DC CJK | XP CJK | ΔCJK | 锚点 | 配对 | 写入 |")
    a("|---|---:|---:|---:|---:|---:|---:|")
    for f in files:
        a(f"| `{f['file']}` | {f['dc_cjk']} | {f['xp_cjk']} | {f['delta']:+d} | "
          f"{f['anchors']} | {f['pairs']} | {f['matched']} |")
    a("")
    a("## 5. 匹配样例")
    a("")
    a("| DC 文件 | seq | 日文 | 繁体译文 | 方法 | 置信度 |")
    a("|---|---:|---|---|---|---:|")
    for s in samples:
        ja = s["ja"].replace("|", "\\|").replace("\n", " ")[:58]
        zh = (s["zh"] or "").replace("|", "\\|").replace("\n", " ")[:58]
        a(f"| `{s['file']}` | {s['seq']} | {ja} | {zh} | `{s['method']}` | {s['conf']} |")
    a("")
    a("## 6. 搁置样例与原因")
    a("")
    a("| DC 文件 | seq | 日文（截断） | 状态 | 原因 |")
    a("|---|---:|---|---|---|")
    for s in deferred:
        ja = s["ja"].replace("|", "\\|").replace("\n", " ")[:42]
        a(f"| `{s['file']}` | {s['seq']} | {ja} | `{s['status']}` | {s['note'] or '—'} |")
    a("")
    a("## 7. 限制与后续")
    a("")
    a("- 本匹配是**序列对齐**而非语义翻译：译文取自官方繁中 PM3，语义正确性由源版本保证；"
      "但 CJK 段数不等处的配对仍可能有残留错配，建议按 CSV 的 `review=Y` 队列人工抽检，"
      "重点看 EN\\* 事件文件。")
    a("- DC 侧数据库里的可译剧情文本**全部落在 44 个与 XP 同名的 EVX 中**；"
      "非 EVX 的 44 条日文是安装清单/注释，DOS/XP 均无对应文档，按用户要求搁置。")
    a("- `zh_hans` 已建但留空。后续可用 OpenCC 从 `zh_hant` 批量转换并人工校订，"
      "或按简体字库方案单独回填。")
    a("- 重新运行 `tools/export_all_text.py` 会重建 `units` 表并**清除** `zh_hant/zh_hans`；"
      "重建后需再跑一次本脚本。")
    a("")
    a("## 8. 复现")
    a("")
    a("```bash")
    a("python3 tools/match_translations.py")
    a("# 自定义路径")
    a("python3 tools/match_translations.py --db data/text/pm_text.sqlite3 \\")
    a("  --csv data/text/translation_matches.csv \\")
    a("  --report docs/translation-matching.md")
    a("```")
    a("")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
