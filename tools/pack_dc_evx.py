#!/usr/bin/env python3
"""Repack Dreamcast Princess Maker EVX files (ABP_ container).

This is the inverse of tools/extract_dc_evx.py.  The ABP bitstream is an
MSB-first LZSS stream built from 32-bit little-endian words.  We use a greedy
hash-table matcher over the same 4096-byte ring the decoder uses.

The encoder is intentionally conservative: it does not try to beat the
original compressor, it only needs to produce a stream the original decoder
accepts.  A literal-only fallback is available if no match is found.

Usage:
  python3 pack_dc_evx.py pack <original.EVX> <modified.bin> <output.EVX>
  python3 pack_dc_evx.py selftest [EVX_DIR]
"""

from __future__ import annotations

import argparse
import glob
import os
import struct
import sys

from extract_dc_evx import decompress

RING_SIZE = 0x1000
RING_MASK = RING_SIZE - 1
MAX_MATCH = 17  # ln field is 4 bits, len = ln + 2


class BitWriter:
    def __init__(self):
        self.bits: list[int] = []

    def put(self, value: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            self.bits.append((value >> shift) & 1)

    def to_bytes(self) -> bytes:
        # The decoder reloads a fresh u32 even when a read ends exactly on a
        # word boundary, so always append one extra zero word.
        bits = self.bits[:]
        while len(bits) % 32:
            bits.append(0)
        bits.extend([0] * 32)
        out = bytearray()
        for i in range(0, len(bits), 32):
            word = 0
            for j, bit in enumerate(bits[i:i + 32]):
                word |= bit << (31 - j)
            out.extend(struct.pack("<I", word))
        return bytes(out)


def _key_at(ring: bytearray, pos: int) -> tuple[int, int, int]:
    return (
        ring[pos],
        ring[(pos + 1) & RING_MASK],
        ring[(pos + 2) & RING_MASK],
    )


def compress(raw: bytes) -> bytes:
    """Greedy LZSS encode using the decoder's absolute ring-index scheme."""
    ring = bytearray(RING_SIZE)
    hash3: dict[tuple[int, int, int], set[int]] = {}
    for pos in range(RING_SIZE):
        hash3.setdefault(_key_at(ring, pos), set()).add(pos)

    def ring_write(pos: int, value: int) -> None:
        # Removing/adding the three keys that overlap the written byte keeps
        # the hash consistent with the live ring.
        for p in ((pos - 2) & RING_MASK, (pos - 1) & RING_MASK, pos):
            old = _key_at(ring, p)
            s = hash3.get(old)
            if s is not None:
                s.discard(p)
        ring[pos] = value
        for p in ((pos - 2) & RING_MASK, (pos - 1) & RING_MASK, pos):
            hash3.setdefault(_key_at(ring, p), set()).add(p)

    bw = BitWriter()
    n = len(raw)
    ridx = 1
    i = 0
    while i < n:
        key = (
            raw[i],
            raw[i + 1] if i + 1 < n else 0,
            raw[i + 2] if i + 2 < n else 0,
        )
        best_off = 0
        best_len = 0
        for off in hash3.get(key, ()):
            if off == 0:  # reserved as the end-of-stream marker
                continue
            # Simulate the decoder's read-then-write copy, because a match may
            # overlap its own destination in the ring.
            tmp = bytearray(ring)
            r = ridx
            ln = 0
            while ln < MAX_MATCH and i + ln < n:
                b = tmp[(off + ln) & RING_MASK]
                if b != raw[i + ln]:
                    break
                tmp[r] = b
                r = (r + 1) & RING_MASK
                ln += 1
            if ln > best_len:
                best_len = ln
                best_off = off

        if best_len >= 2:
            bw.put(0, 1)
            bw.put(best_off, 12)
            bw.put(best_len - 2, 4)
            for j in range(best_len):
                ring_write(ridx, raw[i + j])
                ridx = (ridx + 1) & RING_MASK
            i += best_len
        else:
            b = raw[i]
            bw.put(1, 1)
            bw.put(b, 8)
            ring_write(ridx, b)
            ridx = (ridx + 1) & RING_MASK
            i += 1

    # End marker: control 0, offset 0.
    bw.put(0, 1)
    bw.put(0, 12)
    bw.put(0, 4)
    return bw.to_bytes()


def pack_evx(original: bytes, raw: bytes) -> bytes:
    if original[:4] != b"ABP_":
        raise ValueError("original is not an ABP_ container")
    if len(raw) > 0xFFFFFFFF:
        raise ValueError("raw payload too large for ABP_ header")
    header = b"ABP_" + struct.pack("<I", len(raw)) + b"\x00" * 16
    return header + compress(raw)


def selftest(evx_dir: str) -> int:
    paths = sorted(glob.glob(os.path.join(evx_dir, "*.EVX")))
    if not paths:
        print(f"no EVX files in {evx_dir}", file=sys.stderr)
        return 1
    ok = 0
    bad = 0
    grew = 0
    for path in paths:
        src = open(path, "rb").read()
        expected = struct.unpack_from("<I", src, 4)[0]
        raw = decompress(src, expected=expected)
        repacked = pack_evx(src, raw)
        try:
            check = decompress(repacked, expected=expected)
        except Exception as exc:
            print(f"FAIL {os.path.basename(path)}: {exc}")
            bad += 1
            continue
        if check != raw:
            print(f"FAIL {os.path.basename(path)}: roundtrip mismatch")
            bad += 1
            continue
        delta = len(repacked) - len(src)
        if delta > 0:
            grew += 1
        print(
            f"OK   {os.path.basename(path):16s} "
            f"raw={len(raw):6d} orig={len(src):6d} new={len(repacked):6d} "
            f"delta={delta:+6d}"
        )
        ok += 1
    print(f"roundtrip OK={ok} FAIL={bad} repacked_larger={grew}")
    return 0 if bad == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("pack", help="recompress a modified EVX0 .bin into ABP_")
    p.add_argument("original")
    p.add_argument("modified_bin")
    p.add_argument("output")

    p = sub.add_parser("selftest", help="roundtrip all EVX files")
    p.add_argument("evx_dir", nargs="?", default="reference/dc-game-extracted/EVX")

    args = ap.parse_args()
    if args.cmd == "selftest":
        return selftest(args.evx_dir)

    original = open(args.original, "rb").read()
    raw = open(args.modified_bin, "rb").read()
    out = pack_evx(original, raw)
    with open(args.output, "wb") as fh:
        fh.write(out)
    print(f"{args.output}: {len(raw)} bytes raw -> {len(out)} bytes ABP "
          f"(original {len(original)} bytes, delta {len(out) - len(original):+d})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
