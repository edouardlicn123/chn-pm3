#!/usr/bin/env python3
"""Extract Princess Maker 2 (DOS, Big5 Chinese) scripts from .LBX archives.

LBX container layout (little endian):
  last 6 bytes : UINT16 file_count, UINT32 toc_offset
  TOC entries  : 20 bytes each = 12-byte name + UINT32 offset + UINT32 size

Script files (*.TXT with header 0x0401):
  1. header 0x0401
  2. payload XOR-subtracted by repeating 6-byte key 13 A2 B4 6C 79 4C
  3. custom LZSS: UINT16 code; 0 = end, bit15 = back-reference,
     lower 15 bits = word count; literal/ref tokens are 2 bytes per word.
     Back-reference token is an INT16 byte offset relative to output cursor.
  4. 0x0C in output is the game's line separator.

Usage:
  python3 extract_pm2_dos.py <input_dir> <output_dir>
"""

import argparse
import glob
import os
import struct
import sys

SECRET = (0x13, 0xA2, 0xB4, 0x6C, 0x79, 0x4C)


def lzss_decompress(data: bytes) -> bytes:
    if len(data) < 2 or struct.unpack_from("<H", data, 0)[0] != 0x0401:
        raise ValueError("not a PM2 script (bad 0x0401 header)")

    buf = bytearray(data)
    for i in range(2, len(buf)):
        buf[i] = (buf[i] - SECRET[(i - 2) % 6]) & 0xFF

    pos = 2
    out = bytearray()
    while pos + 2 <= len(buf):
        code = struct.unpack_from("<H", buf, pos)[0]
        pos += 2
        if code == 0:
            break
        if code & 0x8000:
            count = code & 0x7FFF
            off = struct.unpack_from("<h", buf, pos)[0]
            pos += 2
            start = len(out) - off
            if start < 0:
                raise ValueError(f"invalid back-reference offset {off} at {pos}")
            for i in range(count * 2):
                out.append(out[start + i])
        else:
            count = code
            out += buf[pos : pos + count * 2]
            pos += count * 2
    return bytes(out)


def read_toc(lbx: bytes):
    count, toc = struct.unpack_from("<HI", lbx, len(lbx) - 6)
    if toc + count * 20 > len(lbx):
        raise ValueError("TOC out of range")
    for i in range(count):
        name, pos, size = struct.unpack_from("<12sII", lbx, toc + i * 20)
        yield name.rstrip(b" \x00").decode("ascii", errors="replace"), pos, size


def safe_name(name: str) -> str:
    return "".join(c if c not in '/\\:*?"<>|' else "_" for c in name)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input_dir")
    ap.add_argument("output_dir")
    args = ap.parse_args()

    total = 0
    failed = []
    summary = []
    dialogue = []

    for lbx_path in sorted(glob.glob(os.path.join(args.input_dir, "*.LBX"))):
        lbx = open(lbx_path, "rb").read()
        stem = os.path.splitext(os.path.basename(lbx_path))[0]
        outdir = os.path.join(args.output_dir, stem)
        extracted = []
        for name, pos, size in read_toc(lbx):
            raw = lbx[pos : pos + size]
            if len(raw) < 2 or struct.unpack_from("<H", raw, 0)[0] != 0x0401:
                continue
            try:
                plain = lzss_decompress(raw)
            except Exception as exc:
                failed.append(f"{stem}/{name}: {exc}")
                continue
            for enc in ("big5", "big5hkscs"):
                try:
                    text = plain.decode(enc).replace("\x0c", "\n")
                    break
                except UnicodeDecodeError:
                    text = None
            if text is None:
                failed.append(f"{stem}/{name}: undecodable in big5/big5hkscs")
                continue
            outpath = os.path.join(outdir, safe_name(name))
            os.makedirs(outdir, exist_ok=True)
            with open(outpath, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            extracted.append((name, len(plain), text))
            total += 1
            lines = [ln.strip() for ln in text.splitlines()]
            lines = [ln for ln in lines if any("\u4e00" <= c <= "\u9fff" for c in ln)]
            if lines:
                dialogue.append((f"{stem}/{safe_name(name)}", lines))
        if extracted:
            chars = sum(sum("\u4e00" <= c <= "\u9fff" for c in t) for _, _, t in extracted)
            summary.append((stem, len(extracted), chars))
            print(f"{stem:10} {len(extracted):4} files, {chars:7} CJK chars")

    with open(os.path.join(args.output_dir, "DIALOGUE.txt"), "w", encoding="utf-8") as fh:
        fh.write("# PM2 DOS 繁体中文台词摘录\n")
        fh.write("# 每行保留原始脚本内的控制码；按 LBX/文件分组。\n\n")
        for path, lines in dialogue:
            fh.write(f"== {path} ==\n")
            for line in lines:
                fh.write(line + "\n")
            fh.write("\n")

    summary.sort(key=lambda x: -x[2])
    with open(os.path.join(args.output_dir, "INDEX.md"), "w", encoding="utf-8") as fh:
        fh.write("# PM2 DOS 繁体中文脚本提取结果\n\n")
        fh.write("来源：精讯中文化 DOS 版《美少女梦工场 2》。\n")
        fh.write("编码：Big5 → UTF-8；脚本控制码（如 `@P`、`TXLC(...)`）原样保留。\n\n")
        fh.write("| LBX | 脚本数 | 汉字数 |\n|---|---:|---:|\n")
        for stem, n, chars in summary:
            fh.write(f"| {stem}.LBX | {n} | {chars} |\n")
        fh.write(f"\n合计 {total} 个脚本文件。\n")
        if failed:
            fh.write("\n## 失败项\n\n")
            for item in failed:
                fh.write(f"- {item}\n")

    print(f"\nTotal {total} scripts -> {args.output_dir}")
    if failed:
        print(f"Failed: {len(failed)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
