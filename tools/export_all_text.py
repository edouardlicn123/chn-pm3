#!/usr/bin/env python3
"""Export every text unit from the Dreamcast and DOS builds of Princess Maker.

DC sources (all text-bearing containers on the GD-ROM):
  EVX/*.EVX      ABP_ -> EVX0 null-separated Shift-JIS string tables (scenario)
  INST/INST.ABP  ABP_ -> installer string table
  INST/INST.IBD  ABP_ -> installer string table
  GSP/*.ARG      plain Shift-JIS install manifests (comments + paths)
  MIDI/PM3MIDI.TXT, GSP/*.BAT  plain text
  WIC/*.WIC      ABP_ but decompress to icon graphics, NOT text -> excluded

DOS sources:
  reference/dos-cn/<LBX>/*.TXT  264 scripts, Big5 -> UTF-8 (already extracted)

Each unit keeps the exact original bytes (raw_hex) plus a display text where
control bytes are escaped as \\xNN, so the data is both readable and
round-trippable for a later patch.

Usage:
  python3 export_all_text.py <repo_root> <out_dir>
"""
import argparse
import datetime
import glob
import json
import os
import re
import sqlite3
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from extract_dc_evx import decompress as abp_decompress  # noqa: E402

CJK = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\u3400-\u4dbf]")
CTRL_ESCAPE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def esc_ctrl(ch):
    return "\\x%02x" % ord(ch.group(0))


def display_text(s):
    """Escape control bytes but keep newlines/tabs readable."""
    return "".join(
        ch if ch in "\n\t\r" else (("\\x%02x" % ord(ch)) if ord(ch) < 0x20 or ord(ch) == 0x7F else ch)
        for ch in s
    )


def decode_sjis(seg):
    """Strict Shift-JIS decode; return None for binary junk.

    cp932 is accepted as a superset (handles a few NEC/IBM extensions that
    real game strings use).  Segments that decode in neither are binary
    event data, not text, so they are dropped instead of becoming U+FFFD.
    """
    for enc in ("shift_jis", "cp932"):
        try:
            return seg.decode(enc)
        except UnicodeDecodeError:
            pass
    return None


def is_keep(seg, text):
    """Keep Japanese strings and clean ASCII labels; drop binary fragments.

    EVX0 mixes a NUL-separated string table with binary event records.  The
    binary records start with 0x0c and look like '<kanji label>\\n<params>';
    they are opcodes, not translatable text, so exclude them explicitly.
    """
    if seg.startswith(b"\x0c"):
        return False
    if CJK.search(text):
        return True
    if len(seg) < 2:
        return False
    return all(0x20 <= b <= 0x7E or b in (9, 10, 13, 0x1B) for b in seg)


def classify(text, has_cjk):
    if has_cjk:
        return "dialogue"
    stripped = text.strip()
    if not stripped:
        return "blank"
    if re.match(r"^[A-Za-z_][A-Za-z0-9_.%\[\]()+\-]*$", stripped):
        return "code"
    if stripped.startswith(("#", ";", "//", "*", "rem ")):
        return "comment"
    return "label"


def split_segments(raw):
    """Yield (offset, raw_bytes) for each NUL-terminated segment."""
    off = 0
    for seg in raw.split(b"\x00"):
        yield off, seg
        off += len(seg) + 1


def emit_dc_evx(rows, files, root):
    """Decompress every EVX and split its EVX0 string table."""
    src = "reference/dc-game-extracted"
    for path in sorted(glob.glob(os.path.join(root, src, "EVX", "*.EVX"))):
        rel = os.path.relpath(path, os.path.join(root, src)).replace(os.sep, "/")
        data = open(path, "rb").read()
        if data[:4] != b"ABP_":
            continue
        expected = struct.unpack_from("<I", data, 4)[0]
        raw = abp_decompress(data, expected=expected)
        seq = 0
        for off, seg in split_segments(raw):
            if not seg:
                continue
            text = decode_sjis(seg)
            if text is None or not is_keep(seg, text):
                continue
            cjk = bool(CJK.search(text))
            rows.append({
                "source": "dc", "lang": "ja", "file": rel,
                "category": "scenario", "seq": seq, "byte_offset": off,
                "text": text, "raw_hex": seg.hex(),
                "has_cjk": int(cjk), "kind": classify(text, cjk),
            })
            seq += 1
        files.append({
            "source": "dc", "file": rel, "category": "scenario",
            "container": "ABP_/EVX0", "original_bytes": len(data),
            "decoded_bytes": len(raw), "unit_count": seq,
        })


