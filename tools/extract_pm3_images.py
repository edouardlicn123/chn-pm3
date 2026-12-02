#!/usr/bin/env python3
"""Extract image assets from the original PM3 sources into pm3source/pics.

Sources:
  Dreamcast (original JP disc): reference/dc-game CUE/BIN + data/file_manifest.csv
  Windows XP (official zh-Hant): reference/pm3winxp-extracted FPA archives

Output:
  <out>/dc/<original path>          BMP kept as-is; GDT with a BMP payload at +8
                                    is written as .bmp; AGP_/WIC/PVR kept raw.
                                    WBD/WPC/WMP containers are also unpacked
                                    into embedded AGP_ `.gdt` files.
  <out>/xp/<archive>/<NAME>.<TYPE>  raw FPA entry (WIC entries are also
                                    decompressed to <NAME>.wic.dec.bin).
  <out>/decoded/<dc|xp>/<path>.png  every AGP_ bitmap decoded to PNG.
  <out>/INDEX.md                    counts, formats and decoding status.

Usage:
    python3 tools/extract_pm3_images.py [--out pm3source/pics] [--decode-only]
"""

import argparse
import csv
import glob
import io
import os
import struct
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TOOLS)

from extract_dc_disc import Disc  # noqa: E402
from extract_dc_evx import decompress  # noqa: E402
from extract_pm3xp_fpa import FPA  # noqa: E402

DC_IMAGE_EXTS = (".BMP", ".GDT", ".WIC", ".PVR", ".WBD", ".WPC", ".WMP")
DC_CONTAINER_EXTS = (".WBD", ".WPC", ".WMP")
XP_IMAGE_TYPES = ("GDT", "WBD", "WPC", "WMP", "WIC", "PVR")


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def extract_dc(src_dir, manifest, out_dir):
    rows = [
        r for r in csv.DictReader(open(manifest))
        if r["type"] == "FILE" and r["path"].upper().endswith(DC_IMAGE_EXTS)
    ]
    disc = Disc(src_dir)
    stats = {"BMP": 0, "GDT": 0, "GDT_BMP": 0, "WIC": 0, "PVR": 0,
             "WBD": 0, "WPC": 0, "WMP": 0}
    img_stats = {}
    total = 0
    for r in rows:
        path, size, lba = r["path"], int(r["size"]), int(r["lba"])
        tmp = io.BytesIO()
        disc.file_at(lba, size, tmp)
        buf = tmp.getvalue()
        ext = path.rsplit(".", 1)[-1].upper()
        if ext == "GDT":
            # Some .GDT files are an 8-byte wrapper around a standard BMP.
            if buf[8:10] == b"BM":
                dest = os.path.join(out_dir, "dc", path[:-4] + ".bmp")
                write(dest, buf[8:])
                stats["GDT_BMP"] += 1
            else:
                dest = os.path.join(out_dir, "dc", path)
                write(dest, buf)
                stats["GDT"] += 1
        elif ext in ("WBD", "WPC", "WMP"):
            # Container holding one or more full AGP_ bitmaps, same layout as
            # the XP-side WBD0/WPC0/WMP0 archives.
            dest = os.path.join(out_dir, "dc", path)
            write(dest, buf)
            emit_images(buf, os.path.join(out_dir, "dc", os.path.splitext(path)[0]),
                        img_stats, "dc")
            stats[ext] += 1
        else:
            dest = os.path.join(out_dir, "dc", path)
            write(dest, buf)
            stats[ext] += 1
        total += 1
    return stats, total, img_stats


def agp_dims(blob, j):
    """Return (w, h, bpp) if blob[j:] looks like a plausible AGP_ header."""
    if blob[j:j + 4] != b"AGP_" or j + 12 > len(blob):
        return None
    w = struct.unpack_from("<H", blob, j + 4)[0]
    h = struct.unpack_from("<H", blob, j + 6)[0]
    bpp = struct.unpack_from("<I", blob, j + 8)[0]
    if 0 < w <= 2048 and 0 < h <= 2048 and bpp in (8, 24, 536):
        return w, h, bpp
    return None


