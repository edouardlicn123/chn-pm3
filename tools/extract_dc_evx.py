#!/usr/bin/env python3
"""Decompress Dreamcast Princess Maker Collection EVX files (ABP_ container).

Reverse-engineered from MENU.EXE / PM3.EXE SH-4 code at VA 0x13260
(the ABP decompression routine) and its bit-reader at VA 0x13160.

ABP container (little-endian):
  0x00  4  'ABP_'
  0x04  4  decompressed byte count
  0x08  16 zero
  0x18  .. compressed bitstream (starts at the "content magic" field itself)

Bitstream LZSS (MSB-first):
  state = u32 word; avail = bit count
  each iteration: ctrl = top bit; state <<= 1; avail -= 1
    if avail == 0: reload a fresh u32 word, avail = 32
    ctrl==1 -> literal: read 8 bits -> one byte
    ctrl==0 -> match:   read 12 bits offset, read 4 bits length
                        len = length + 2, copy from ring[(offset + i) & 0xfff]
  ring buffer index starts at 1; copied bytes are also written back to the ring.

Usage: python3 extract_dc_evx.py <evx_dir> <out_dir>
"""
import argparse
import glob
import os
import re
import struct

RING_SIZE = 0x1000
RING_MASK = 0x0fff


def decompress(data: bytes, data_start: int = 0x18, length_add: int = 2,
               offset_add: int = 0, expected: int = None) -> bytes:
    ptr = data_start

    def read_word():
        nonlocal ptr
        if ptr + 4 > len(data):
            return None
        w = struct.unpack_from("<I", data, ptr)[0]
        ptr += 4
        return w

    state = read_word()
    if state is None:
        raise ValueError("no data")
    avail = 32
    ring = bytearray(RING_SIZE)
    ridx = 1
    out = bytearray()

    def read_bits(n):
        nonlocal state, avail, ptr
        if avail > n:
            res = (state >> (32 - n)) & ((1 << n) - 1)
            state = (state << n) & 0xFFFFFFFF
            avail -= n
            return res
        need = n - avail
        word = read_word()
        if word is None:
            return None
        hi = (state >> (32 - n)) if 0 < n < 32 else 0
        lo = (word >> (32 - need)) if 0 < need < 32 else 0
        res = (hi | lo) & ((1 << n) - 1)
        state = (word << need) & 0xFFFFFFFF
        avail = 32 - need
        return res

    guard = 0
    while guard < 20_000_000:
        guard += 1
        ctrl = (state >> 31) & 1
        state = (state << 1) & 0xFFFFFFFF
        avail -= 1
        if avail <= 0:
            word = read_word()
            if word is None:
                break
            state = word
            avail = 32
        if ctrl == 1:  # literal
            b = read_bits(8)
            if b is None:
                break
            b &= 0xFF
            out.append(b)
            ring[ridx & RING_MASK] = b
            ridx = (ridx + 1) & RING_MASK
        else:  # back-reference
            off = read_bits(12)
            if off is None or off == 0:
                break
            ln = read_bits(4)
            if ln is None:
                break
            length = ln + length_add
            src = (off + offset_add) & RING_MASK
            for i in range(length):
                b = ring[(src + i) & RING_MASK]
                out.append(b)
                ring[ridx & RING_MASK] = b
                ridx = (ridx + 1) & RING_MASK
    if expected is not None and len(out) != expected:
        raise ValueError(f"size mismatch: got {len(out)}, expected {expected}")
    return bytes(out)


def extract_text_lines(raw: bytes):
    """Pull readable Shift-JIS runs out of the mixed EVX0 container."""
    lines = []
    # split on 0x00 / control bytes, keep SJIS 2-byte sequences
    # SJIS lead bytes: 0x81-0x9f and 0xe0-0xfc; trail: 0x40-0x7e and 0x80-0xfc
    pat = re.compile(
        rb'(?:(?:[\x81-\x9f\xe0-\xfc][\x40-\x7e\x80-\xfc])|(?:[\x20-\x7e])){2,}'
    )
    for m in pat.finditer(raw):
        seg = m.group()
        try:
            s = seg.decode("shift_jis")
        except Exception:
            continue
        if any("\u3040" <= c <= "\u30ff" or "\u4e00" <= c <= "\u9fff" for c in s):
            lines.append(s)
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("evx_dir")
    ap.add_argument("out_dir")
    args = ap.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)
    ok = fail = 0
    rows = []
    all_text = []
    for path in sorted(glob.glob(os.path.join(args.evx_dir, "*.EVX"))):
        name = os.path.basename(path)
        data = open(path, "rb").read()
        if data[:4] != b"ABP_":
            rows.append((name, len(data), 0, 0, "not ABP_"))
            fail += 1
            continue
        expected = struct.unpack_from("<I", data, 4)[0]
        try:
            raw = decompress(data, expected=expected)
        except Exception as exc:
            rows.append((name, len(data), expected, 0, str(exc)))
            fail += 1
            continue
        raw_path = os.path.join(args.out_dir, name + ".bin")
        with open(raw_path, "wb") as fh:
            fh.write(raw)
        lines = extract_text_lines(raw)
        txt_path = os.path.join(args.out_dir, name + ".txt")
        with open(txt_path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        rows.append((name, len(data), expected, len(raw), f"{len(lines)} lines"))
        all_text.extend((name, ln) for ln in lines)
        ok += 1
    with open(os.path.join(args.out_dir, "INDEX.md"), "w", encoding="utf-8") as fh:
        fh.write("# DC EVX decompression index\n\n")
        fh.write("| file | compressed | expected | got | note |\n|---|---|---|---|---|\n")
        for r in rows:
            fh.write(f"| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} |\n")
        fh.write(f"\nOK: {ok}, FAIL: {fail}, text lines: {len(all_text)}\n")
    print(f"OK {ok}, FAIL {fail}, text lines {len(all_text)}")
    for r in rows[:10]:
        print(r)


if __name__ == "__main__":
    main()
