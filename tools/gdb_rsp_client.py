#!/usr/bin/env python3
"""极简 GDB RSP 客户端 —— 抓 flycast (SH4) 卡死现场。

针对 flycast core/debug/gdb_server.cpp 实现：
  - 连接成功后服务端会立刻中断模拟（agentInterrupt, 关 Dynarec 切解释器）。
  - 'g' 返回 59 个 u32（8 hex/个, little-endian），index 见 REG_NAMES。
  - 断点 Z0,addr,2（len 必须为 2，服务端写 trapa #0x20）。
  - 'm addr,len' 读内存（字节 hex）。'c' 后停止报告异步到达（$S05#...）。
  - 停机原因：'?'；S05=trapa/breakpoint, S0B(SIGSEGV)=TLB 保护, S05/S07/S04/S06/S08 对应异常。
"""
import socket, sys, time, os, re

REG_NAMES = [
    "r0","r1","r2","r3","r4","r5","r6","r7","r8","r9","r10","r11","r12","r13","r14","r15",
    "nextpc","pr","gbr","vbr","mach","macl","sr",
    "fpul","fpscr","fr0","fr1","fr2","fr3","fr4","fr5","fr6","fr7",
    "fr8","fr9","fr10","fr11","fr12","fr13","fr14","fr15",
    "ssr","spc",
    "r0b0","r1b0","r2b0","r3b0","r4b0","r5b0","r6b0","r7b0",
    "r0bk","r1bk","r2bk","r3bk","r4bk","r5bk","r6bk","r7bk",
]
IDX = {n: i for i, n in enumerate(REG_NAMES)}

class RspClient:
    def __init__(self, host="127.0.0.1", port=3263, verbose=False):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.sock.settimeout(None)
        self.buf = b""
        self.verbose = verbose
        self._detached = False

    def _recv_more(self, timeout=10.0):
        self.sock.settimeout(timeout)
        try:
            data = self.sock.recv(65536)
            if not data:
                raise ConnectionError("connection closed")
            self.buf += data
            return True
        except socket.timeout:
            return False

    def _read_packet(self, timeout=10.0):
        """读一个完整 $...#xx 包（跳过 '+'/'-' ack），返回 payload（已反转义）。"""
        deadline = time.time() + timeout
        while True:
            # 丢弃 ack
            while self.buf[:1] in (b"+", b"-"):
                if self.buf[:1] == b"+" and self.verbose:
                    print("[ack +]")
                self.buf = self.buf[1:]
            m = re.match(rb"\$([^\x24\x23]*)(?:#..)?", self.buf[:0])  # placeholder
            b = self.buf
            if b[:1] == b"$":
                end = b.find(b"#")
                if end != -1 and len(b) >= end + 3:
                    payload = b[1:end]
                    self.buf = b[end + 3:]
                    # 反转义 0x7d(}) 0x20
                    out = bytearray()
                    i = 0
                    while i < len(payload):
                        c = payload[i]
                        if c == 0x7D:
                            i += 1
                            c = payload[i] ^ 0x20
                        out.append(c)
                        i += 1
                    return bytes(out)
            if time.time() > deadline:
                raise TimeoutError("no packet within %.0fs" % timeout)
            self._recv_more(max(0.5, deadline - time.time()))

    def send_raw(self, data: bytes):
        self.sock.sendall(data)

    def cmd(self, payload: str, timeout=10.0) -> str:
        """发送命令包并返回回复 payload。"""
        if payload == "D":
            self._detached = True
        body = payload.encode()
        ck = sum(body) & 0xFF
        pkt = b"$" + body + b"#" + ("%02x" % ck).encode()
        self.send_raw(pkt)
        self.send_raw(b"+")  # 先发 ack（server 对 ack 容忍）
        return self._read_packet(timeout).decode("latin1")

    # ---- 高层操作 ----
    def halt_status(self):
        return self.cmd("?", 15)

    def read_regs(self):
        hexstr = self.cmd("g", 15)
        vals = []
        for i in range(0, len(hexstr) - 7, 8):
            chunk = hexstr[i:i+8]
            vals.append(int.from_bytes(bytes.fromhex(chunk), "little"))
        return vals

    def read_reg(self, idx):
        v = self.cmd("p%x" % idx, 10)
        if len(v) >= 8:
            return int.from_bytes(bytes.fromhex(v[:8]), "little")
        return None

    def read_mem(self, addr, length, chunk=1024):
        out = bytearray()
        a = addr
        remaining = length
        while remaining > 0:
            n = min(chunk, remaining)
            r = self.cmd("m%x,%x" % (a, n), 30)
            if r.startswith("E"):
                raise RuntimeError("read_mem E% err at 0x%x: %s" % (a, r))
            data = bytes.fromhex(r)
            out += data
            a += len(data)
            remaining -= len(data)
            if len(data) == 0:
                break
        return bytes(out)

    def write_mem(self, addr, data: bytes):
        hexdata = data.hex()
        return self.cmd("M%x,%x:%s" % (addr, len(data), hexdata), 30)

    def bp(self, addr):
        return self.cmd("Z0,%x,2" % addr, 10)

    def bp_del(self, addr):
        return self.cmd("z0,%x,2" % addr, 10)

    def cont(self, timeout=None):
        """继续执行；等待停机包到达（或超时返回 None）。"""
        body = b"c"
        ck = sum(body) & 0xFF
        self.send_raw(b"$" + body + b"#" + ("%02x" % ck).encode())
        self.send_raw(b"+")
        t = timeout if timeout is not None else 86400
        try:
            r = self._read_packet(t)
            return r.decode("latin1")
        except TimeoutError:
            return None

    def step(self):
        return self.cmd("s", 30)

    def close(self):
        """关闭连接。重要：连接建立后 flycast 已停机 CPU，断开不会自动恢复——
        必须先发 'D' (detach) 让 emu.start() 恢复模拟，否则模拟器永久卡死！"""
        if not self._detached:
            try:
                self.cmd("D", 5)
            except Exception:
                pass
        try:
            self.sock.close()
        except Exception:
            pass

