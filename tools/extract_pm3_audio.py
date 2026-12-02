#!/usr/bin/env python3
"""Export original PM3 audio (voice / SE / BGM) from both releases.

DC: plain files on the disc
    VOICE/*.WAV  PCM 8-bit 22050 Hz mono   (narration voice)
    TALK/*.WAV   Yamaha ADPCM, format 0x20 (character voice)
    EFC/*.WAV    PCM 16-bit 11025 Hz mono  (sound effects)
    SOUND/*.WAV  PCM 8-bit 22050 Hz mono
    MIDI/*.MID   background music

XP: Pm3w/PM3SYS0.FPA holds 77 raw (uncompressed) RIFF/WAVE entries
    (SE_* effects and SM_* sounds, PCM 16-bit 11025 Hz mono).
    Pm3w/Pm3tak1.fpa (457) and Pm3tak2.fpa (51) hold the 508 character
    voice lines as IMA ADPCM WAV entries (format tag 0x11).
    Unlike the image entries these are not ABP_ compressed, so they are
    sliced directly out of the archive.

Non-PCM WAVs are additionally converted to PCM (pcm_s16le) with ffmpeg
into <out>/dc_pcm/ and <out>/xp_pcm/ so they can be played by ordinary
players.

Usage:
    python3 tools/extract_pm3_audio.py
    python3 tools/extract_pm3_audio.py --no-convert
"""

import argparse
import csv
import glob
import io
import os
import struct
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_dc_disc import Disc  # noqa: E402
from extract_pm3xp_fpa import FPA  # noqa: E402

AUDIO_EXTS = (".WAV", ".MID")


def wav_format(blob):
    """Return (format_tag, channels, rate, bits) for a RIFF/WAVE blob."""
    if blob[:4] != b"RIFF" or blob[8:12] != b"WAVE":
        return None
    return struct.unpack_from("<HHIIHH", blob, 20)[0], \
        struct.unpack_from("<H", blob, 22)[0], \
        struct.unpack_from("<I", blob, 24)[0], \
        struct.unpack_from("<H", blob, 34)[0]


def write(path, blob):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(blob)


