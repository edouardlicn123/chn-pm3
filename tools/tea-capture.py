#!/usr/bin/env python3
"""TEA 取证：卡死后读故障寄存器 + RAM 快照 + KThread 现场（doc 步骤 4）。
用法：python3 tools/tea-capture.py
"""
import sys, time
sys.path.insert(0, '/home/edo/chn-pm3/tools')
from gdb_rsp_client import RspClient, IDX, REG_NAMES

OUT = '/home/edo/chn-pm3/work/dbg/'
c = RspClient('127.0.0.1', 3263)

# --- 1. CPU 通用寄存器 ---
r = c.read_regs()
with open(OUT + 'tea-regs-at-freeze.txt', 'w') as f:
    for i, n in enumerate(REG_NAMES):
        f.write('%-6s = %08x\n' % (n, r[i]))
print('VBR=%08x SPC=%08x SSR=%08x' % (r[IDX['vbr']], r[IDX['spc']], r[IDX['ssr']]), flush=True)

# --- 2. MMU/CCN 故障寄存器（卡死第一现场）---
regs = {}
for name, addr in [('PTEH', 0xFF000000), ('PTEL', 0xFF000004), ('TT', 0xFF000008),
                   ('TEA', 0xFF00000C), ('MMUCR', 0xFF000010),
                   ('TRA', 0xFF000020), ('EXPEVT', 0xFF000024), ('INTEVT', 0xFF000028)]:
    try:
        v = int.from_bytes(c.read_mem(addr, 4), 'little')
        regs[name] = v
        print('%-7s = %08x' % (name, v), flush=True)
    except Exception as e:
        print('%-7s read err: %s' % (name, e), flush=True)
with open(OUT + 'tea-regs-at-freeze.txt', 'a') as f:
    f.write('\n--- CCN/MMU registers (frozen) ---\n')
    for k, v in regs.items():
        f.write('%-7s = %08x\n' % (k, v))

# --- 3. RAM 快照 16MB（P1 直映射 0x8C000000 = 物理 0x0C000000）---
print('dumping 16MB RAM ...', flush=True)
t0 = time.time()
data = c.read_mem(0x8C000000, 0x1000000)
open(OUT + 'ram-snapshot-tlb.bin', 'wb').write(data)
print('RAM dump done %d bytes in %.1fs' % (len(data), time.time() - t0), flush=True)

# --- 4. KThread 现场（主线程 88ca 池规律见 memory）---
for name, addr in [('kt-88ca', 0x8CFC88CA), ('kt-main-a2c', 0x8CFC8A2C),
                   ('kt-worker-c78e', 0x8CFCBC78 if False else 0x8CFBC78E)]:
    try:
        d = c.read_mem(addr & ~3, 0x120)
        open('%stea-%s.bin' % (OUT, name), 'wb').write(d)
        print('%s @%08x dumped' % (name, addr & ~3), flush=True)
    except Exception as e:
        print('%s err: %s' % (name, e), flush=True)

print('CAPTURE DONE', flush=True)
