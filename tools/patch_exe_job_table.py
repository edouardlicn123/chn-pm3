#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PM3.EXE P0 文本表等长回填（DC ← XP 官方繁中）。

覆盖：职业名/说明、事件说明、取消原因、格式串、访客职业、菜单标签、商品第 25 槽。
词表 data/text/exe_job_table.json 记录 DC 起点/槽跨、原日文与繁中译文；
写入时仅替换槽内字节（文本 + NUL + 零填充），不改后续字符串起点。
门禁：槽容量、ESC 控制码、换行数、%s 数、职业指针表 29 对、槽外泄漏；
写前备份、写后回读逐字节校验。

用法::
  python3 tools/patch_exe_job_table.py                 # dry-run
  python3 tools/patch_exe_job_table.py --write
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import struct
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
DEFAULT_TABLE = ROOT / "data/text/exe_job_table.json"
DEFAULT_ALLOC = ROOT / "data/text/alloc_zht.csv"
DEFAULT_FONT = ROOT / "reference/dc-game-extracted/FONT"
DEFAULT_REPORT = ROOT / "work/dbg/exe-jobtable-report.json"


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


def read_cstr(buf: bytes, off: int) -> bytes:
    end = buf.find(b"\x00", off)
    if end < 0:
        raise SystemExit(f"0x{off:x} 后无 NUL，偏移表已损坏")
    return buf[off:end]


def verify_pointer_table(buf: bytes, job_offsets: set[int], table: int,
                         delta: int, records: int) -> list[str]:
    pointed: set[int] = set()
    for i in range(records):
        name, desc, _flags, _id = struct.unpack_from("<IIII", buf, table + 16 * i)
        for v in (name, desc):
            if v >= delta and v - delta in job_offsets:
                pointed.add(v - delta)
    missing = sorted(job_offsets - pointed)
    return [f"职业指针缺失 {len(missing)} 个：{', '.join(f'0x{o:x}' for o in missing[:5])}"] if missing else []


