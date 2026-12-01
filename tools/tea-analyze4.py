#!/usr/bin/env python3
"""TEA 分析 round 4：内核页表目录（KData 8C1EFB34/8C1E594A）与 VA 0x5000 的完整映射链"""
import struct

D = open('/home/edo/chn-pm3/work/dbg/ram-snapshot-tlb.bin', 'rb').read()

def va2off(va): return (va & 0x1FFFFFFF) - 0x0C000000

def rd32(va): return struct.unpack_from('<I', D, va2off(va))[0]

# --- 1. handler 字面量池指针指向的内核结构 ---
print('== 内核数据指针 ==')
for va in [0x8C1EFB34, 0x8C1E594A, 0x8C1E58A0]:
    print('%08X:' % va, end=' ')
    for i in range(8):
        print('%08X' % rd32(va + i * 4), end=' ')
    print()

# --- 2. 在内核数据区 8C1E0000-8C1F0000 内搜索指向二级表区域 (0CFC xxxx) 的 dword ---
print('\n== 内核区中指向 0CFCxxxx 二级页表的 dword（一级目录候选）==')
hits = []
for off in range(va2off(0x8C1E0000), va2off(0x8C1F0000), 4):
    v = struct.unpack_from('<I', D, off)[0]
    if 0x0CF00000 <= (v & 0xFFFFF000) <= 0x0D000000:
        va = 0x8C1E0000 + (off - va2off(0x8C1E0000))
        hits.append((va, v))
for va, v in hits[:40]:
    print('%08X: %08X' % (va, v))
print('total %d' % len(hits))

# --- 3. 检查二级表 0CFCCC00 附近是哪个一级条目指向的 ---
# 收集所有 16 项块边界：扫描 0CFC5000-0CFCF000 区域中 0C0xxxxx|bit0 模式的 16 连块
print('\n== 0x5000 页 PTE 所在二级表的 VA 归属分析 ==')
# PTE 块起点候选：PA 0CFCCBF0（16 项：0C085359..0C094359）
# 16 项 × 4KB = 64KB VA。块内索引：VA 0x5000 的 PTE 在块内 idx
tbl_pa = 0x0CFCCBF0
idx = None
for i in range(16):
    v = struct.unpack_from('<I', D, va2off(0x8C000000 + (tbl_pa - 0x0C000000)) + i * 4)[0]
    if (v & 0x1FFFFC00) == 0x0C094000:
        idx = i
        print('块 PA %08X: VA 0x5000 的 PTE 在块内索引 %d -> 块基 VA = 0x%05X' %
              (tbl_pa, idx, (0x5000 & ~0xFFFF) if False else 0))
# 块内 PA 递增序列 0C085→0C094 共 16 项，0x5000 页 = 0C094000 是第 16 项（idx15）
# 若 idx15 -> VA0x5000, 则块基 VA = 0x5000 - 15*0x1000 = 0x41000?? 矛盾——需要一级目录确定

# --- 4. 一级目录条目指向 0CFCCxxx 的搜索 ---
print('\n== 全 RAM 搜索指向二级表 PA 0CFCCBF0/0CFCCC00 的 dword ==')
for target in (0x0CFCCBF0, 0x0CFCCC00, 0x0CFCCBF0 | 0x1, 0x0CFCCC00 | 0x1):
    pat = struct.pack('<I', target)
    import re
    n = 0
    for m in re.finditer(re.escape(pat), D):
        pa = m.start() + 0x0C000000
        if 0x0C100000 <= pa < 0x0D000000:
            print('%08X found @ PA %08X (VA %08X)' % (target, pa, 0x80000000 + pa))
            n += 1
    if not n:
        print('%08X: no hit in RAM' % target)

# --- 5. 0x5000 页 32KB 全景：把 VA 0x4000-0xBFFF 的页表块都列出来 ---
print('\n== 二级表 PA 0CFCCBF0 块内 16 项与推测 VA（待一级目录确认）==')
for i in range(16):
    v = struct.unpack_from('<I', D, va2off(0x8C000000 + (tbl_pa - 0x0C000000)) + i * 4)[0]
    print('  [%2d] %08X -> PA %08X V=%d' % (i, v, v & 0xFFFFF000, v & 1))