def emit_dc_abp_stringtable(rows, files, root):
    """Installer string tables (ABP_ but not EVX0)."""
    src = "reference/dc-game-extracted"
    for name in ("INST.ABP", "INST.IBD"):
        path = os.path.join(root, src, "INST", name)
        if not os.path.exists(path):
            continue
        rel = os.path.relpath(path, os.path.join(root, src)).replace(os.sep, "/")
        data = open(path, "rb").read()
        expected = struct.unpack_from("<I", data, 4)[0]
        try:
            raw = abp_decompress(data, expected=expected)
        except Exception as exc:
            print(f"  WARN {rel}: {exc}", file=sys.stderr)
            continue
        seq = 0
        for off, seg in split_segments(raw):
            if not seg:
                continue
            text = decode_sjis(seg)
            if text is None or not is_keep(seg, text):
                continue
            cjk = bool(CJK.search(text))
            rows.append({
                "source": "dc", "lang": "ja", "file": rel,
                "category": "installer", "seq": seq, "byte_offset": off,
                "text": text, "raw_hex": seg.hex(),
                "has_cjk": int(cjk), "kind": classify(text, cjk),
            })
            seq += 1
        files.append({
            "source": "dc", "file": rel, "category": "installer",
            "container": "ABP_/strings", "original_bytes": len(data),
            "decoded_bytes": len(raw), "unit_count": seq,
        })


def emit_dc_plain(rows, files, root):
    """Plain-text manifests / batch / music notes (Shift-JIS or ASCII)."""
    src = "reference/dc-game-extracted"
    patterns = [
        ("GSP/*.ARG", "manifest"),
        ("GSP/*.BAT", "script"),
        ("MIDI/*.TXT", "script"),
    ]
    for pattern, category in patterns:
        for path in sorted(glob.glob(os.path.join(root, src, pattern))):
            rel = os.path.relpath(path, os.path.join(root, src)).replace(os.sep, "/")
            data = open(path, "rb").read()
            try:
                text = data.decode("shift_jis")
            except UnicodeDecodeError:
                text = data.decode("shift_jis", errors="replace")
            seq = 0
            for line in text.splitlines():
                if not line.strip():
                    continue
                cjk = bool(CJK.search(line))
                rows.append({
                    "source": "dc", "lang": "ja", "file": rel,
                    "category": category, "seq": seq, "byte_offset": -1,
                    "text": line, "raw_hex": "",
                    "has_cjk": int(cjk), "kind": classify(line, cjk),
                })
                seq += 1
            files.append({
                "source": "dc", "file": rel, "category": category,
                "container": "plain", "original_bytes": len(data),
                "decoded_bytes": len(text.encode("utf-8")), "unit_count": seq,
            })


def emit_dos(rows, files, root):
    src = "reference/dos-cn"
    for path in sorted(glob.glob(os.path.join(root, src, "*", "*.TXT"))):
        rel = os.path.relpath(path, os.path.join(root, src)).replace(os.sep, "/")
        raw = open(path, "rb").read()
        text = raw.decode("utf-8")
        seq = 0
        for line in text.splitlines():
            if not line.strip():
                continue
            cjk = bool(CJK.search(line))
            rows.append({
                "source": "dos", "lang": "zh-Hant", "file": rel,
                "category": "script", "seq": seq, "byte_offset": -1,
                "text": line, "raw_hex": "",
                "has_cjk": int(cjk), "kind": classify(line, cjk),
            })
            seq += 1
        files.append({
            "source": "dos", "file": rel, "category": "script",
            "container": "LBX/TXT(Big5->UTF-8)", "original_bytes": len(raw),
            "decoded_bytes": len(text.encode("utf-8")), "unit_count": seq,
        })