def sh4_disasm_hint(client, pc, n=24):
    """抓 PC 附近原始指令码 + r0-r15/pr 值，供人工/离线分析。"""
    try:
        code = client.read_mem(pc, n * 2)
        words = [int.from_bytes(code[i:i+2], "little") for i in range(0, len(code), 2)]
        return code, words
    except Exception as e:
        print("read code failed:", e)
        return b"", []

def dump_regs(client):
    regs = client.read_regs()
    for name in ["r0","r1","r2","r3","r4","r5","r6","r7","r8","r9","r10","r11","r12","r13","r14","r15"]:
        print("%-6s= %08x" % (name, regs[IDX[name]]))
    for name in ["nextpc","pr","gbr","vbr","mach","macl","sr","ssr","spc"]:
        print("%-6s= %08x" % (name, regs[IDX[name]]))
    print("nextpc-reg15", "(栈帧附近)")
    return regs

def dump_mem_file(client, addr, length, path):
    data = client.read_mem(addr, length, chunk=2048)
    with open(path, "wb") as f:
        f.write(data)
    print("dumped 0x%x - 0x%x (%d bytes) -> %s" % (addr, addr + length, len(data), path))

def hexdump(data, base):
    for off in range(0, len(data), 16):
        row = data[off:off+16]
        hx = " ".join("%02x" % b for b in row)
        asc = "".join(chr(b) if 32 <= b < 127 else "." for b in row)
        print("%08x  %-47s  |%s|" % (base + off, hx, asc))

USAGE = """命令:
  ?                 停机原因
  regs              读全部 59 个寄存器
  reg <idx|name>    读单个寄存器
  m <addr> <len>    hexdump 内存
  dump <addr> <len> <file>   二进制 dump
  bp <addr> / bpd <addr>     设/删软件断点(len=2)
  c [timeout]       继续运行, 等停机包(默认 30s 超时)
  s                 单步
  code [n]          dump PC 附近 n 条指令原始码
  quit
"""

def main():
    host = "127.0.0.1"; port = 3263
    args = sys.argv[1:]
    if args and args[0] == "-h": host = args[1]
    if args and len(args) > 2 and args[0] == "-p": port = int(args[2])
    if len(args) >= 1 and args[0].isdigit(): port = int(args[0])
    cli = RspClient(host, port)
    print("connected %s:%d —— 服务端已自动中断模拟" % (host, port))
    try:
        print("halt status:", cli.halt_status())
    except Exception as e:
        print("halt query failed:", e)

    if len(sys.argv) > 1 and sys.argv[1] == "auto":
        # 自动抓现场: regs + PC 附近指令 + 全 RAM dump 可选
        regs = dump_regs(cli)
        pc = regs[IDX["nextpc"]]
        code, words = sh4_disasm_hint(cli, pc, 16)
        print("PC=%08x code words:" % pc, " ".join("%04x" % w for w in words))
        return

    print(USAGE)
    while True:
        try:
            line = input("rsp> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line: continue
        parts = line.split()
        try:
            if parts[0] == "quit" or parts[0] == "q":
                break
            elif parts[0] == "?":
                print(cli.halt_status())
            elif parts[0] == "regs":
                dump_regs(cli)
            elif parts[0] == "reg":
                a = parts[1]
                idx = IDX.get(a, int(a, 0))
                print("%s = %08x" % (a, cli.read_reg(idx) or 0))
            elif parts[0] == "m":
                addr = int(parts[1], 0); ln = int(parts[2], 0)
                hexdump(cli.read_mem(addr, ln), addr)
            elif parts[0] == "dump":
                dump_mem_file(cli, int(parts[1], 0), int(parts[2], 0), parts[3])
            elif parts[0] == "bp":
                print(cli.bp(int(parts[1], 0)))
            elif parts[0] == "bpd":
                print(cli.bp_del(int(parts[1], 0)))
            elif parts[0] == "c":
                t = float(parts[1]) if len(parts) > 1 else 30.0
                print("continue...", flush=True)
                r = cli.cont(t)
                print("halted:", r if r else "(timeout, 仍在运行)")
            elif parts[0] == "s":
                print("step:", cli.step())
            elif parts[0] == "code":
                regs = cli.read_regs()
                pc = regs[IDX["nextpc"]]
                n = int(parts[1]) if len(parts) > 1 else 16
                code, words = sh4_disasm_hint(cli, pc, n)
                print("PC=%08x" % pc)
                for i, w in enumerate(words):
                    print("%08x: %04x" % (pc + i * 2, w))
            else:
                print(USAGE)
        except Exception as e:
            print("ERR:", e)
    cli.close()

if __name__ == "__main__":
    main()
