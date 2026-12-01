#!/usr/bin/env python3
"""死亡瞬间捕获器：开机挂异常向量断点，记录所有非桩异常。
检测主线程 8a2e KThread 上下文被 00c0c0c0 擦除时停止，输出致死前最后异常。
用法：python3 catch-death.py [存活秒数上限]
"""
import sys, time
sys.path.insert(0, '/home/edo/chn-pm3/tools')
from gdb_rsp_client import RspClient, IDX

VEC = 0x8c0121f0          # VBR+0x100 通用异常向量（TLB miss 走 +0x400 不经过此）
KT_MAIN = 0x8cfc8a2c      # 主线程 8a2e 的 KThread（PA|2=8a2e → VA 8cfc8a2c）
STUB_LO, STUB_HI = 0xfffffd00, 0xfffffe00
MAX_SEC = float(sys.argv[1]) if len(sys.argv) > 1 else 600.0

c = RspClient('127.0.0.1', 3263)
print('bp set:', c.bp(VEC), flush=True)

t0 = time.time()
total = 0
events = []          # (time, spc, ssr, expevt)
fpu_count = 0
first_fpu_dumped = False
dead = False

while time.time() - t0 < MAX_SEC:
    try:
        res = c.cont(3.0)
    except Exception as e:
        print('cont err:', e, flush=True)
        break
    if not res:
        continue
    total += 1
    r = c.read_regs()
    spc, ssr = r[IDX['spc']], r[IDX['ssr']]
    if STUB_LO <= spc < STUB_HI:
        continue
    try:
        ev = int.from_bytes(c.read_mem(0xff000024, 4), 'little')
    except Exception:
        ev = -1
    events.append((time.time()-t0, spc, ssr, ev))
    is_fpu = (ev & 0x1fff) == 0x800
    if is_fpu:
        fpu_count += 1
    print('[%6.1fs] 异常#%d SPC=%08x SSR=%08x EXPEVT=%05x%s' % (
        events[-1][0], len(events), spc, ssr, ev, '  <<< FPU-DISABLED' if is_fpu else ''), flush=True)
    if is_fpu and not first_fpu_dumped:
        first_fpu_dumped = True
        try:
            d = c.read_mem(spc, 96)
            open('first-fpu-spc.bin', 'wb').write(d)
            with open('first-fpu-regs.txt', 'w') as f:
                names = ['r%d' % i for i in range(16)] + ['nextpc','pr','gbr','vbr','mach','macl','sr','ssr','spc']
                for i, n in enumerate(names):
                    f.write('%-6s = %08x\n' % (n, r[i]))
            print('>>> 首个 FPU 异常现场已存 first-fpu-spc.bin / first-fpu-regs.txt', flush=True)
        except Exception as e:
            print('dump err:', e, flush=True)
    # 每 60 次停机检查主线程死活
    if total % 60 == 0:
        try:
            ctx = c.read_mem(KT_MAIN + 0x9c, 16)
            if ctx == b'\xc0\xc0\xc0\x00' * 4 or ctx[:3] == b'\xc0\xc0\xc0':
                print('!!! 主线程 8a2e KThread 已被擦除 (检查点 t=%.1fs)' % (time.time()-t0), flush=True)
                dead = True
                break
        except Exception:
            pass

print('=== 结束: 总停机 %d, 非桩异常 %d, FPU 异常 %d, 主线程死亡=%s, 运行 %.0fs' % (
    total, len(events), fpu_count, dead, time.time()-t0), flush=True)
with open('death-capture.log', 'w') as f:
    for t, spc, ssr, ev in events:
        f.write('%8.1f SPC=%08x SSR=%08x EXPEVT=%08x\n' % (t, spc, ssr, ev))
try:
    c.bp_del(VEC)
except Exception:
    pass
c.close()
