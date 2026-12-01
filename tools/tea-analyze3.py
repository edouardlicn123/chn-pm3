#!/usr/bin/env python3
"""TEA 分析 round 3：页表上下文 + refill handler 代码 + KThread"""
import struct

D = open('/home/edo/chn-pm3/work/dbg/ram-snapshot-tlb.bin', 'rb').read()

def va2off(va): return (va & 0x1FFFFFFF) - 0x0C000000

# --- 1. KThread ---
print('== KThread 检查 ==')
for name, va in [('worker-c78e', 0x8CFBC78C), ('main-88ca', 0x8CFC88C8),
                 ('gwes-c16a', 0x8CFBC168), ('kt-8cfc8a2c', 0x8CFC8A2C)]:
    o = va2off(va)
    if 0 <= o < len(D) - 0x60:
        w = struct.unpack_from('<16I', D, o)
        dead = any(x == 0x00C0C0C0 for x in w[:16])
        print('%-14s @%08X: %s | %s' % (name, va, 'DEAD(00c0c0c0)' if dead else 'not-wiped',
              ' '.join('%08X' % x for x in w[:8])))
    else:
        print('%-14s @%08X: offset %08X out of range' % (name, va, o))

# --- 2. 页表上下文：PA 0x0CFCCC2C 前后 64 个 dword ---
print('\n== 页表上下文 @ PA 0CFCCC2C ==')
base = 0x0CFCCC2C - 32 * 4
for i in range(64):
    pa = base + i * 4
    v = struct.unpack_from('<I', D, va2off(0x8C000000 + (pa - 0x0C000000)))[0]
    mark = ''
    if pa == 0x0CFCCC2C:
        mark = '  <-- 0x5000 页 PTE (PTEL 寄存器同值)'
    print('PA %08X: %08X%s' % (pa, v, mark))

# --- 3. refill handler 代码 ---
print('\n== refill handler @ 8C0124F0 (VBR+0x400) 96 words ==')
o = va2off(0x8C0124F0)
words = [struct.unpack_from('<H', D, o + i * 2)[0] for i in range(96)]
open('/home/edo/chn-pm3/work/dbg/refill-handler-8c0124f0.bin', 'wb').write(
    D[o:o + 192])
for i in range(0, 96, 8):
    print('%08X: %s' % (0x8C0124F0 + i * 2,
          ' '.join('%04X' % w for w in words[i:i + 8])))

# --- 4. handler 附近查找页表目录指针常数（mov.l @(disp,pc) 池）---
print('\n== handler 后方的字面量池（8C012600-8C012700）==')
o = va2off(0x8C012600)
for i in range(64):
    v = struct.unpack_from('<I', D, o + i * 4)[0]
    print('%08X: %08X %c' % (0x8C012600 + i * 4, v, '\n' if i % 4 == 3 else ' '), end='')
print()

# --- 5. 0x5000 页内容画像 ---
print('\n== PA 0x0C094000 4KB 内容 ==')
o = va2off(0x0C094000)
page = D[o:o + 0x1000]
print('nonzero: %d/4096' % sum(1 for b in page if b))
print('hex[0x000-0x03F]: %s' % page[:64].hex())
print('hex[0x7E0-0x81F] (VA 0x57e0-0x581f): %s' % page[0x7E0:0x820].hex())
print('hex[0xB90-0xBCF] (VA 0x5b90-0x5bcf): %s' % page[0xB90:0xBD0].hex())
