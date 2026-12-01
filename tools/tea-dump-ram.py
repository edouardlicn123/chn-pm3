#!/usr/bin/env python3
"""分块 RAM dump（16MB via gdb stub），写入 ram-snapshot-tlb.bin"""
import sys, time
sys.path.insert(0, '/home/edo/chn-pm3/tools')
from gdb_rsp_client import RspClient

OUT = '/home/edo/chn-pm3/work/dbg/ram-snapshot-tlb.bin'
CHUNK = 0x10000  # 64KB
TOTAL = 0x1000000

c = RspClient('127.0.0.1', 3263)
t0 = time.time()
with open(OUT, 'wb') as f:
    for off in range(0, TOTAL, CHUNK):
        d = c.read_mem(0x8C000000 + off, CHUNK)
        f.write(d)
        if (off // CHUNK) % 32 == 0:
            print('%d/%d KB (%.0fs)' % (off >> 10, TOTAL >> 10, time.time() - t0), flush=True)
print('DONE %d bytes %.1fs' % (TOTAL, time.time() - t0), flush=True)
