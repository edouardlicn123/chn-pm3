#!/usr/bin/env python3
"""Write modified files back into the Dreamcast Princess Maker CUE/BIN dump.

The dump is MODE1/2352: every sector has a 16-byte header that must be left
untouched, and the ISO9660 user area is the following 2048 bytes.  This tool
writes only inside the original file extents listed in data/file_manifest.csv.

Same-size policy:
  * new_size <= original_size : accepted.  The remainder is zero-filled so the
    ISO directory record (which keeps the original size) stays valid.
  * new_size >  original_size : rejected.  You need a rebuild (GDIbuilder
    -rebuild / Universal Dreamcast Patcher), or you must shorten the payload.

The default behaviour copies the disc to a new directory first; the original
dump is never modified.  --inplace is available but requires an explicit flag.

Usage:
  python3 write_dc_disc.py check  --disc DIR --manifest CSV
  python3 write_dc_disc.py patch  --disc DIR --manifest CSV --patches DIR \
                                  --out DIR [--inplace] [--dry-run]
  python3 write_dc_disc.py selftest
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

SECT = 2352
USER = 16
USER_SIZE = 2048
LBA_DIR = 45000
LBA_T5 = 402556
T3_SECTORS = 356764
TRACK3 = "Princess Maker Collection (Japan) (Track 3).bin"
TRACK5 = "Princess Maker Collection (Japan) (Track 5).bin"
OTHER_TRACKS = [
    "Princess Maker Collection (Japan).cue",
    "Princess Maker Collection (Japan) (Track 1).bin",
    "Princess Maker Collection (Japan) (Track 2).bin",
    "Princess Maker Collection (Japan) (Track 4).bin",
]


class PatchError(Exception):
    pass


def load_manifest(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["type"] != "FILE":
                continue
            norm = row["path"].lstrip("/").replace("\\", "/")
            out[norm] = {
                "size": int(row["size"]),
                "lba": int(row["lba"]),
            }
    return out


def locate(lba: int) -> tuple[str, int]:
    """Return (track filename, physical sector index within that track)."""
    if lba < LBA_T5 - 1000:
        return TRACK3, lba - LBA_DIR
    return TRACK5, lba - LBA_T5


def padded_payload(data: bytes, original_size: int, rel: str) -> bytes:
    if len(data) > original_size:
        raise PatchError(
            f"{rel}: new size {len(data)} > original {original_size} "
            f"(overflow {len(data) - original_size} bytes). "
            "Shorten the payload or rebuild the disc with GDIbuilder/UDP."
        )
    if len(data) == original_size:
        return data
    return data + b"\x00" * (original_size - len(data))


def write_extent(fp, rel: str, info: dict, payload: bytes) -> None:
    track, sector = locate(info["lba"])
    # locate() is only used for validation here; fp already points at the
    # selected track.  Check that the caller picked the right one.
    pos = 0
    while pos < len(payload):
        fp.seek(sector * SECT + USER)
        chunk = payload[pos:pos + USER_SIZE]
        fp.write(chunk)
        pos += len(chunk)
        sector += 1


def read_extent(fp, info: dict) -> bytes:
    _, sector = locate(info["lba"])
    remaining = info["size"]
    out = bytearray()
    while remaining:
        fp.seek(sector * SECT + USER)
        chunk = fp.read(min(USER_SIZE, remaining))
        if len(chunk) != min(USER_SIZE, remaining):
            raise PatchError(f"short read at sector {sector}")
        out.extend(chunk)
        remaining -= len(chunk)
        sector += 1
    return bytes(out)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check_disc(disc: Path, manifest: Path) -> int:
    entries = load_manifest(manifest)
    tracks = {}
    for name in (TRACK3, TRACK5):
        p = disc / name
        if not p.is_file():
            raise PatchError(f"missing track: {p}")
        tracks[name] = p.stat().st_size
    print(f"manifest: {len(entries)} files")
    print(f"track03: {tracks[TRACK3]:,} bytes ({tracks[TRACK3] // SECT:,} sectors)")
    print(f"track05: {tracks[TRACK5]:,} bytes ({tracks[TRACK5] // SECT:,} sectors)")
    bad = 0
    for rel, info in entries.items():
        track, sector = locate(info["lba"])
        end = (sector + (info["size"] + USER_SIZE - 1) // USER_SIZE) * SECT
        if end > tracks[track]:
            print(f"OUT OF RANGE {rel}: lba={info['lba']} size={info['size']}")
            bad += 1
    print(f"extents out of range: {bad}")
    return 0 if bad == 0 else 1


def patch_disc(disc: Path, manifest: Path, patches: Path, out: Path,
               dry_run: bool = False, inplace: bool = False) -> int:
    entries = load_manifest(manifest)
    if not patches.is_dir():
        raise PatchError(f"patch directory not found: {patches}")
    files = sorted(
        p for p in patches.rglob("*") if p.is_file()
    )
    if not files:
        raise PatchError(f"no files in {patches}")

    plan: list[tuple[str, dict, bytes]] = []
    for p in files:
        rel = p.relative_to(patches).as_posix()
        if rel not in entries:
            raise PatchError(f"{rel}: not in manifest (in-place mode cannot add files)")
        data = p.read_bytes()
        payload = padded_payload(data, entries[rel]["size"], rel)
        plan.append((rel, entries[rel], payload))

    print(f"patch plan: {len(plan)} files")
    for rel, info, payload in plan:
        print(f"  {rel:36s} {len(payload):8d} / {info['size']:8d} bytes "
              f"lba={info['lba']}")

    if dry_run:
        print("dry run: no image written")
        return 0

    if inplace:
        target = disc
        if out.resolve() != disc.resolve():
            raise PatchError("--inplace requires --out to be the source directory")
        print(f"IN-PLACE WARNING: writing into {target}")
    else:
        if out.exists():
            raise PatchError(f"output already exists: {out}")
        out.mkdir(parents=True)
        for name in OTHER_TRACKS + [TRACK3, TRACK5]:
            src = disc / name
            if src.is_file():
                shutil.copy2(src, out / name)
        target = out

    by_track: dict[str, list[tuple[str, dict, bytes]]] = {TRACK3: [], TRACK5: []}
    for rel, info, payload in plan:
        track, _ = locate(info["lba"])
        by_track[track].append((rel, info, payload))

    for track, items in by_track.items():
        if not items:
            continue
        path = target / track
        mode = "r+b" if inplace else "r+b"
        with path.open(mode) as fp:
            for rel, info, payload in items:
                write_extent(fp, rel, info, payload)
        print(f"wrote {len(items)} file(s) into {path.name} "
              f"sha256={sha256(path)[:16]}")

    # Verify by reading back through the same extent mapping.
    handles = {}
    for track in (TRACK3, TRACK5):
        p = target / track
        handles[track] = p.open("rb") if p.is_file() else None
    try:
        for rel, info, payload in plan:
            track, _ = locate(info["lba"])
            fp = handles[track]
            if fp is None:
                raise PatchError(f"missing track for verification: {track}")
            actual = read_extent(fp, info)
            if actual != payload:
                raise PatchError(f"verification failed for {rel}")
    finally:
        for fp in handles.values():
            if fp is not None:
                fp.close()
    print(f"verified {len(plan)} patched file(s) -> {target}")
    return 0


def selftest() -> int:
    """Tiny synthetic MODE1/2352 disc, exercising the sector-header skip."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        img = root / TRACK3
        payload = (
            b"IP.BIN header simulation\x00" * 10
            + b"\x13\xab\xd5\xa2" * 20
        )
        # One file at physical sector 2.
        with img.open("wb") as fh:
            for sec in range(4):
                hdr = bytearray(16)
                struct.pack_into("<I", hdr, 0, sec)
                hdr[12:16] = b"\x00\x00\x02\x01"
                fh.write(hdr)
                if sec == 2:
                    fh.write(payload.ljust(USER_SIZE, b"\x00")[:USER_SIZE])
                else:
                    fh.write(b"\x00" * USER_SIZE)
                fh.write(b"\x00" * (SECT - USER - USER_SIZE))  # EDC/ECC

        manifest = root / "manifest.csv"
        manifest.write_text(
            "type,path,size,lba\nFILE,TEST.BIN,256,45002\n", encoding="utf-8"
        )
        patches = root / "patches"
        patches.mkdir()
        (patches / "TEST.BIN").write_bytes(b"HELLO" * 30)  # 150 bytes

        out = root / "out"
        rc = patch_disc(root, manifest, patches, out)
        if rc != 0:
            return rc
        with (out / TRACK3).open("rb") as fh:
            fh.seek(2 * SECT + USER)
            got = fh.read(150)
        if got != b"HELLO" * 30:
            print(f"FAIL: got {got[:32]!r}")
            return 1
        # Sector headers must remain intact.
        with (out / TRACK3).open("rb") as fh:
            for sec in range(4):
                fh.seek(sec * SECT)
                hdr = fh.read(16)
                if struct.unpack_from("<I", hdr, 0)[0] != sec:
                    print(f"FAIL: sector {sec} header damaged")
                    return 1
        print("selftest OK")
        return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("check")
    p.add_argument("--disc", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)

    p = sub.add_parser("patch")
    p.add_argument("--disc", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--patches", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--inplace", action="store_true")

    sub.add_parser("selftest")

    args = ap.parse_args()
    try:
        if args.cmd == "check":
            return check_disc(args.disc, args.manifest)
        if args.cmd == "patch":
            return patch_disc(args.disc, args.manifest, args.patches, args.out,
                              args.dry_run, args.inplace)
        return selftest()
    except PatchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
