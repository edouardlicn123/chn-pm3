#!/usr/bin/env python3
"""借字码位一致性验证：镜像中已填段的字节 vs 按当前分配表重编码结果。

用途（同代性验证）：分配表演进后（新增借字/迁移码位），验证镜像里历史已填段
是否与当前分配表同一代——若大量不一致，说明镜像里的字体/EVX/TALK 补丁是旧
分配代构建的，必须同代重建后才能继续写入，否则会出现"显示错字"。

方法：从镜像 Track5 解压隐藏区各容器段，与 DB 中 applied 段的 zh_hant 逐条
重编码（SjisEncoder + PUNCT 归一）+ 尾部空格补齐，逐字节比对。

用法（在项目根目录执行，或用 --root 指定）：
    python3 tools/audit/borrow_code_consistency.py                # 默认繁体镜像
    python3 tools/audit/borrow_code_consistency.py --limit 40
    python3 tools/audit/borrow_code_consistency.py --disc out/pm3-hans/... --lang-hans
"""
import argparse
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from patch_hidden_fill import read_region, decompress, PUNCT  # noqa: E402
from patch_evx_text import SjisEncoder  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=ROOT, help="项目根目录")
    ap.add_argument("--disc", type=Path, default=None,
                    help="Track5 镜像路径（默认 out/pm3-hant-ui-dev/c-ui-labels/*Track 5*.bin）")
    ap.add_argument("--db", type=Path, default=None, help="文本 DB（默认 data/text/pm_text.sqlite3）")
    ap.add_argument("--alloc", type=Path, default=None, help="分配表 CSV（默认 data/text/slot_allocation.csv）")
    ap.add_argument("--font", type=Path, default=None, help="参考字库目录（默认 reference/dc-game-extracted/FONT）")
    ap.add_argument("--limit", type=int, default=40, help="抽验段数上限（默认 40，0=全部 applied 段）")
    args = ap.parse_args()

    root = args.root
    disc = args.disc or next((root / "out/pm3-hant-ui-dev/c-ui-labels").glob("*Track 5*.bin"))
    db = args.db or root / "data/text/pm_text.sqlite3"
    alloc = args.alloc or root / "data/text/slot_allocation.csv"
    font = args.font or root / "reference/dc-game-extracted/FONT"

    reg = read_region(disc)
    hits = [m.start() for m in re.finditer(b"ABP_", reg)]
    con = sqlite3.connect(db)

    limit_sql = f"LIMIT {args.limit}" if args.limit else ""
    rows = con.execute(
        "SELECT container_idx, kept_idx, raw_idx, zh_hant FROM hidden_seg_map "
        f"WHERE applied = 1 {limit_sql}"
    ).fetchall()

    enc = SjisEncoder(alloc, font)
    ok = bad = 0
    for ci, ki, ri, zh in rows:
        if ri is None or not zh:
            continue
        h = hits[ci]
        nh = hits[ci + 1] if ci + 1 < len(hits) else len(reg)
        chunk = bytes(reg[h:nh])
        raw = decompress(chunk, 0x18, 2, 0, expected=int.from_bytes(chunk[4:6], "little"))
        seg = raw.split(b"\x00")[ri]
        z = zh
        for k, v in PUNCT.items():
            z = z.replace(k, v)
        enc.unk.clear()
        try:
            zb = enc.encode(z)
        except Exception as e:
            print(f"#{ci}.{ki} 编码失败 {e} zh={zh[:20]!r}")
            bad += 1
            continue
        zb = zb + b" " * (len(seg) - len(zb)) if len(zb) <= len(seg) else zb
        if zb == seg:
            ok += 1
        else:
            bad += 1
            print(f"不一致 #{ci}.{ki}: zh={zh[:20]!r}")
            print(f"  镜像: {seg[:24].hex()}")
            print(f"  重编: {zb[:24].hex()}")

    print(f"逐字节一致 {ok} / 不一致 {bad}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
