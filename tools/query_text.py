#!/usr/bin/env python3
"""Query the unified Princess Maker text database.

Examples:
  python3 query_text.py stats
  python3 query_text.py search 学級委員
  python3 query_text.py search --source dc 「お父様」
  python3 query_text.py file EVX/2EVENT.EVX --limit 20
  python3 query_text.py dump dc out.txt
"""
import argparse
import os
import sqlite3
import sys

DEFAULT_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "data", "text", "pm_text.sqlite3")


def connect(db):
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    return con


def cmd_stats(con, args):
    print("== sources ==")
    for r in con.execute("SELECT code,title,platform,language FROM sources ORDER BY source_id"):
        print(f"  {r['code']:4} {r['language']:8} {r['title']} ({r['platform']})")
    print("\n== files / units ==")
    q = ("SELECT s.code, COUNT(DISTINCT f.file_id) AS files, COUNT(u.unit_id) AS units, "
         "SUM(u.has_cjk) AS cjk FROM units u JOIN files f ON f.file_id=u.file_id "
         "JOIN sources s ON s.source_id=f.source_id GROUP BY s.code ORDER BY s.code")
    for r in con.execute(q):
        print(f"  {r['code']:4} {r['files']:4} files, {r['units']:6} units, {r['cjk']:6} with CJK")
    print("\n== categories ==")
    for r in con.execute("SELECT s.code,f.category,COUNT(*) n FROM units u "
                         "JOIN files f ON f.file_id=u.file_id JOIN sources s ON s.source_id=f.source_id "
                         "GROUP BY 1,2 ORDER BY 1,2"):
        print(f"  {r['code']:4} {r['category']:10} {r['n']:6}")


def cmd_search(con, args):
    q = ("SELECT u.unit_id, s.code AS source, f.rel_path, u.seq, u.text_display "
         "FROM units_fts ft JOIN units u ON u.unit_id=ft.rowid "
         "JOIN files f ON f.file_id=u.file_id JOIN sources s ON s.source_id=f.source_id "
         "WHERE units_fts MATCH ?")
    params = [args.query]
    if args.source:
        q += " AND s.code=?"
        params.append(args.source)
    q += " LIMIT ?"
    params.append(args.limit)
    rows = list(con.execute(q, params))
    print(f"{len(rows)} hit(s) for {args.query!r}")
    for r in rows:
        print(f"  [{r['source']}] {r['rel_path']}#{r['seq']} (id={r['unit_id']}): {r['text_display'][:120]}")


def cmd_file(con, args):
    q = ("SELECT u.seq,u.byte_offset,u.text_display,u.kind FROM units u "
         "JOIN files f ON f.file_id=u.file_id WHERE f.rel_path=? ORDER BY u.seq LIMIT ?")
    for r in con.execute(q, (args.path, args.limit)):
        off = "" if r["byte_offset"] is None or r["byte_offset"] < 0 else f" @{r['byte_offset']}"
        print(f"  #{r['seq']:4}{off} [{r['kind']}] {r['text_display'][:140]}")


def cmd_dump(con, args):
    q = ("SELECT s.code,f.rel_path,u.seq,u.text FROM units u JOIN files f ON f.file_id=u.file_id "
         "JOIN sources s ON s.source_id=f.source_id WHERE s.code=? ORDER BY f.rel_path,u.seq")
    cur = os.path.dirname(os.path.abspath(args.output))
    if cur and not os.path.isdir(cur):
        os.makedirs(cur, exist_ok=True)
    last = None
    n = 0
    with open(args.output, "w", encoding="utf-8") as fh:
        for r in con.execute(q, (args.source,)):
            if r["rel_path"] != last:
                fh.write(f"\n===== {r['rel_path']} =====\n")
                last = r["rel_path"]
            fh.write(f"{r['seq']:5}: {r['text']}\n")
            n += 1
    print(f"dumped {n} units -> {args.output}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=DEFAULT_DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("stats").set_defaults(func=cmd_stats)

    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--source", choices=("dc", "dos"))
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("file")
    p.add_argument("path")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_file)

    p = sub.add_parser("dump")
    p.add_argument("source", choices=("dc", "dos"))
    p.add_argument("output")
    p.set_defaults(func=cmd_dump)

    args = ap.parse_args()
    con = connect(args.db)
    args.func(con, args)
    con.close()


if __name__ == "__main__":
    main()