def pcm_convert(src, dst):
    """Convert any WAV to pcm_s16le with ffmpeg; return True on success."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    res = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-i", src, "-c:a", "pcm_s16le", dst],
        capture_output=True, text=True,
    )
    if res.returncode != 0:
        print(f"WARN: ffmpeg failed for {src}: {res.stderr.strip()}")
        return False
    return True


def extract_dc(src_dir, manifest, out_dir, convert):
    rows = [
        r for r in csv.DictReader(open(manifest))
        if r["type"] == "FILE" and r["path"].upper().endswith(AUDIO_EXTS)
    ]
    disc = Disc(src_dir)
    stats = {}
    converted = failed = 0
    for r in rows:
        path = r["path"]
        tmp = io.BytesIO()
        disc.file_at(int(r["lba"]), int(r["size"]), tmp)
        blob = tmp.getvalue()
        dest = os.path.join(out_dir, "dc", path)
        write(dest, blob)
        top = path.split("/")[0]
        stats[top] = stats.get(top, 0) + 1
        if not convert or not path.upper().endswith(".WAV"):
            continue
        info = wav_format(blob)
        if info is None or info[0] == 1:
            continue
        pcm_dest = os.path.join(out_dir, "dc_pcm", path[:-4] + ".wav")
        if pcm_convert(dest, pcm_dest):
            converted += 1
        else:
            failed += 1
    return len(rows), stats, converted, failed


def extract_xp(root, out_dir, convert):
    total = 0
    stats = {}
    converted = failed = 0
    for fn in sorted(glob.glob(os.path.join(root, "**", "*.[Ff][Pp][Aa]"),
                               recursive=True)):
        arc = FPA(fn)
        rel_dir = os.path.splitext(os.path.relpath(fn, root))[0]
        n = 0
        for name, typ, off in arc.entries:
            if typ != "WAV":
                continue
            a = arc.base + off
            if arc.data[a:a + 4] != b"RIFF":
                continue
            size = struct.unpack_from("<I", arc.data, a + 4)[0] + 8
            if size < 44 or a + size > len(arc.data):
                print(f"WARN: bad WAV entry {name} in {rel_dir}")
                continue
            dest = os.path.join(out_dir, "xp", rel_dir, name + ".wav")
            write(dest, arc.data[a:a + size])
            n += 1
            if not convert:
                continue
            info = wav_format(arc.data[a:a + size])
            if info is None or info[0] == 1:
                continue
            pcm_dest = os.path.join(out_dir, "xp_pcm", rel_dir, name + ".wav")
            if pcm_convert(dest, pcm_dest):
                converted += 1
            else:
                failed += 1
        if n:
            stats[rel_dir] = n
            total += n
    return total, stats, converted, failed


def write_index(out_dir, dc_total, dc_stats, dc_conv, dc_fail,
                xp_total, xp_stats, xp_conv, xp_fail):
    lines = [
        "# PM3 原版音频资源",
        "",
        "由 `tools/extract_pm3_audio.py` 从原版镜像/安装包导出，仅供本地参考。",
        "",
        "## DC 日文原版",
        "",
        "| 目录 | 数量 | 说明 |",
        "|---|---|---|",
    ]
    notes = {
        "VOICE": "语音（PCM 8-bit 22050 Hz 单声道）",
        "TALK": "角色语音（Yamaha ADPCM，已另存 PCM 版）",
        "EFC": "音效（PCM 16-bit 11025 Hz）",
        "SOUND": "音效/环境音（PCM 8-bit 22050 Hz）",
        "MIDI": "背景音乐（MIDI）",
    }
    for d in ("VOICE", "TALK", "EFC", "SOUND", "MIDI"):
        if d in dc_stats:
            lines.append(f"| {d}/ | {dc_stats[d]} | {notes[d]} |")
    lines += [
        f"| **合计** | **{dc_total}** | |",
        "",
        "## XP 繁中原版",
        "",
        "| 压缩包 | WAV 数量 |",
        "|---|---|",
    ]
    for d, n in sorted(xp_stats.items()):
        lines.append(f"| {d}.FPA | {n} |")
    lines += [
        f"| **合计** | **{xp_total}** |",
        "",
        "其中 `Pm3w/Pm3tak1.fpa`（457 条）与 `Pm3tak2.fpa`（51 条）是角色语音，",
        "共 508 条，格式为 IMA ADPCM（WAV format tag `0x11`）。",
        "其余 `SM_*` / `SE_*` 为音效与声音条目。",
        "",
        "## 说明",
        "",
        "- DC 的 `TALK/*.WAV` 是 Yamaha ADPCM（WAV format tag `0x20`）；",
        "  已转成 PCM 存到 `dc_pcm/`（同样目录结构）。",
        "- XP 的 `Pm3tak*.fpa` 语音是 IMA ADPCM；已转成 PCM 存到 `xp_pcm/`。",
        f"- DC 转换成功 {dc_conv} 个、失败 {dc_fail} 个；"
        f"XP 转换成功 {xp_conv} 个、失败 {xp_fail} 个。",
        "- 原始 WAV 保持字节不变，放在 `dc/`、`xp/`；PCM 版用于通用播放器。",
        "- XP 的 WAV 是 FPA 里的未压缩条目，直接按 RIFF 长度切出。",
    ]
    write(os.path.join(out_dir, "INDEX.md"),
          ("\n".join(lines) + "\n").encode("utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dc", default="reference/dc-game")
    ap.add_argument("--manifest", default="data/file_manifest.csv")
    ap.add_argument("--xp", default="reference/pm3winxp-extracted")
    ap.add_argument("--out", default="pm3source/audio")
    ap.add_argument("--no-convert", action="store_true",
                    help="skip the ffmpeg ADPCM -> PCM conversion")
    args = ap.parse_args()

    dc_total, dc_stats, dc_conv, dc_fail = extract_dc(
        args.dc, args.manifest, args.out, not args.no_convert)
    xp_total, xp_stats, xp_conv, xp_fail = extract_xp(
        args.xp, args.out, not args.no_convert)
    write_index(args.out, dc_total, dc_stats, dc_conv, dc_fail,
                xp_total, xp_stats, xp_conv, xp_fail)
    print(f"DC: {dc_total} files {dc_stats}, converted {dc_conv}, "
          f"failed {dc_fail}")
    print(f"XP: {xp_total} wav {xp_stats}, converted {xp_conv}, "
          f"failed {xp_fail}")
    print(f"index -> {os.path.join(args.out, 'INDEX.md')}")


if __name__ == "__main__":
    main()
