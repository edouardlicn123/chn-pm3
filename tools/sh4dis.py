#!/usr/bin/env python3
"""解析 flycast sh4_opcode_list.cpp 生成 SH4 反汇编器，解码 refill handler"""
import re, struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

SRC = ROOT / 'work/tmp/gdb-build/flycast/core/hw/sh4/sh4_opcode_list.cpp'
txt = open(SRC).read()

MASKS = {}
for m in re.finditer(r'#define\s+(Mask_\w+)\s+(0x[0-9a-fA-F]{4})', txt):
    MASKS[m.group(1)] = int(m.group(2), 16)

# 行格式: {<id> ,i0000_0000_0011_1000   ,Mask_none      ,0x0038 ,Normal         ,"ldtlb"  ,1,1,CO,2}
entries = []
for m in re.finditer(r'\{(?:(0x[0-9a-fA-F]+|\d+))\s*,\s*i([^,\s]+)\s*,\s*(Mask_\w+)\s*,\s*(0x[0-9a-fA-F]{4})\s*,\s*\w+\s*,\s*"([^"]+)"', txt):
    maskname, opc, name = m.group(3), int(m.group(4), 16), m.group(5)
    mask = MASKS.get(maskname, 0xFFFF)
    entries.append((mask, opc, name))

# 校验 opcode 与 fixed 一致性（多数行 opc==fixed）
def disasm_word(w):
    for mask, fixed, name in entries:
        if (w & mask) == fixed:
            return name
    return '???(%04x)' % w

# 简单操作数辅助（mov.l @(disp,PC) 计算）
def decode(code_bytes, base):
    out = []
    for i in range(0, len(code_bytes), 2):
        w = struct.unpack_from('<H', code_bytes, i)[0]
        addr = base + i
        name = disasm_word(w)
        extra = ''
        if 'PCdisp' in name or 'pc' in name.lower():
            pass
        # mov.l @(disp,PC) = 1101nnnndddddddd / mov.w = 1001...
        if (w >> 12) == 0xD:
            disp = w & 0xFF
            extra = '-> [%08X]=%08X' % ((addr + 4 + disp * 4) & ~3,
                struct.unpack_from('<I', code_bytes + b'\0'*0, 0)[0] if False else 0)
        out.append((addr, w, name, extra))
    return out

# 手动计算 PC 相对 literal
def disasm_full(code_bytes, base):
    res = []
    for i in range(0, len(code_bytes), 2):
        w = struct.unpack_from('<H', code_bytes, i)[0]
        addr = base + i
        name = disasm_word(w)
        note = ''
        if (w >> 12) in (0xD, 0x9, 0xC):
            kind = {0xD: ('mov.l', 4), 0x9: ('mov.w', 2), 0xC: ('???', 2)}[w >> 12]
            if (w >> 12) == 0xC:
                kind = ('mov.b GBR', 1) if (w >> 8) == 0xC0 else \
                       ('mov.w GBR', 2) if (w >> 8) == 0xC1 else \
                       ('mov.l GBR', 4) if (w >> 8) == 0xC2 else (None, None)
            if kind[0]:
                disp = w & 0xFF
                tgt = addr + 4 + disp * kind[1]
                note = 'lit@%08X' % tgt
        res.append((addr, w, name, note))
    return res

code = open(ROOT / 'work/dbg/refill-handler-8c0124f0.bin', 'rb').read()
print('== refill handler disasm (flycast opcode table) ==')
lit = {}
for addr, w, name, note in disasm_full(code, 0x8C0124F0):
    print('%08X: %04X  %-28s %s' % (addr, w, name, note))
    if note.startswith('lit@'):
        lit[int(note[4:], 16)] = addr
