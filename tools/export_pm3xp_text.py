#!/usr/bin/env python3
"""Export Traditional-Chinese strings from extracted PM3 XP EVX0 tables.

Input : reference/pm3xp-text/*.EVX.bin  (from tools/extract_pm3xp_fpa.py)
Output: data/text/pm3xp_text.jsonl      (normalized, one record per string)
        reference/pm3xp-text/*.EVX.txt  (human-readable)

EVX0 is a null-separated string table.  Big5 is the primary encoding,
with cp950 / big5hkscs as fallbacks.  Control bytes are preserved in
`text` and escaped in `text_display`.
"""

import glob
import json
import os
import re
from pathlib import Path

CJK = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


def decode_big5(seg):
    for enc in ("big5", "cp950", "big5hkscs"):
        try:
            return seg.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return None, None


def display(text):
    return "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in text)


def is_keep(seg, text):
    if not text:
        return False
    # EVX0 header segment ("EVX0" + 2-byte length) and its binary companion
    if seg.startswith(b"EVX0"):
        return False
    # drop binary records containing C0 control bytes other than TAB/LF/CR/ESC
    if any(b < 0x20 and b not in (9, 10, 13, 0x1b) for b in seg):
        return False
    # drop opcode-like records starting with 0x0c (binary params + label)
    if seg[:1] == b"\x0c":
        return False
    if CJK.search(text):
        return True
    return len(seg) >= 2 and all(0x20 <= b <= 0x7e or b in (9, 10, 13, 0x1b) for b in seg)


def main(root=None, outdir=None):
    if root is None:
        root = Path(__file__).resolve().parents[1]
    else:
        root = Path(root)
    outdir = outdir or root / "data/text"
    outdir.mkdir(parents=True, exist_ok=True)
    src = root / "reference/pm3xp-text"
    rows = []
    stats = {"files": 0, "segments": 0, "cjk": 0}
    for path in sorted(glob.glob(os.path.join(src, "*.EVX.bin"))):
        name = os.path.basename(path)[:-4]  # strip .bin
        data = open(path, "rb").read()
        if data[:4] != b"EVX0":
            print(f"skip non-EVX0: {name}")
            continue
        stats["files"] += 1
        off = 0
        seq = 0
        lines = []
        for seg in data.split(b"\x00"):
            start = off
            off += len(seg) + 1
            text, enc = decode_big5(seg)
            if not is_keep(seg, text):
                continue
            cjk = bool(CJK.search(text))
            stats["segments"] += 1
            stats["cjk"] += int(cjk)
            row = {
                "source": "pm3xp", "lang": "zh-Hant", "file": name,
                "seq": seq, "byte_offset": start, "encoding": enc,
                "has_cjk": cjk, "text": text, "text_display": display(text),
                "raw_hex": seg.hex(),
            }
            rows.append(row)
            seq += 1
            if cjk:
                lines.append(text_display_safe(text))
        with open(os.path.join(src, name + ".txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    dest = os.path.join(outdir, "pm3xp_text.jsonl")
    with open(dest, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("stats:", stats)
    print("wrote:", dest)


def text_display_safe(text):
    return "".join(c if c.isprintable() else f"\\x{ord(c):02x}" for c in text)


if __name__ == "__main__":
    import sys
    main(sys.argv[1] if len(sys.argv) > 1 else None)