class _BitReader:
    """MSB-first 32-bit bit reader used by the AGP_ RLE codec."""

    def __init__(self, data, pos):
        self.data = data
        self.pos = pos
        self.buf = struct.unpack_from("<I", data, pos)[0]
        self.pos += 4
        self.bits = 32

    def bit(self):
        b = (self.buf >> 31) & 1
        self.buf = (self.buf << 1) & 0xFFFFFFFF
        self.bits -= 1
        if self.bits == 0:
            self.buf = struct.unpack_from("<I", self.data, self.pos)[0]
            self.pos += 4
            self.bits = 32
        return b

    def value(self, n):
        v = 0
        for _ in range(n):
            v = (v << 1) | self.bit()
        return v


def _decode_symbol(br):
    if br.bit() == 0:
        return br.value(3)
    if br.bit() == 0:
        return br.value(4) + 8
    return br.value(6) + 24


def _decode_len(br):
    """Return (value, escaped). Mirrors the codec's prefix-coded length field."""
    if br.bit() == 0:
        return br.bit(), 0
    if br.bit() == 0:
        return br.value(3) + 2, 0
    if br.bit() == 0:
        return br.value(5) + 10, 0
    if br.bit() == 0:
        return br.value(7) + 42, 0
    if br.bit() == 0:
        return br.value(8) + 170, 0
    if br.bit() == 0:
        return br.value(8), 1
    return br.value(16), 1


def _decode_rle(blob, pos, w, h, table_stride):
    """Decode an AGP_ RLE body into a top-down 8bpp index buffer."""
    count = struct.unpack_from("<H", blob, pos)[0]
    pos += 2
    table = []
    for _ in range(count):
        b0 = struct.unpack_from("<b", blob, pos)[0]
        b1 = blob[pos + 1]
        pos += 2
        table.append(b0 - b1 * table_stride)
    br = _BitReader(blob, pos)
    out = bytearray(w * h)
    pattern = bytearray(65536)
    for y in range(256):
        row = y << 8
        for x in range(256):
            pattern[row + x] = (x + y) & 0xFF
    for row in range(h):
        pos = row * w
        last = 0
        x = 0
        while x < w:
            if br.bit() == 1:
                sym = _decode_symbol(br)
                val, _ = _decode_len(br)
                cnt = (val + 3) & 0xFFFF
                x += cnt
                src = pos + table[sym]
                for k in range(cnt):
                    if 0 <= src + k < len(out) and pos + k < len(out):
                        out[pos + k] = out[src + k]
                pos += cnt
            else:
                val, escaped = _decode_len(br)
                if escaped:
                    nv = val & 0xFF
                    base = last << 8
                    for k in range(255, 0, -1):
                        pattern[base + k] = pattern[base + k - 1]
                    pattern[base] = nv
                    last = nv
                    out[pos] = nv
                else:
                    nv = val & 0xFFFF
                    base = last << 8
                    idx = base + nv
                    pix = pattern[idx] if 0 <= idx < 65536 else 0
                    last = pix
                    for k in range(nv):
                        if idx - k - 1 >= 0:
                            pattern[idx - k] = pattern[idx - k - 1]
                    pattern[base] = pix
                    out[pos] = pix
                pos += 1
                x += 1
    return out


def _rgb555(word, flag):
    """Convert a 16-bit palette word to the game's stored byte order."""
    b2 = ((word & 0x1F) << 3) & 0xFF
    b0 = ((word >> 2) & 0xF8) & 0xFF
    b1 = ((word >> 8) & 0xFC) & 0xFF if flag else ((word >> 7) & 0xF8) & 0xFF
    return b0, b1, b2


def decode_agp(blob):
    """Decode an AGP_ bitmap.

    Returns (mode, w, h, data, palette); mode is "P" for 8bpp or "RGB" for
    24bpp. Type 0 (8bpp, indexed) is stored as a bottom-up DIB; type 2 is a
    24bpp image whose indices are mapped through per-16x16-tile palettes.
    """
    j = blob.find(b"AGP_")
    if j < 0:
        raise ValueError("AGP_ signature not found")
    w, h = struct.unpack_from("<HH", blob, j + 4)
    bpp = blob[j + 8]
    typ = blob[j + 9]
    if typ == 0 and bpp == 8:
        return _decode_type0(blob, j, w, h)
    if typ == 2 and bpp == 24:
        return _decode_type2(blob, j, w, h)
    raise ValueError(f"unsupported AGP bpp={bpp} type={typ}")


def _decode_type0(blob, j, w, h):
    pcount = struct.unpack_from("<H", blob, j + 0xC)[0]
    pos = j + 0x18
    pal = []
    for _ in range(pcount):
        r, g, b = blob[pos:pos + 3]
        pal.append((r, g, b))
        pos += 3
    pal += [(0, 0, 0)] * (256 - len(pal))
    stride = (w + 3) & ~3
    idx = _decode_rle(blob, pos, w, h, -stride)
    return "P", w, h, bytes(idx), [c for rgb in pal for c in rgb]


