#!/usr/bin/env python3
"""Generate the DCP test patches used by the size investigation.

A .dcp is just a ZIP whose entries are whole files (or <file>.xdelta diffs)
laid out at their paths inside the disc filesystem. An empty ZIP = pure rebuild.

  empty.dcp  - no entries                            (baseline rebuild)
  big.dcp    - BIGTEST.DAT  100 MiB                 (fits in GD-ROM capacity)
  huge.dcp   - HUGETEST.DAT   1 GiB                 (exceeds GD-ROM capacity)
  edit.dcp   - EVX/1END.EVX 288 B -> 8 MiB          (overwrite an existing file)
               + CHNTEST.TXT 28 B                   (add a file at the same time)

Usage: python3 make_patches.py <output dir>
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

CHUNK = b"\0" * (1 << 20)

# 替换进去的可识别标记，verify_replace.py 用它确认内容真的写进了 GDI
REPLACE_MARK = b"PM3CN-REPLACED-1END-EVX-" + b"X" * 64
REPLACE_SIZE = 8 * 1024 * 1024
CHNTEST_TEXT = b"hello from replacement test\n"


def make(path: Path, entries: list[tuple[str, int]]) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name, size in entries:
            with z.open(name, "w") as f:
                left = size
                while left > 0:
                    n = min(left, len(CHUNK))
                    f.write(CHUNK[:n])
                    left -= n
    with zipfile.ZipFile(path) as z:
        got = [(i.filename, i.file_size) for i in z.infolist()]
    print(f"{path.name:12s} zip={path.stat().st_size:>9,} B  entries={got}")


def make_edit(path: Path) -> None:
    """Overwrite a real disc file (make it much larger) and add a new one."""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        with z.open("EVX/1END.EVX", "w") as f:
            f.write(REPLACE_MARK)
            left = REPLACE_SIZE - len(REPLACE_MARK)
            while left > 0:
                n = min(left, len(CHUNK))
                f.write(CHUNK[:n])
                left -= n
        z.writestr("CHNTEST.TXT", CHNTEST_TEXT)
    with zipfile.ZipFile(path) as z:
        got = [(i.filename, i.file_size) for i in z.infolist()]
    print(f"{path.name:12s} zip={path.stat().st_size:>9,} B  entries={got}")
    (path.parent / "REPLACE_MARK.bin").write_bytes(REPLACE_MARK)


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    out.mkdir(parents=True, exist_ok=True)
    make(out / "empty.dcp", [])
    make(out / "big.dcp", [("BIGTEST.DAT", 100 * 1024 * 1024)])
    make(out / "huge.dcp", [("HUGETEST.DAT", 1024 * 1024 * 1024)])
    make_edit(out / "edit.dcp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