def write_jsonl(rows, out_dir, name):
    path = os.path.join(out_dir, name)
    with open(path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return path


def build_db(rows, files, out_dir, root):
    dbp = os.path.join(out_dir, "pm_text.sqlite3")
    if os.path.exists(dbp):
        os.remove(dbp)
    con = sqlite3.connect(dbp)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript("""
    CREATE TABLE meta (
      key TEXT PRIMARY KEY, value TEXT NOT NULL
    );
    CREATE TABLE sources (
      source_id INTEGER PRIMARY KEY,
      code TEXT UNIQUE NOT NULL,
      title TEXT NOT NULL,
      platform TEXT,
      language TEXT,
      region TEXT,
      note TEXT
    );
    CREATE TABLE files (
      file_id INTEGER PRIMARY KEY,
      source_id INTEGER NOT NULL REFERENCES sources(source_id),
      rel_path TEXT NOT NULL,
      category TEXT NOT NULL,
      container TEXT,
      original_bytes INTEGER,
      decoded_bytes INTEGER,
      unit_count INTEGER,
      UNIQUE(source_id, rel_path)
    );
    CREATE TABLE units (
      unit_id INTEGER PRIMARY KEY,
      file_id INTEGER NOT NULL REFERENCES files(file_id),
      seq INTEGER NOT NULL,
      byte_offset INTEGER,
      lang TEXT NOT NULL,
      text TEXT NOT NULL,
      text_display TEXT NOT NULL,
      raw_hex TEXT,
      has_cjk INTEGER NOT NULL DEFAULT 0,
      kind TEXT NOT NULL,
      UNIQUE(file_id, seq)
    );
    CREATE INDEX idx_units_file ON units(file_id, seq);
    CREATE INDEX idx_units_lang ON units(lang);
    CREATE INDEX idx_units_kind ON units(kind);
    CREATE INDEX idx_units_cjk ON units(has_cjk);
    """)

    now = datetime.datetime.now().isoformat(timespec="seconds")
    con.executemany("INSERT INTO meta VALUES (?,?)", [
        ("generated_at", now),
        ("generator", "tools/export_all_text.py"),
        ("dc_source", "reference/dc-game-extracted (Princess Maker Collection T-44801M, Rev 1.004)"),
        ("dos_source", "reference/dos-cn (Princess Maker 2 CNV ZHV, Big5)"),
        ("pm3xp_source", "reference/pm3winxp (PM3XP_V_25, Windows 98/Me/2000/XP 繁中版)"),
        ("dc_language", "ja (Shift-JIS)"),
        ("dos_language", "zh-Hant (Big5 -> UTF-8)"),
        ("pm3xp_language", "zh-Hant (Big5 -> UTF-8)"),
        ("text_unit", "NUL-terminated segment (DC EVX/ABP) or line (plain/DOS)"),
        ("control_codes", "text keeps raw control bytes; text_display escapes them as \\xNN; raw_hex is exact source bytes"),
    ])
    con.executemany(
        "INSERT INTO sources(source_id,code,title,platform,language,region,note) VALUES (?,?,?,?,?,?,?)",
        [
            (1, "dc", "プリンセスメーカー コレクション", "Dreamcast", "ja", "JP",
             "PM2+PM3 collection; scenario text in ABP_/EVX0"),
            (2, "dos", "美少女夢工場 2 (精訊中文化版)", "DOS", "zh-Hant", "TW",
             "PM2 Chinese reference text extracted from TX*.LBX"),
            (3, "pm3xp", "美少女夢工場 ∼ 夢幻妖精 (繁中版)", "Windows 98/Me/2000/XP", "zh-Hant", "TW",
             "Official Traditional-Chinese PM3; ABP_/EVX0 from PM3SYS0.FPA"),
        ],
    )
    sid_map = {"dc": 1, "dos": 2, "pm3xp": 3}
    fid = {}
    for f in files:
        sid = sid_map[f["source"]]
        cur = con.execute(
            "INSERT INTO files(source_id,rel_path,category,container,original_bytes,decoded_bytes,unit_count) "
            "VALUES (?,?,?,?,?,?,?)",
            (sid, f["file"], f["category"], f["container"], f["original_bytes"],
             f["decoded_bytes"], f["unit_count"]),
        )
        fid[(f["source"], f["file"])] = cur.lastrowid

    batch = []
    for r in rows:
        f_id = fid[(r["source"], r["file"])]
        batch.append((
            f_id, r["seq"], r["byte_offset"], r["lang"], r["text"],
            display_text(r["text"]), r["raw_hex"], r["has_cjk"], r["kind"],
        ))
    con.executemany(
        "INSERT INTO units(file_id,seq,byte_offset,lang,text,text_display,raw_hex,has_cjk,kind) "
        "VALUES (?,?,?,?,?,?,?,?,?)", batch,
    )

    # FTS5 with trigram tokenizer handles CJK substring search well.
    try:
        con.execute("CREATE VIRTUAL TABLE units_fts USING fts5(text, content='units', "
                    "content_rowid='unit_id', tokenize='trigram')")
        con.execute("INSERT INTO units_fts(rowid,text) SELECT unit_id,text FROM units")
        fts_ok = "trigram"
    except sqlite3.Error:
        try:
            con.execute("CREATE VIRTUAL TABLE units_fts USING fts5(text, content='units', "
                        "content_rowid='unit_id', tokenize='unicode61')")
            con.execute("INSERT INTO units_fts(rowid,text) SELECT unit_id,text FROM units")
            fts_ok = "unicode61"
        except sqlite3.Error as exc:
            fts_ok = f"disabled: {exc}"
    con.execute("INSERT OR REPLACE INTO meta VALUES ('fts_tokenizer',?)", (fts_ok,))

    con.executescript("""
    CREATE VIEW v_dc AS
      SELECT u.unit_id, f.rel_path, u.seq, u.byte_offset, u.text, u.text_display,
             u.raw_hex, u.has_cjk, u.kind, f.category
      FROM units u JOIN files f ON f.file_id=u.file_id
      JOIN sources s ON s.source_id=f.source_id WHERE s.code='dc';
    CREATE VIEW v_dos AS
      SELECT u.unit_id, f.rel_path, u.seq, u.text, u.text_display,
             u.raw_hex, u.has_cjk, u.kind, f.category
      FROM units u JOIN files f ON f.file_id=u.file_id
      JOIN sources s ON s.source_id=f.source_id WHERE s.code='dos';
    CREATE VIEW v_pm3xp AS
      SELECT u.unit_id, f.rel_path, u.seq, u.byte_offset, u.text, u.text_display,
             u.raw_hex, u.has_cjk, u.kind, f.category
      FROM units u JOIN files f ON f.file_id=u.file_id
      JOIN sources s ON s.source_id=f.source_id WHERE s.code='pm3xp';
    CREATE VIEW v_dialogue AS
      SELECT u.unit_id, s.code AS source, f.rel_path, u.seq, u.lang,
             u.text, u.text_display, u.raw_hex, u.kind
      FROM units u JOIN files f ON f.file_id=u.file_id
      JOIN sources s ON s.source_id=f.source_id WHERE u.has_cjk=1;
    """)
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()
    return dbp, fts_ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", help="repo root (e.g. /home/edo/chn-pm3)")
    ap.add_argument("out_dir", help="output directory (e.g. data/text)")
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    out = os.path.abspath(args.out_dir)
    os.makedirs(out, exist_ok=True)

    rows, files = [], []
    print("Exporting DC EVX string tables ...")
    emit_dc_evx(rows, files, root)
    print("Exporting DC installer string tables ...")
    emit_dc_abp_stringtable(rows, files, root)
    print("Exporting DC plain-text files ...")
    emit_dc_plain(rows, files, root)
    print("Exporting DOS scripts ...")
    emit_dos(rows, files, root)
    print("Importing PM3 XP Traditional-Chinese strings ...")
    xp_path = os.path.join(out, "pm3xp_text.jsonl")
    if os.path.exists(xp_path):
        with open(xp_path, encoding="utf-8") as fh:
            xp_rows = [json.loads(line) for line in fh if line.strip()]
        for r in xp_rows:
            r["has_cjk"] = int(r["has_cjk"])
            r["byte_offset"] = int(r["byte_offset"])
            r["seq"] = int(r["seq"])
            rows.append({
                "source": "pm3xp", "lang": "zh-Hant", "file": r["file"],
                "category": "scenario", "seq": r["seq"],
                "byte_offset": r["byte_offset"], "raw_hex": r["raw_hex"],
                "has_cjk": r["has_cjk"], "text": r["text"], "kind": "string",
                "container": "ABP_/EVX0",
                "original_bytes": len(r["raw_hex"]) // 2,
                "decoded_bytes": len(r["text"].encode("utf-8")),
            })
        xp_names = set(r["file"] for r in xp_rows)
        for name in xp_names:
            sel = [r for r in xp_rows if r["file"] == name]
            files.append({
                "source": "pm3xp", "file": name, "category": "scenario",
                "container": "ABP_/EVX0", "unit_count": len(sel),
                "original_bytes": sum(len(r["raw_hex"]) // 2 for r in sel),
                "decoded_bytes": sum(len(r["text"].encode("utf-8")) for r in sel),
            })
    else:
        print(f"  WARNING: {xp_path} not found; run tools/export_pm3xp_text.py first")

    dc = [r for r in rows if r["source"] == "dc"]
    dos = [r for r in rows if r["source"] == "dos"]
    xp = [r for r in rows if r["source"] == "pm3xp"]
    write_jsonl(dc, out, "dc_text.jsonl")
    write_jsonl(dos, out, "dos_text.jsonl")
    dbp, fts = build_db(rows, files, out, root)

    print(f"\nDC  units: {len(dc):6d}  (CJK {sum(r['has_cjk'] for r in dc)}, "
          f"files {len(set(r['file'] for r in dc))})")
    print(f"DOS units: {len(dos):6d}  (CJK {sum(r['has_cjk'] for r in dos)}, "
          f"files {len(set(r['file'] for r in dos))})")
    print(f"XP  units: {len(xp):6d}  (CJK {sum(r['has_cjk'] for r in xp)}, "
          f"files {len(set(r['file'] for r in xp))})")
    print(f"DB:  {dbp}  (FTS5: {fts})")


if __name__ == "__main__":
    main()