def _decode_type2(blob, j, w, h):
    flag = blob[j + 0xE]
    base = struct.unpack_from("<H", blob, j + 0x12)[0]
    n_a = struct.unpack_from("<H", blob, j + 0x18)[0]
    n_b = struct.unpack_from("<H", blob, j + 0x1A)[0]
    tile_off = j + 0x1C
    pos = tile_off + 2 * n_a * n_b
    n_pal = struct.unpack_from("<H", blob, pos)[0]
    pos += 2
    total = struct.unpack_from("<I", blob, pos)[0]
    pos += 4
    colors = bytearray(total * 4)
    pal_offsets = []
    ci = 0
    for _ in range(n_pal):
        cnt = struct.unpack_from("<H", blob, pos)[0]
        pos += 2
        pal_offsets.append(ci)
        for _ in range(cnt):
            word = struct.unpack_from("<H", blob, pos)[0]
            pos += 2
            colors[ci * 4:ci * 4 + 3] = bytes(_rgb555(word, flag))
            ci += 1
    if base:
        idx = _decode_rle(blob, pos, w, h, w)
    else:
        idx = blob[pos:pos + w * h]
    tiles = [struct.unpack_from("<H", blob, tile_off + 2 * i)[0]
             for i in range(n_a * n_b)]
    # Per-bank 8-bit lookup tables; the stored triple is (B, G, R) so the
    # PIL image needs the channels reversed.
    bank_tabs = []
    for off in pal_offsets:
        rt = bytearray(256)
        gt = bytearray(256)
        bt = bytearray(256)
        for i in range(256):
            c = (off + i) * 4
            if c + 2 < len(colors):
                rt[i], gt[i], bt[i] = colors[c + 2], colors[c + 1], colors[c]
        bank_tabs.append((bytes(rt), bytes(gt), bytes(bt)))
    red = bytearray(w * h)
    green = bytearray(w * h)
    blue = bytearray(w * h)
    for y in range(h):
        tile_row = (y // 16) * n_a
        row = y * w
        for x in range(0, w, 16):
            bank = tiles[tile_row + (x // 16)]
            if bank >= len(bank_tabs):
                continue
            seg = bytes(idx[row + x:row + x + 16])
            n = len(seg)
            rt, gt, bt = bank_tabs[bank]
            red[row + x:row + x + n] = seg.translate(rt)
            green[row + x:row + x + n] = seg.translate(gt)
            blue[row + x:row + x + n] = seg.translate(bt)
    rgb = bytearray(w * h * 3)
    rgb[0::3] = red
    rgb[1::3] = green
    rgb[2::3] = blue
    return "RGB", w, h, bytes(rgb), None


def decode_agp_tree(out_dir):
    """Decode every extracted .gdt under dc/ and xp/ into decoded/<side>/*.png."""
    from PIL import Image

    stats = {}
    failures = []
    for side in ("dc", "xp"):
        src_root = os.path.join(out_dir, side)
        if not os.path.isdir(src_root):
            continue
        files = set()
        for pat in ("**/*.gdt", "**/*.GDT"):
            files.update(glob.glob(os.path.join(src_root, pat), recursive=True))
        for fn in sorted(files):
            rel = os.path.relpath(fn, src_root)
            dest = os.path.join(out_dir, "decoded", side,
                                os.path.splitext(rel)[0] + ".png")
            try:
                mode, w, h, data, pal = decode_agp(open(fn, "rb").read())
                if mode == "P":
                    img = Image.new("P", (w, h))
                    img.putdata(list(data))
                    img.putpalette(pal)
                else:
                    img = Image.frombytes("RGB", (w, h), data)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                img.save(dest)
                stats[side] = stats.get(side, 0) + 1
            except (ValueError, IndexError, struct.error) as exc:
                failures.append((side, rel, str(exc)))
    return stats, failures


def emit_images(blob, base_path, stats, tag):
    """Write normalized image payloads: BMP wrapper -> .bmp, AGP_ -> .gdt."""
    if blob[8:10] == b"BM":
        write(base_path + ".bmp", blob[8:])
        stats[(tag, "bmp")] = stats.get((tag, "bmp"), 0) + 1
        return 1
    hits = []
    j = 0
    while True:
        j = blob.find(b"AGP_", j)
        if j < 0:
            break
        if agp_dims(blob, j):
            hits.append(j)
        j += 4
    for n, j in enumerate(hits):
        start = j - 8 if j >= 8 else 0
        end = hits[n + 1] - 8 if n + 1 < len(hits) else len(blob)
        suffix = "" if n == 0 else f".{n + 1}"
        write(f"{base_path}{suffix}.gdt", blob[start:end])
        stats[(tag, "gdt")] = stats.get((tag, "gdt"), 0) + 1
    return len(hits)


def extract_xp(root, out_dir):
    archives = sorted(glob.glob(os.path.join(root, "**", "*.fpa"), recursive=True)
                      + glob.glob(os.path.join(root, "**", "*.FPA"), recursive=True))
    archives = sorted(set(archives))
    raw_stats = {}
    img_stats = {}
    total = 0
    for fn in archives:
        arc = FPA(fn)
        entries = sorted(arc.entries, key=lambda e: e[2])
        # Keep the archive's relative location so same-named archives (e.g.
        # INST.FPA at the root and under Pm3w/) do not overwrite each other.
        tag = os.path.splitext(os.path.relpath(fn, root))[0]
        for i, (name, typ, off) in enumerate(entries):
            if typ not in XP_IMAGE_TYPES:
                continue
            start = arc.base + off
            end = arc.base + entries[i + 1][2] if i + 1 < len(entries) else len(arc.data)
            blob = arc.data[start:end]
            base_path = os.path.join(out_dir, "xp", tag, name)
            raw_stats[(tag, typ)] = raw_stats.get((tag, typ), 0) + 1
            total += 1
            if typ == "GDT":
                emit_images(blob, base_path, img_stats, tag)
                continue
            write(f"{base_path}.{typ}", blob)
            if typ in ("WBD", "WPC", "WMP"):
                emit_images(blob, base_path, img_stats, tag)
            elif typ == "WIC" and blob[:4] == b"ABP_":
                exp = struct.unpack_from("<I", blob, 4)[0]
                try:
                    raw = decompress(blob, expected=exp)
                    write(f"{base_path}.wic.dec.bin", raw)
                except ValueError as exc:
                    print(f"WARN: {tag}/{name}.WIC decompress failed: {exc}")
    return raw_stats, img_stats, total


def write_index(out_dir, dc_stats, dc_total, raw_stats, img_stats, xp_total,
                decoded, failures):
    lines = [
        "# PM3 原版图片资源",
        "",
        "由 `tools/extract_pm3_images.py` 从原版镜像/安装包提取，仅供本地参考，勿提交。",
        "",
        "## DC 日文原版",
        "",
        "| 格式 | 数量 | 说明 |",
        "|---|---|---|",
        f"| BMP | {dc_stats['BMP']} | 标准 Windows BMP，可直接查看 |",
        f"| GDT(BMP) | {dc_stats['GDT_BMP']} | GDT 外壳去掉 8 字节头后为标准 BMP，已存为 .bmp |",
        f"| GDT(AGP_) | {dc_stats['GDT']} | 私有 AGP_ 位图，已解码为 PNG（`decoded/dc/`） |",
        f"| WBD / WPC / WMP | {dc_stats['WBD'] + dc_stats['WPC'] + dc_stats['WMP']} | "
        "图片容器，内部嵌有完整 AGP_ 位图（已拆出为 `.gdt`） |",
        f"| WIC | {dc_stats['WIC']} | 私有 WIC0 动画容器，暂未解码 |",
        f"| PVR | {dc_stats['PVR']} | Dreamcast PowerVR 纹理 |",
        f"| **合计** | **{dc_total}** | |",
        "",
        "### DC 容器内拆出的图片",
        "",
        "| 容器 | .gdt (AGP_) | .bmp |",
        "|---|---|---|",
        f"| WBD / WPC / WMP | {img_stats.get(('dc', 'gdt'), 0)} | "
        f"{img_stats.get(('dc', 'bmp'), 0)} |",
        "",
        "## XP 繁中原版",
        "",
        "| 压缩包（相对路径） | 类型 | 数量 |",
        "|---|---|---|",
    ]
    for (tag, typ), n in sorted(raw_stats.items()):
        lines.append(f"| {tag} | {typ} | {n} |")
    lines += [
        f"| **合计** | | **{xp_total}** |",
        "",
        "### 从 XP 容器中拆出的图片",
        "",
        "| 压缩包 | .gdt (AGP_) | .bmp |",
        "|---|---|---|",
    ]
    tags = sorted({t for t, _ in img_stats if t != "dc"})
    for tag in tags:
        lines.append(f"| {tag} | {img_stats.get((tag, 'gdt'), 0)} | "
                     f"{img_stats.get((tag, 'bmp'), 0)} |")
    lines += [
        "",
        "XP 类型说明：",
        "",
        "- `GDT`：AGP_ 私有位图容器（与 DC 同格式），直接规范化为 `.gdt`/`.bmp`。",
        "- `WBD` / `WPC` / `WMP`：`WBD0`/`WPC0`/`WMP0` 容器，内部嵌有完整的",
        "  GDT 图片（已拆出为同名 `.gdt`）；同时保留原始容器文件。",
        "- `WIC`：ABP_ 包裹的 `WIC0` 动画容器，另存有 `.dec.bin` 解压结果。",
        "- 所有 AGP_ 位图均已解码为 PNG，见下节；BMP 可直接查看。",
        "",
        "## 已解码图片（PNG）",
        "",
        "AGP_ 私有格式已完全解码，按原相对路径输出到 `decoded/<dc|xp>/`：",
        "",
        "| 来源 | 已解码 | 失败 |",
        "|---|---|---|",
        f"| DC | {decoded.get('dc', 0)} | {sum(1 for s, _, _ in failures if s == 'dc')} |",
        f"| XP | {decoded.get('xp', 0)} | {sum(1 for s, _, _ in failures if s == 'xp')} |",
        "",
        "AGP_ 说明（逆向自 `CDMENU.exe` / `PM3WIN.exe`）：",
        "",
        "- 类型 0（8bpp）：调色板 + 符号表 + MSB-first 位流 RLE。",
        "- 类型 2（24bpp）：按 16×16 瓦片选择子调色板，像素为 8bpp 索引；",
        "  子块数据可能为原样索引或同一套 RLE（由 `AGP+0x12` 标志决定）。",
        "- 解码器实现见 `tools/extract_pm3_images.py`（`decode_agp`）。",
        "",
    ]
    if failures:
        lines += ["未解码（供排查）：", ""]
        lines += [f"- {side}/{rel}: {err}" for side, rel, err in failures]
        lines.append("")
    write(os.path.join(out_dir, "INDEX.md"), "\n".join(lines).encode("utf-8"))


def main():
    root = os.path.dirname(TOOLS)
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(root, "pm3source", "pics"))
    ap.add_argument("--dc", default=os.path.join(root, "reference", "dc-game"))
    ap.add_argument("--xp", default=os.path.join(root, "reference", "pm3winxp-extracted"))
    ap.add_argument("--manifest", default=os.path.join(root, "data", "file_manifest.csv"))
    ap.add_argument("--decode-only", action="store_true",
                    help="skip disc/archive extraction; only decode existing .gdt")
    args = ap.parse_args()

    if args.decode_only:
        decoded, failures = decode_agp_tree(args.out)
        for side, rel, err in failures:
            print(f"WARN: {side}/{rel}: {err}")
        print(f"decoded: {decoded}, failures: {len(failures)}")
        return

    dc_stats, dc_total, dc_img_stats = extract_dc(args.dc, args.manifest, args.out)
    raw_stats, img_stats, xp_total = extract_xp(args.xp, args.out)
    img_stats.update(dc_img_stats)
    decoded, failures = decode_agp_tree(args.out)
    write_index(args.out, dc_stats, dc_total, raw_stats, img_stats, xp_total,
                decoded, failures)
    for side, rel, err in failures:
        print(f"WARN: {side}/{rel}: {err}")
    print(f"DC: {dc_total} files {dc_stats}, "
          f"embedded {dc_img_stats.get(('dc', 'gdt'), 0)} gdt / "
          f"{dc_img_stats.get(('dc', 'bmp'), 0)} bmp")
    print(f"XP: {xp_total} raw entries, "
          f"{sum(v for (t, k), v in img_stats.items() if k == 'gdt' and t != 'dc')} gdt, "
          f"{sum(v for (t, k), v in img_stats.items() if k == 'bmp' and t != 'dc')} bmp")
    print(f"decoded: {decoded}, failures: {len(failures)}")
    print(f"index -> {os.path.join(args.out, 'INDEX.md')}")


if __name__ == "__main__":
    main()
