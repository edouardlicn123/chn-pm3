#!/usr/bin/env python3
"""TEA 分析 round 2：全量 PTE 搜索 + refill handler 反汇编素材 + KThread"""
import struct, re

D = open('/home/edo/chn-pm3/work/dbg/ram-snapshot-tlb.bin', 'rb').read()

def va2off(va): return va & 0x1FFFFFFF  # P1/P0 -> PA -> offset

# --- 1. KThread（修正地址掩码）---
print('== KThread 检查 ==')
for name, va in [('worker-c78e', 0x8CFBC78C), ('main-88ca', 0x8CFC88C8),
                 ('gwes-c16a', 0x8CFBC168), ('kt-pool-8cfc8xxx', 0x8CFC8A2C)]:
    o = va2off(va)
    if 0 <= o < len(D) - 0x60:
        w = struct.unpack_from('<16I', D, o)
        dead = any(x == 0x00C0C0C0 for x in w[:16])
        print('%-16s @%08X: %s | %s' % (name, va, 'DEAD(00c0c0c0)' if dead else 'not-wiped',
              ' '.join('%08X' % x for x in w[:8])))
    else:
        print('%-16s @%08X: offset %X out of range' % (name, va, o))

# --- 2. 全量搜索：PPN 指向 PA 0x0C094000 且 V=1 的 dword（该页的全部 PTE）---
print('\n== 所有映射 PA 0x0C094000 的 PTE ==')
n = 0
for off in range(0, len(D) - 4, 4):
    v = struct.unpack_from('<I', D, off)[0]
    if (v & 0x1FFFFC00) == 0x0C094000 and (v & 0x100):
        n += 1
        if n <= 12:
            pa = off + 0x0C000000
            nb = struct.unpack_from('<2I', D, off - 8)
            na = struct.unpack_from('<2I', D, off + 4)
            print('PTE @ PA %08X = %08X | prev %08X %08X next %08X %08X'
                  % (pa, v, nb[0], nb[1], na[0], na[1]))
print('total: %d' % n)

# --- 3. refill handler 代码（VBR+0x400 = 8c0124f0）---
print('\n== refill handler @ 8C0124F0 (VBR+0x400), 64 words ==')
o = va2off(0x8C0124F0)
for i in range(0, 64):
    w = struct.unpack_from('<H', D, o + i * 2)[0]
    print('%04X:%04X %c' % (0x8C0124F0 + i * 2, w, '\n' if i % 8 == 7 else ' '),
          end='')
print()

# --- 4. VBR+0x100 通用异常入口 ---
print('\n== generic exception @ 8C0121F0 (VBR+0x100), 32 words ==')
o = va2off(0x8C0121F0)
for i in range(0, 32):
    w = struct.unpack_from('<H', D, o + i * 2)[0]
    print('%04X' % w, end=' ')
print()

# --- 5. 0x5000 页整体画像 ---
print('\n== PA 0x0C094000 4KB 页画像 ==')
o = va2off(0x0C094000)
page = D[o:o + 0x1000]
nz = sum(1 for b in page if b)
print('nonzero bytes: %d/4096' % nz)
print('first 32: %s' % page[:32].hex())
print('w0-15 as words: %s' % ' '.join('%04X' % struct.unpack_from('<H', page, i * 2)[0] for i in range(16)))
