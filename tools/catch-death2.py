#!/usr/bin/env python3
"""死亡瞬间捕获器 v2：异常向量断点 + 签名消噪 + FPU 异常全量转储。

策略：
  - 挂断点于 VBR+0x100（通用异常向量），过滤 syscall 桩异常。
  - 健康态噪音（同 SPC+EXPEVT 的轮询陷阱）折叠计数，只打印签名变化。
  - 首个 FpuDisabled (EXPEVT=0x800/0x820) 异常 = 死亡瞬间信号：
    全量转储（59 寄存器含 fpscr/fr*、TRA、异常点代码、内核处理器代码、主线程 KThread 状态），
    然后继续记录死循环（不阻止它，冻结态会持续存在，事后可随时连入）。
用法：python3 catch-death2.py [存活秒数上限]
"""
import sys, time, struct
sys.path.insert(0, '/home/edo/chn-pm3/tools')
from gdb_rsp_client import RspClient, IDX, REG_NAMES

STUB_LO, STUB_HI = 0xfffffd00, 0xfffffe00
KT_MAIN = 0x8cfc8a2c      # 主线程 8a2e 的 KThread（VA）
MAX_SEC = float(sys.argv[1]) if len(sys.argv) > 1 else 900.0

c = RspClient('127.0.0.1', 3263)
r0 = c.read_regs()
VBR = r0[IDX['vbr']]
VEC = VBR + 0x100
print('VBR=%08x VEC=%08x' % (VBR, VEC), flush=True)
print('bp set:', c.bp(VEC), flush=True)

events = []          # (t, spc, ssr, ev)
sig_last = None
sig_count = 0
fpu_count = 0
fpu_dumped = False
dead = False
t0 = time.time()

def dump_fpu_moment(r):
    """首个 FPU 异常：全量转储死亡现场。"""
    tag = time.strftime('%H%M%S')
    fn = 'death-moment-%s' % tag
    spc = r[IDX['spc']]
    ssr = r[IDX['ssr']]
    ev = int.from_bytes(c.read_mem(0xff000024, 4), 'little')
    tra = int.from_bytes(c.read_mem(0xff000020, 4), 'little')
    with open(fn + '-regs.txt', 'w') as f:
        for i, n in enumerate(REG_NAMES):
            f.write('%-6s = %08x\n' % (n, r[i]))
        f.write('EXPEVT  = %08x\nTRA     = %08x\n' % (ev, tra))
    for name, addr, ln in [('spc-code', spc & ~3, 128),
                           ('handler-code', VEC, 256),
                           ('handler-code2', VEC + 0x100, 128)]:
        try:
            open('%s-%s.bin' % (fn, name), 'wb').write(c.read_mem(addr, ln))
        except Exception as e:
            print('dump %s err: %s' % (name, e), flush=True)
    # 主线程 KThread 现场
    try:
        open('%s-ktmain.bin' % fn, 'wb').write(c.read_mem(KT_MAIN, 0x120))
    except Exception as e:
        print('dump ktmain err:', e, flush=True)
    print('>>> 首个 FPU 异常! EXPEVT=%05x TRA=%08x SPC=%08x SSR=%08x FPSR? fpscr=%08x' % (
        ev, tra, spc, ssr, r[IDX['fpscr']]), flush=True)
    print('>>> 死亡现场已存 %s-regs.txt / -spc-code.bin / -handler-code.bin / -ktmain.bin' % fn, flush=True)
    return fn

while time.time() - t0 < MAX_SEC:
    try:
        res = c.cont(3.0)
    except Exception as e:
        print('cont err:', e, flush=True)
        break
    if not res:
        continue
    r = c.read_regs()
    spc, ssr = r[IDX['spc']], r[IDX['ssr']]
    if STUB_LO <= spc < STUB_HI:
        continue
    try:
        ev = int.from_bytes(c.read_mem(0xff000024, 4), 'little')
    except Exception:
        ev = -1
    t = time.time() - t0
    is_fpu = (ev & 0x1fff) in (0x800, 0x820)
    sig = (spc, ssr, ev)
    if sig == sig_last:
        sig_count += 1
    else:
        if sig_last is not None and sig_count > 1:
            print('    (上一签名重复 %d 次)' % sig_count, flush=True)
        events.append((t, spc, ssr, ev, sig_count))
        print('[%8.1fs] SPC=%08x SSR=%08x EXPEVT=%08x%s' % (
            t, spc, ssr, ev, '  <<< FPU-DISABLED' if is_fpu else ''), flush=True)
        sig_last = sig
        sig_count = 1
    if is_fpu:
        fpu_count += 1
        if not fpu_dumped:
            fpu_dumped = True
            try:
                dump_fpu_moment(r)
            except Exception as e:
                print('fpu dump err:', e, flush=True)
    # 每 90 次停机检查主线程死活
    if fpu_count % 90 == 0 and fpu_count > 0 and fpu_dumped:
        try:
            ctx = c.read_mem(KT_MAIN + 0x9c, 16)
            if ctx[:3] == b'\xc0\xc0\xc0':
                print('!!! 主线程 8a2e KThread 已被擦除 (t=%.1fs)' % (time.time()-t0), flush=True)
                dead = True
                break
        except Exception:
            pass

print('=== 结束: 非桩异常签名数 %d, FPU 异常 %d, 主线程死亡=%s, 运行 %.0fs' % (
    len(events), fpu_count, dead, time.time()-t0), flush=True)
with open('death-capture.log', 'w') as f:
    for t, spc, ssr, ev, rep in events:
        f.write('%8.1f SPC=%08x SSR=%08x EXPEVT=%08x\n' % (t, spc, ssr, ev))
try:
    c.bp_del(VEC)
except Exception:
    pass
c.close()