def main() -> int:
    ap = argparse.ArgumentParser(description="PM3.EXE P0 文本表等长回填")
    ap.add_argument("--disc-dir", default=str(DEFAULT_DISC_DIR))
    ap.add_argument("--table", default=str(DEFAULT_TABLE))
    ap.add_argument("--allocation", default=str(DEFAULT_ALLOC))
    ap.add_argument("--font-dir", default=str(DEFAULT_FONT))
    ap.add_argument("--report", default=str(DEFAULT_REPORT))
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    spec = json.loads(Path(args.table).read_text(encoding="utf-8"))
    entries = spec["entries"]
    enc = SjisEncoder(Path(args.allocation), Path(args.font_dir))

    lba = size = None
    for r in csv.DictReader(open(MANIFEST, encoding="utf-8-sig")):
        if r["type"] == "FILE" and r["path"] == "PM3.EXE":
            lba, size = int(r["lba"]), int(r["size"])
    if lba is None:
        raise SystemExit("manifest 中缺少 PM3.EXE")

    disc = Path(args.disc_dir) / TRACK5_NAME
    with disc.open("rb") as f:
        cur = bytearray(readext(f, lba, size))

    rows, fails = [], []
    new = bytearray(cur)
    job_offsets = {int(e["dc"], 16) for e in entries if e["kind"] in ("job_name", "job_desc")}
    fails += verify_pointer_table(cur, job_offsets,
                                  int(spec["pointer_table"], 16),
                                  int(spec["pointer_delta"], 16),
                                  int(spec.get("pointer_records", 30)))

    for e in entries:
        off, span = int(e["dc"], 16), int(e["span"])
        ja_b = e["ja"].encode("cp932")
        zb = enc.encode(e["zh"])
        cap = span - 1
        status = "pending"
        problems = []
        if len(zb) > cap:
            problems.append(f"译文 {len(zb)}B > 槽容量 {cap}B")
        if ctrl_sig(zb) != ctrl_sig(ja_b):
            problems.append(f"ESC 控制码不一致 {ctrl_sig(ja_b)!r}->{ctrl_sig(zb)!r}")
        if zb.count(b"\x0a") != ja_b.count(b"\x0a"):
            problems.append("0x0A 换行数不一致")
        if zb.count(b"%s") != ja_b.count(b"%s"):
            problems.append("%s 占位符数不一致")

        got = read_cstr(cur, off)
        if got == zb:
            status = "applied"
        elif got != ja_b:
            problems.append(f"槽内既非原日文也非译文（{len(got)}B，首字节 {got[:8]!r}）")

        if not problems:
            allowed = (off, off + span)
            # 回填：文本 + NUL + 零填充；不移动后续字符串起点
            blob = zb + b"\x00" * (span - len(zb))
            old = bytes(new[off:off + span])
            new[off:off + span] = blob
            for i in range(span):
                if old[i] != blob[i] and not (allowed[0] <= off + i < allowed[1]):
                    problems.append("槽外写入")

        if problems:
            fails += [f"0x{off:x} {e['kind']}: {p}" for p in problems]
        rows.append({
            "dc": e["dc"], "kind": e["kind"], "span": span, "cap": cap,
            "status": status, "origin": e["origin"],
            "ja": e["ja"], "zh": e["zh"],
            "ja_len": len(ja_b), "zh_len": len(zb), "pad_zero": span - len(zb),
        })

    changed = [i for i in range(len(cur)) if cur[i] != new[i]]
    allowed = set()
    for e in entries:
        off, span = int(e["dc"], 16), int(e["span"])
        allowed.update(range(off, off + span))
    leak = [i for i in changed if i not in allowed]
    if leak:
        fails.append(f"槽外字节变化 {len(leak)} 个，首个 0x{leak[0]:x}")

    pending = sum(r["status"] == "pending" for r in rows)
    applied = sum(r["status"] == "applied" for r in rows)
    for r in rows:
        print(f"  {r['dc']} {r['kind']:11s} {r['status']:7s} {r['ja_len']:2d}B->{r['zh_len']:2d}B "
              f"cap{r['cap']:2d} {r['origin']:14s} {r['zh']}")
    print(f"词条 {len(rows)}：待写 {pending}，已写 {applied}，变化字节 {len(changed)}，槽外泄漏 {len(leak)}")
    for f_ in fails:
        print("[FAIL]", f_)

    report = {"disc": str(disc), "pm3_lba": lba, "pm3_size": size,
              "pending": pending, "applied": applied,
              "changed_bytes": len(changed), "rows": rows, "fails": fails}
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if fails:
        print("→ 未写盘（存在硬失败）")
        return 1
    if not args.write:
        print("(dry-run，加 --write 落盘)")
        return 0
    if pending == 0:
        print("全部词条已是目标状态，无需写盘")
        return 0

    stamp = time.strftime("%Y%m%d-%H%M%S")
    bak = ROOT / "work/dbg" / f"Track5-before-jobtable-{stamp}.bin"
    exe_bak = ROOT / "work/dbg" / f"PM3-before-jobtable-{stamp}.exe"
    shutil.copy2(disc, bak)
    exe_bak.write_bytes(cur)
    with disc.open("r+b") as f:
        writeext(f, lba, bytes(new))
        f.flush()
        os.fsync(f.fileno())
        back = readext(f, lba, size)
    if back != bytes(new):
        raise SystemExit("回读校验失败")

    # 回读二次门禁
    for e in entries:
        off, span = int(e["dc"], 16), int(e["span"])
        got = read_cstr(back, off)
        want = enc.encode(e["zh"])
        if got != want:
            raise SystemExit(f"回读字符串不符 0x{off:x}")
        if any(back[off + len(want):off + span]):
            raise SystemExit(f"回读槽尾非零 0x{off:x}")
    again = [i for i in range(len(back)) if back[i] != cur[i]]
    leak2 = [i for i in again if i not in allowed]
    if leak2:
        raise SystemExit(f"回读槽外变化 {len(leak2)} 个，首个 0x{leak2[0]:x}")

    print(f"已写回 {disc}（备份 {bak.name} / {exe_bak.name}）；回读 {pending} 条 PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
