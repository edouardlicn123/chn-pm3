#!/usr/bin/env python3
"""Create a compressed byte-difference patch between same-size CDI images."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import shutil
import struct
import tempfile
from pathlib import Path

import numpy as np


MAGIC = b"DSP43P1\0"
CHUNK_SIZE = 8 * 1024 * 1024


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    source = args.source.resolve()
    target = args.target.resolve()
    output = args.output.resolve()
    if source.stat().st_size != target.stat().st_size:
        raise SystemExit("Source and target sizes differ; this format requires equal sizes.")

    source_hash = sha256(source)
    target_hash = sha256(target)
    entry_count = 0
    changed_bytes = 0

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile() as entries, source.open("rb") as src, target.open("rb") as dst:
        base_offset = 0
        while True:
            old = src.read(CHUNK_SIZE)
            new = dst.read(CHUNK_SIZE)
            if not old:
                break
            if old != new:
                old_array = np.frombuffer(old, dtype=np.uint8)
                new_array = np.frombuffer(new, dtype=np.uint8)
                indices = np.flatnonzero(old_array != new_array)
                if indices.size:
                    split_points = np.flatnonzero(np.diff(indices) != 1) + 1
                    groups = np.split(indices, split_points)
                    for group in groups:
                        start = int(group[0])
                        end = int(group[-1]) + 1
                        payload = new[start:end]
                        entries.write(struct.pack("<QI", base_offset + start, len(payload)))
                        entries.write(payload)
                        entry_count += 1
                        changed_bytes += len(payload)
            base_offset += len(old)

        entries.seek(0)
        with output.open("wb") as raw_output:
            with gzip.GzipFile(
                fileobj=raw_output,
                mode="wb",
                compresslevel=9,
                mtime=0,
            ) as packed:
                packed.write(MAGIC)
                packed.write(source_hash.encode("ascii"))
                packed.write(target_hash.encode("ascii"))
                packed.write(struct.pack("<QI", target.stat().st_size, entry_count))
                shutil.copyfileobj(entries, packed, length=CHUNK_SIZE)

    print(f"source_sha256={source_hash}")
    print(f"target_sha256={target_hash}")
    print(f"entry_count={entry_count}")
    print(f"changed_bytes={changed_bytes}")
    print(f"patch_size={output.stat().st_size}")


if __name__ == "__main__":
    main()
