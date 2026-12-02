#!/usr/bin/env python3
"""Empirically determine ABP/EVX LZSS semantics against original EVX files.

A decoded payload is accepted only when it is structurally self-consistent:
  raw[:4] == b"EVX0"
  f4 == len(raw) - 8
  0x100000 <= f8 < 0x100000 + len(raw)
  len(raw) == ABP header declared length
"""
from __future__ import annotations

import argparse
import glob
import itertools
import os
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

RING_MASK = 0x0FFF


def decode(data, src_mode, zero_term, ridx_init, len_add, max_out):
    ptr = 0x18

    def read_word():
        nonlocal ptr
        if ptr + 4 > len(data):
            return None
        w = struct.unpack_from("<I", data, ptr)[0]
        ptr += 4
        return w

    state = read_word()
    if state is None:
        return None
    avail = 32
    ring = bytearray(0x1000)
    ridx = ridx_init & RING_MASK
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
        if max_out is not None and len(out) >= max_out:
            break
        ctrl = (state >> 31) & 1
        state = (state << 1) & 0xFFFFFFFF
        avail -= 1
        if avail <= 0:
            word = read_word()
            if word is None:
                break
            state = word
            avail = 32
        if ctrl == 1:
            b = read_bits(8)
            if b is None:
                break
            b &= 0xFF
            out.append(b)
            ring[ridx] = b
            ridx = (ridx + 1) & RING_MASK
        else:
            off = read_bits(12)
            if off is None:
                break
            if zero_term and off == 0:
                break
            ln = read_bits(4)
            if ln is None:
                break
            length = ln + len_add
            if src_mode == "off":
                src = off
            elif src_mode == "off-1":
                src = (off - 1) & RING_MASK
            elif src_mode == "off+1":
                src = (off + 1) & RING_MASK
            else:
                raise ValueError(src_mode)
            for i in range(length):
                b = ring[(src + i) & RING_MASK]
                out.append(b)
                ring[ridx] = b
                ridx = (ridx + 1) & RING_MASK
                if max_out is not None and len(out) >= max_out:
                    break
    return bytes(out)


def structural_ok(raw, expected):
    if raw is None or len(raw) != expected:
        return False, "length"
    if raw[:4] != b"EVX0":
        return False, "magic"
    f4, f8 = struct.unpack_from("<II", raw, 4)
    if f4 != len(raw) - 8:
        return False, f"f4={f4:#x} want={len(raw)-8:#x}"
    if not (0x100000 <= f8 < 0x100000 + len(raw)):
        return False, f"f8={f8:#x}"
    return True, "ok"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--evx-dir", type=Path, default=ROOT / "reference/dc-game-extracted/EVX")
    ap.add_argument("--ref-dir", type=Path, default=ROOT / "reference/dc-text")
    args = ap.parse_args()

    paths = sorted(glob.glob(os.path.join(args.evx_dir, "*.EVX")))
    infos = []
    for p in paths:
        data = open(p, "rb").read()
        if data[:4] == b"ABP_":
            expected = struct.unpack_from("<I", data, 4)[0]
            infos.append((os.path.basename(p), data, expected))

    variants = []
    for src_mode, zero_term, ridx_init, len_add in itertools.product(
            ("off", "off-1", "off+1"), (True, False), (0, 1), (2,)):
        ok = 0
        reasons = {}
        for name, data, expected in infos:
            raw = decode(data, src_mode, zero_term, ridx_init, len_add, expected)
            good, why = structural_ok(raw, expected)
            if good:
                ok += 1
            else:
                reasons[why] = reasons.get(why, 0) + 1
        variants.append((ok, src_mode, zero_term, ridx_init, len_add, reasons))

    variants.sort(reverse=True)
    print(f"files={len(infos)}")
    print("rank ok src zero_term ridx len_add reasons")
    for row in variants:
        print(f"{row[0]:3d}/44 {row[1]:6s} zero_term={str(row[2]):5s} "
              f"ridx={row[3]} len_add={row[4]} {row[5]}")

    exact = []
    for src_mode, zero_term, ridx_init, len_add in itertools.product(
            ("off", "off-1", "off+1"), (True, False), (0, 1), (2,)):
        ok = 0
        diff_names = []
        for name, data, expected in infos:
            ref_path = args.ref_dir / f"{name}.bin"
            if not ref_path.exists():
                continue
            ref = open(ref_path, "rb").read()
            raw = decode(data, src_mode, zero_term, ridx_init, len_add, expected)
            if raw == ref:
                ok += 1
            else:
                diff_names.append(name)
        exact.append((ok, src_mode, zero_term, ridx_init, len_add, diff_names[:6]))
    exact.sort(reverse=True)
    print("\nbyte-exact vs reference/dc-text:")
    for row in exact:
        print(f"{row[0]:3d} {row[1]:6s} zero_term={str(row[2]):5s} "
              f"ridx={row[3]} len_add={row[4]} first_diff={row[5]}")

    if variants and variants[0][0] > 0:
        _, src_mode, zero_term, ridx_init, len_add, _ = variants[0]
        print("\nFirst 8 files under best structural variant:")
        for name, data, expected in infos[:8]:
            raw = decode(data, src_mode, zero_term, ridx_init, len_add, expected)
            good, why = structural_ok(raw, expected)
            head = raw[:16].hex() if raw else ""
            print(f"{name:14s} expected={expected:6d} got={len(raw or b''):6d} "
                  f"{why:28s} head={head}")


if __name__ == "__main__":
    main()
