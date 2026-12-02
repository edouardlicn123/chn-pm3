#!/usr/bin/env python3
"""从 UDP 输出的 GDI 里按 ISO9660 读回指定文件，验证替换/新增是否生效。

用法:
    python3 verify_replace.py <GDI目录> <ISO相对路径> [--expect-mark <前N字节标记>]

原理:
    GDI 数据轨是 MODE1/2352，每个扇区前 16 字节是扇区头，用户数据在 [16:2064]。
    ISO9660 逻辑块号 n 对应 FAD = GD_START_LBA(45000) + n；按 disc.gdi 的
    各数据轨 [lba, lba+扇区数) 把 FAD 映射到具体 track 文件 + 物理偏移。
"""
from __future__ import annotations

import argparse
import os
import struct
import sys

SECTOR_RAW = 2352
USER_OFFSET = 16
USER_SIZE = 2048
GD_START_LBA = 45000


class Track:
    def __init__(self, lba: int, kind: int, ssize: int, name: str, root: str):
        self.lba = lba
        self.kind = kind          # 4 = 数据(MODE1), 0 = 音轨
        self.ssize = ssize
        self.name = name
        self.path = os.path.join(root, name)
        self.sectors = (os.path.getsize(self.path) // ssize) if os.path.isfile(self.path) else 0

    def __repr__(self) -> str:
        return f"Track(lba={self.lba}, kind={self.kind}, name={self.name}, sectors={self.sectors})"


def parse_gdi(gdi_dir: str) -> tuple[list[Track], str]:
    gdi_path = os.path.join(gdi_dir, "disc.gdi")
    if not os.path.isfile(gdi_path):
        raise SystemExit(f"找不到 {gdi_path}")
    tracks: list[Track] = []
    with open(gdi_path, "r", encoding="utf-8", errors="replace") as fh:
        lines = [ln.strip() for ln in fh if ln.strip()]
    # 第一行是轨数
    for ln in lines[1:]:
        parts = ln.split()
        if len(parts) < 5:
            continue
        lba, kind, ssize = int(parts[1]), int(parts[2]), int(parts[3])
        name = parts[4]
        tracks.append(Track(lba, kind, ssize, name, gdi_dir))
    return tracks, gdi_path


class GdiIso:
    def __init__(self, gdi_dir: str):
        self.tracks, self.gdi_path = parse_gdi(gdi_dir)
        self._handles: dict[str, object] = {}

    def _fh(self, t: Track):
        if t.name not in self._handles:
            self._handles[t.name] = open(t.path, "rb")
        return self._handles[t.name]

    def close(self) -> None:
        for fh in self._handles.values():
            fh.close()
        self._handles.clear()

    def read_fad(self, fad: int) -> bytes:
        """按绝对 FAD/LBA 读一个 2048 B ISO 用户数据块。

        GD-ROM 的 ISO9660 目录项 extent 字段直接存绝对 FAD（root extent 通常
        为 45020），不是相对卷起点的逻辑块号，因此不能额外加 GD_START_LBA。
        """
        for t in self.tracks:
            if t.kind != 4 or t.sectors == 0:
                continue
            if t.lba <= fad < t.lba + t.sectors:
                off = (fad - t.lba) * t.ssize + USER_OFFSET
                fh = self._fh(t)
                fh.seek(off)
                data = fh.read(USER_SIZE)
                if len(data) != USER_SIZE:
                    raise IOError(f"扇区读取不完整: {t.name}@{fad}")
                return data
        raise KeyError(f"FAD {fad} 不在任何数据轨内")

    def read_logical(self, block: int) -> bytes:
        """按相对卷起点的逻辑块号读（PVD 固定为块 16）。"""
        return self.read_fad(GD_START_LBA + block)

    def read_extent(self, start_fad: int, length: int) -> bytes:
        out = bytearray()
        n = (length + USER_SIZE - 1) // USER_SIZE
        for i in range(n):
            out += self.read_fad(start_fad + i)
        return bytes(out[:length])

    def dir_records(self, start_fad: int, length: int):
        """产出 (name, extent_fad, data_len, is_dir)。"""
        data = self.read_extent(start_fad, length)
        pos = 0
        while pos < len(data):
            rec_len = data[pos]
            if rec_len == 0:
                # 跳到本 2048 块的末尾
                pos = ((pos // USER_SIZE) + 1) * USER_SIZE
                continue
            rec = data[pos:pos + rec_len]
            if len(rec) < 34:
                break
            extent = struct.unpack_from("<I", rec, 2)[0]
            size = struct.unpack_from("<I", rec, 10)[0]
            flags = rec[25]
            name_len = rec[32]
            raw_name = rec[33:33 + name_len]
            name = raw_name.decode("ascii", errors="replace")
            # ISO9660 Level1 目录名 "." / ".."
            if name not in ("\x00", "\x01"):
                yield name, extent, size, bool(flags & 0x02)
            pos += rec_len

    def root_record(self) -> tuple[int, int]:
        pvd = self.read_logical(16)
        if pvd[0] != 1 or pvd[1:6] != b"CD001":
            raise IOError("不是 ISO9660 PVD (逻辑块 16)")
        rec = pvd[156:156 + 34]
        return struct.unpack_from("<I", rec, 2)[0], struct.unpack_from("<I", rec, 10)[0]

    def find(self, relpath: str):
        """返回 (extent_lba, size)，找不到返回 None。"""
        start, size = self.root_record()
        parts = [p for p in relpath.replace("\\", "/").split("/") if p]
        for i, part in enumerate(parts):
            found = None
            for name, ext, sz, is_dir in self.dir_records(start, size):
                base = name.split(";")[0].rstrip(".")
                if base.upper() == part.upper():
                    found = (ext, sz, is_dir)
                    break
            if found is None:
                return None
            ext, sz, is_dir = found
            if i == len(parts) - 1:
                return (ext, sz)
            if not is_dir:
                return None
            start, size = ext, sz
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("gdi_dir", help="含 disc.gdi 的输出目录")
    ap.add_argument("relpath", help="ISO 内的相对路径，如 EVX/1END.EVX")
    ap.add_argument("--expect-mark", help="期望的文件开头字节串")
    ap.add_argument("--expect-size", type=int, default=None, help="期望的文件大小")
    ap.add_argument("--dump-bytes", type=int, default=0, help="打印文件开头 N 字节")
    args = ap.parse_args()

    iso = GdiIso(args.gdi_dir)
    try:
        print("disc.gdi 数据轨:")
        for t in iso.tracks:
            print("  ", t)
        hit = iso.find(args.relpath)
        if hit is None:
            print(f"FAIL: ISO 中找不到 {args.relpath}")
            return 1
        ext, size = hit
        print(f"\n找到 {args.relpath}: extent FAD/LBA {ext:,}, 大小 {size:,} B")
        data = iso.read_extent(ext, min(size, 4096))
        print("开头 32 字节:", data[:32].hex(), repr(data[:32]))

        ok = True
        if args.expect_mark is not None:
            mark = args.expect_mark.encode() if isinstance(args.expect_mark, str) else args.expect_mark
            match = data.startswith(mark)
            print(f"标记匹配: {match}  (期望前 {len(mark)} 字节)")
            ok &= match
        if args.expect_size is not None:
            match = size == args.expect_size
            print(f"大小匹配: {match}  (期望 {args.expect_size:,}, 实际 {size:,})")
            ok &= match
        if args.dump_bytes:
            print("内容预览:", repr(data[:args.dump_bytes]))
        print("\nRESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    finally:
        iso.close()


if __name__ == "__main__":
    sys.exit(main())
