#!/usr/bin/env python3
"""离线自检已填入的隐藏区译文（applied=1）。

对每段做机器可判定的四条一致性检查：
  1. 控制码序列（位置/换行/颜色等）必须与日文段完全一致
  2. 可变占位符 token（%xxx、#nn、\\x1b…）集合必须一致
  3. 数字串必须一致（金额/年龄/坐标；全角归一；
     单个数字允许写成中文数字，如「４科」→「四科」，记 digit-cjk-numeral 非硬失败）
  4. 日文汉字（jp2t 归一后）与译文汉字不能零重叠（纯 ASCII 段除外）

输出 work/hidden-align/verify/ 下 checklist.csv（含 flag）与 summary。
用法：
  python tools/audit/verify_applied_segments.py [--disc 镜像Track5] [--db DB]
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from align_hidden_containers import (  # noqa: E402
    load_alloc, load_dc_containers, ctrl_seqs,
)
from extract_dc_evx import decompress  # noqa: E402

CJK = re.compile(r"[\u4e00-\u9fff]")
KANA = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
TOKEN = re.compile(r"%[a-z0-9_]+|#[0-9]+")
ESC = re.compile(r"\x1b\[?[0-9A-Za-z/;]*[A-Za-z\]]?")
CN_DIGIT = {
    "〇": "0", "零": "0", "一": "1", "二": "2", "兩": "2", "两": "2",
    "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9",
}


def digits(t: str) -> list[str]:
    return re.findall(r"\d+", unicodedata.normalize("NFKC", t))


def cjk_numerals_explain(missing: Counter, extra: Counter, zh: str) -> bool:
    if extra:
        return False
    for k in missing.elements():
        if not (k.isascii() and k.isdigit() and len(k) == 1):
            return False
        chars = [c for c, d in CN_DIGIT.items() if d == k]
        if not any(c in zh for c in chars):
            return False
    return True



def jp2t_map() -> dict:
    p = ROOT / "data/text/jp2t_chars.json"
    return json.load(open(p, encoding="utf-8")) if p.exists() else {}


def norm_jp(t: str, m: dict) -> str:
    return "".join(m.get(c, c) for c in t)


def strip_ctrl(t: str) -> str:
    t = ESC.sub("", t)
    # 去掉裸控制前缀（0x01~0x1f）
    return "".join(ch for ch in t if ord(ch) >= 0x20 or ch in "\n")


def audit(seg_ja: bytes, text_ja: str, zh: str, m: dict) -> tuple[list[str], dict]:
    flags: list[str] = []
    detail: dict = {}

    # 1) 控制码（\x1b 转义 + 裸控制字节）
    sja = seg_ja.decode("cp932", "replace")
    cja = ctrl_sig(sja)
    czh = ctrl_sig(zh)
    if cja != czh:
        flags.append("ctrl-mismatch")
        detail["ctrl_ja"] = cja[:120]
        detail["ctrl_zh"] = czh[:120]

    # 2) 可变 token
    tja = set(TOKEN.findall(text_ja)) | set(re.findall(r"\x1b\[?[0-9]+[A-Za-z/][0-9A-Za-z/;,]*", text_ja))
    tzh = set(TOKEN.findall(zh)) | set(re.findall(r"\x1b\[?[0-9]+[A-Za-z/][0-9A-Za-z/;,]*", zh))
    if tja != tzh:
        flags.append("token-mismatch")
        detail["tok_ja"] = sorted(tja)
        detail["tok_zh"] = sorted(tzh)

    # 3) 数字
    nja = digits(strip_ctrl_keep(text_ja))
    nzh = digits(strip_ctrl_keep(zh))
    if nja != nzh:
        if cjk_numerals_explain(Counter(nja) - Counter(nzh), Counter(nzh) - Counter(nja), zh):
            flags.append("digit-cjk-numeral")
        else:
            flags.append("digit-mismatch")
        detail["num_ja"] = nja
        detail["num_zh"] = nzh

    # 4) 汉字重叠
    a = set(CJK.findall(norm_jp(strip_ctrl_keep(text_ja), m)))
    b = set(CJK.findall(zh))
    if a:
        if not b:
            flags.append("zh-no-cjk")
        elif not (a & b):
            flags.append("zero-overlap")
            detail["han_ja"] = "".join(sorted(a))[:40]
            detail["han_zh"] = "".join(sorted(b))[:40]

    # 长度比
    if len(a) or len(b):
        ratio = len(b) / max(len(a), 1)
        detail["len_ratio"] = round(ratio, 2)
        if ratio < 0.34 or ratio > 3.0:
            flags.append("len-outlier")

    return flags, detail


def strip_ctrl_keep(t: str) -> str:
    """保留转义序列，去掉裸控制字节，供 token/数字比对。"""
    return "".join(ch for ch in t if ord(ch) >= 0x20 or ch == "\t")


def esc_sig(s: str) -> str:
    """按 ctrl_seqs 的解析规则，从字符串里提取 \x1b 转义序列签名。"""
    out = []
    i, n = 0, len(s)
    while i < n:
        if s[i] == "\x1b":
            j = i + 1
            if j < n and s[j] == "%":
                j += 1
                # 宏名仅 ASCII；全角字符是文本，不能吞进签名（与 patch_hidden_fill 字节语义一致）
                while j < n and ((s[j].isascii() and s[j].isalnum()) or s[j] == "_"):
                    j += 1
                out.append(s[i:j]); i = j; continue
            while j < n and not (0x40 <= ord(s[j]) <= 0x7E):
                j += 1
            if j < n:
                out.append(s[i:j + 1]); i = j + 1
            else:
                break
        else:
            i += 1
    return "".join(out)


def ctrl_sig(s: str) -> str:
    """控制码指纹：ESC 转义原样 + 裸控制字节写成 <XX>。"""
    out = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch == "\x1b":
            j = i + 1
            if j < n and s[j] == "%":
                j += 1
                # 宏名仅 ASCII；全角字符是文本，不能吞进签名（与 patch_hidden_fill 字节语义一致）
                while j < n and ((s[j].isascii() and s[j].isalnum()) or s[j] == "_"):
                    j += 1
                out.append(s[i:j]); i = j; continue
            if j < n and s[j] == "#":
                # \x1b#NN\x1b# 装饰标记：ESC# + 至多两位十六进制
                j += 1
                k = 0
                while j < n and k < 2 and s[j] in "0123456789abcdefABCDEF":
                    j += 1; k += 1
                out.append(s[i:j]); i = j; continue
            if j < n:
                j += 1  # ESC 命令字母
                while j < n and s[j] in "0123456789,;.-":
                    j += 1
                out.append(s[i:j]); i = j; continue
            break
        if ord(ch) < 0x20:
            out.append("<%02X>" % ord(ch))
        i += 1
    return "".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--disc", default=str(ROOT / "out/pm3-hant-ui-dev/c-ui-labels/Princess Maker Collection (Japan) (Track 5).bin"))
    ap.add_argument("--db", default=str(ROOT / "data/text/pm_text.sqlite3"))
    ap.add_argument("--out", default=str(ROOT / "work/hidden-align/verify"))
    args = ap.parse_args()

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    alloc = load_alloc(ROOT / "data/text/slot_allocation.csv")
    conts = {c["idx"]: c for c in load_dc_containers(Path(args.disc), alloc)}
    m = jp2t_map()

    con = sqlite3.connect(args.db)
    rows = con.execute(
        """
        SELECT m.container_idx, m.kept_idx, m.raw_idx, m.status, m.score,
               m.ja_text, m.zh_hant, hf.xp_file
        FROM hidden_seg_map m JOIN hidden_files hf ON hf.container_idx = m.container_idx
        WHERE m.applied = 1
        ORDER BY m.container_idx, m.kept_idx
        """
    ).fetchall()

    recs = []
    cnt = Counter()
    for ci, ki, ri, st, sc, ja, zh, xp in rows:
        c = conts.get(ci)
        if not c or ri >= len(c["segs"]):
            flags, det = ["seg-missing"], {}
        else:
            flags, det = audit(c["segs"][ri], ja, zh, m)
        # 关键优先级：控制码/占位符/数字错 = 硬失败
        hard = [f for f in flags if f in ("ctrl-mismatch", "token-mismatch", "digit-mismatch", "seg-missing")]
        soft = [f for f in flags if f not in hard]
        verdict = "FAIL" if hard else ("WARN" if soft else "OK")
        cnt[verdict] += 1
        for f in flags:
            cnt[f] += 1
        recs.append({
            "container_idx": ci, "xp_file": xp, "kept_idx": ki, "raw_idx": ri,
            "status": st, "score": sc, "verdict": verdict,
            "flags": "|".join(flags), "ja_text": ja, "zh_hant": zh,
            **{k: (v if not isinstance(v, list) else " ".join(map(str, v))) for k, v in det.items()},
        })

    cols = ["container_idx", "xp_file", "kept_idx", "raw_idx", "status", "score",
            "verdict", "flags", "ja_text", "zh_hant"]
    extra = sorted({k for r in recs for k in r} - set(cols))
    with open(outdir / "checklist.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols + extra)
        w.writeheader()
        for r in recs:
            w.writerow(r)

    print(f"段数 {len(recs)}")
    for k in ("OK", "WARN", "FAIL"):
        print(f"  {k}: {cnt[k]}")
    print("flags:", {k: v for k, v in cnt.items() if k not in ("OK", "WARN", "FAIL")})
    print("→", outdir / "checklist.csv")
    return 1 if cnt["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
