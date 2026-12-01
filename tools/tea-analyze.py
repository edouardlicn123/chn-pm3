#!/usr/bin/env python3
"""TEA 分析：定位 0x5000 页的 PTE 槽位 + 检查页内容 + worker KThread 状态"""
import struct, re

D = open('/home/edo/chn-pm3/work/dbg/ram-snapshot-tlb.bin', 'rb').read()
print('RAM dump: %d bytes (PA 0x0C000000-0x0D000000)' % len(D))

def pa2off(pa): return pa - 0x0C000000

# --- 1. 0x5000 页内容检查（PTE 说它映射到 PA 0x0C094000）---
base_pa = 0x0C094000
off = pa2off(base_pa)
print('\n== VA 0x5000 page -> PA %08X ==' % base_pa)
for va_off, label in [(0x808, 'VA 0x5808'), (0xbb0, 'VA 0x5bb0'), (0xbc0, 'VA 0x5bc0')]:
    b = D[off + va_off - 0x5000: off + va_off - 0x5000 + 16]
    print('VA %08X: %s' % (0x5000 + va_off, b.hex()))

# --- 2. 在 RAM 中搜索 PTEL 值 0x0C094358（refill handler 写入 PTEL 的原值=PTE 槽内容）---
target = struct.pack('<I', 0x0C094358)
locs = [m.start() for m in re.finditer(re.escape(target), D)]
print('\n== PTEL 值 0x0C094358 出现位置（=内核页表中的 PTE 槽）==')
for p in locs[:10]:
    pa = p + 0x0C000000
    ctx = struct.unpack('<4I', D[p - 8: p + 8])
    print('PA %08X: [%08X %08X | %08X | %08X]' % (pa, ctx[0], ctx[1], ctx[2], ctx[3]))

# --- 3. 若找到 PTE 槽，回推页表结构：槽地址按 4KB 页表对齐 ---
if locs:
    p = locs[0]
    # 4KB 二级页表含 256 个 PTE（每 4KB VA 一个），页表自身 1KB 对齐（WinCE 惯例）
    pt_start = p & ~0x3FF
    idx = (p - pt_start) // 4
    print('\n页表起始 PA %08X, VA 0x5000 的槽索引 %d (0x%02X)' % (pt_start + 0x0C000000, idx, idx))
    print('预期: VA 0x5000 -> 槽 (0x5000>>12)&0xFF = %d' % ((0x5000 >> 12) & 0xFF))
    # 打印页表头部 32 项
    for i in range(0, 16):
        v = struct.unpack_from('<I', D, pt_start + i * 4)[0]
        mark = ' <-- VA 0x%X' % (0x1000 * i) if i == idx else ''
        print('  PTE[%02d] = %08X (V=%d)%s' % (i, v, (v >> 8) & 1, mark))

# --- 4. worker c78e 的 KThread 状态（0x8CFCBC78/8CFCBC7E 附近）---
print('\n== KThread 检查 ==')
for name, va in [('worker-c78e', 0x8CFBC78E), ('main-88ca', 0x8CFC88CA), ('gwes-c16a', 0x8CFBC16A)]:
    o = pa2off(va & ~3)
    if 0 <= o < len(D) - 0x60:
        w = struct.unpack_from('<16I', D, o)
        dead = any(x == 0x00C0C0C0 for x in w[:16])
        print('%s @%08X: %s | head: %s' % (name, va & ~3, 'DEAD(00c0c0c0)' if dead else 'alive?',
              ' '.join('%08X' % x for x in w[:8])))
