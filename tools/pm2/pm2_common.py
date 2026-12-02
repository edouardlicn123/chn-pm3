#!/usr/bin/env python3
"""Shared binary helpers for the PM2 (Dreamcast WinCE) pipeline.

This module deliberately contains no command line entry point.  It is the
single place where the PM2 binary layout is described:

  * PE32 / SH-4 section parsing and VA <-> file-offset conversion
  * character table A / B (NULL terminated block pointer array + blocks of
    NUL terminated 2-byte Shift-JIS codes, linear scan)
  * string extraction rules (NUL separated, strict Shift-JIS, min length)
  * BMP 4bpp / 16-level grayscale reading and PNG export
  * read-only access to a file inside the GD-ROM image via the manifest

All defaults are relative to the project root derived from this file, so the
tools do not depend on the current working directory.  Nothing in this module
writes to PM3 files; the only write helpers are explicit PNG / JSON output.
"""

from __future__ import annotations

import csv
import io
import re
import struct
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, Mapping, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_EXE = PROJECT_ROOT / "reference/dc-game-extracted/PRIMA2.EXE"
DEFAULT_DISC_DIR = PROJECT_ROOT / "reference/dc-game"
DEFAULT_MANIFEST = PROJECT_ROOT / "data/file_manifest.csv"
DEFAULT_FONT_DIR = PROJECT_ROOT / "reference/dc-game-extracted/PATTERN"

MACHINE_NAMES = {
    0x014C: "i386",
    0x01A6: "SH-4",
    0x01C0: "ARM",
    0x01C2: "Thumb",
    0x01F0: "PowerPC",
}

DATA_SHIFT = 0x12000  # .data: VA = raw + 0x12000


class PM2Error(Exception):
    """Raised when a PM2 binary does not match the documented layout."""


# ---------------------------------------------------------------------------
# PE image
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Section:
    name: str
    raw_offset: int
    raw_size: int
    rva: int
    virtual_size: int
    characteristics: int

    @property
    def raw_end(self) -> int:
        return self.raw_offset + self.raw_size

    @property
    def rva_end(self) -> int:
        return self.rva + self.virtual_size


@dataclass
class PEImage:
    path: Path
    data: bytes
    machine: int
    image_base: int
    entry_rva: int
    optional_header_magic: int
    sections: tuple[Section, ...]
    _by_name: dict[str, Section] = field(init=False, repr=False)

    @classmethod
    def from_path(cls, path: Path | str) -> "PEImage":
        path = Path(path)
        return cls.from_bytes(path.read_bytes(), path)

    @classmethod
    def from_bytes(cls, data: bytes, path: Path | str = "<memory>") -> "PEImage":
        if len(data) < 0x40 or data[:2] != b"MZ":
            raise PM2Error("not an MZ/PE file")
        e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
        if data[e_lfanew : e_lfanew + 4] != b"PE\x00\x00":
            raise PM2Error("missing PE signature")
        coff = e_lfanew + 4
        machine, nsections = struct.unpack_from("<HH", data, coff)
        size_optional = struct.unpack_from("<H", data, coff + 16)[0]
        opt = coff + 20
        magic = struct.unpack_from("<H", data, opt)[0]
        if magic not in (0x10B, 0x20B):
            raise PM2Error(f"unsupported optional header magic 0x{magic:04x}")
        entry_rva = struct.unpack_from("<I", data, opt + 16)[0]
        if magic == 0x10B:
            image_base = struct.unpack_from("<I", data, opt + 28)[0]
        else:
            image_base = struct.unpack_from("<Q", data, opt + 24)[0]
        sect = opt + size_optional
        sections: list[Section] = []
        for i in range(nsections):
            off = sect + i * 40
            if off + 40 > len(data):
                raise PM2Error("truncated section table")
            raw_name = data[off : off + 8]
            name = raw_name.split(b"\x00", 1)[0].decode("latin-1")
            virtual_size, rva, raw_size, raw_offset = struct.unpack_from(
                "<IIII", data, off + 8
            )
            characteristics = struct.unpack_from("<I", data, off + 36)[0]
            sections.append(
                Section(
                    name=name,
                    raw_offset=raw_offset,
                    raw_size=raw_size,
                    rva=rva,
                    virtual_size=virtual_size,
                    characteristics=characteristics,
                )
            )
        image = cls(
            path=Path(path),
            data=data,
            machine=machine,
            image_base=image_base,
            entry_rva=entry_rva,
            optional_header_magic=magic,
            sections=tuple(sections),
        )
        image._by_name = {s.name: s for s in sections}
        return image

    @property
    def machine_name(self) -> str:
        return MACHINE_NAMES.get(self.machine, f"0x{self.machine:04x}")

    @property
    def entry_va(self) -> int:
        return self.image_base + self.entry_rva

    def section(self, name: str) -> Section:
        try:
            return self._by_name[name]
        except KeyError as exc:
            raise PM2Error(f"section {name!r} not found") from exc

    def section_for_offset(self, offset: int) -> Section | None:
        for section in self.sections:
            if section.raw_offset <= offset < section.raw_end:
                return section
        return None

    def section_for_rva(self, rva: int, *, raw_only: bool = True) -> Section | None:
        for section in self.sections:
            end = section.rva + (section.raw_size if raw_only else section.virtual_size)
            if section.rva <= rva < end:
                return section
        return None

    def rva_to_offset(self, rva: int) -> int:
        section = self.section_for_rva(rva)
        if section is None:
            raise PM2Error(f"RVA 0x{rva:x} is not file-backed")
        return section.raw_offset + (rva - section.rva)

    def offset_to_rva(self, offset: int) -> int:
        section = self.section_for_offset(offset)
        if section is None:
            raise PM2Error(f"file offset 0x{offset:x} is not inside a section")
        return section.rva + (offset - section.raw_offset)

    def va_to_offset(self, va: int) -> int:
        rva = va - self.image_base
        if rva < 0:
            raise PM2Error(f"VA 0x{va:x} is below ImageBase")
        return self.rva_to_offset(rva)

    def offset_to_va(self, offset: int) -> int:
        return self.image_base + self.offset_to_rva(offset)

    def read_u16(self, offset: int) -> int:
        return struct.unpack_from("<H", self.data, offset)[0]

    def read_u32(self, offset: int) -> int:
        return struct.unpack_from("<I", self.data, offset)[0]

    def file_backed_range(self, section_name: str) -> tuple[int, int]:
        section = self.section(section_name)
        return section.raw_offset, section.raw_end

    def describe_headers(self) -> dict:
        return {
            "path": str(self.path),
            "size": len(self.data),
            "machine": f"0x{self.machine:04x}",
            "machine_name": self.machine_name,
            "image_base": f"0x{self.image_base:x}",
            "entry_rva": f"0x{self.entry_rva:x}",
            "entry_va": f"0x{self.entry_va:x}",
            "sections": [
                {
                    "name": s.name,
                    "raw_offset": f"0x{s.raw_offset:x}",
                    "raw_size": f"0x{s.raw_size:x}",
                    "rva": f"0x{s.rva:x}",
                    "va": f"0x{self.image_base + s.rva:x}",
                    "virtual_size": f"0x{s.virtual_size:x}",
                }
                for s in self.sections
            ],
        }


# ---------------------------------------------------------------------------
# Shift-JIS rules
# ---------------------------------------------------------------------------

# Lead/trail ranges used by the PM2 lookup routines.  They match the subset of
# Shift-JIS the game accepts; Python's decoder is stricter for a handful of
# byte pairs, which the extraction stats report separately.
SJIS_LEAD_RANGES = ((0x81, 0x9F), (0xE0, 0xEF))


def is_sjis_lead(byte: int) -> bool:
    return any(lo <= byte <= hi for lo, hi in SJIS_LEAD_RANGES)


def is_sjis_trail(byte: int) -> bool:
    return 0x40 <= byte <= 0x7E or 0x80 <= byte <= 0xFC


def is_strict_sjis(
    data: bytes,
    *,
    allow_ascii: bool = True,
    allow_halfwidth: bool = True,
) -> bool:
    """Return True if *data* is a complete, control-free Shift-JIS run.

    The definition intentionally mirrors the P0-8 probe:
      * single byte 0x20..0x7E (ASCII printable) when allow_ascii
      * single byte 0xA1..0xDF (half-width katakana) when allow_halfwidth
      * double byte lead 0x81..0x9F / 0xE0..0xEF + valid trail
      * any other byte (including NUL / control) rejects the run
    """
    i = 0
    n = len(data)
    while i < n:
        byte = data[i]
        if byte <= 0x7F:
            if not allow_ascii or byte < 0x20 or byte == 0x7F:
                return False
            i += 1
        elif 0xA1 <= byte <= 0xDF:
            if not allow_halfwidth:
                return False
            i += 1
        elif is_sjis_lead(byte):
            if i + 1 >= n or not is_sjis_trail(data[i + 1]):
                return False
            i += 2
        else:
            return False
    return True


def decode_sjis(data: bytes) -> str:
    """Strict Python Shift-JIS decode (raises UnicodeDecodeError)."""
    return data.decode("shift_jis")


def encode_sjis(text: str) -> bytes:
    return text.encode("shift_jis")


def iter_sjis_units(data: bytes) -> Iterator[bytes]:
    """Yield one or two byte SJIS units; assumes is_strict_sjis() held."""
    i = 0
    while i < len(data):
        byte = data[i]
        if byte <= 0x7F or 0xA1 <= byte <= 0xDF:
            yield data[i : i + 1]
            i += 1
        else:
            yield data[i : i + 2]
            i += 2


# ---------------------------------------------------------------------------
# Character table A / B
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CharsetSpec:
    name: str
    pointer_va: int
    expected_blocks: int
    block_stride: int
    max_chars_per_block: int
    cell_size: int
    columns: int
    bmp_name: str
    last_block_alloc: int


CHARSET_A = CharsetSpec(
    name="A",
    pointer_va=0x148020,
    expected_blocks=29,
    block_stride=132,
    max_chars_per_block=64,
    cell_size=16,
    columns=64,
    bmp_name="PM2FONT.BMP",
    last_block_alloc=88,
)
CHARSET_B = CharsetSpec(
    name="B",
    pointer_va=0x148098,
    expected_blocks=44,
    block_stride=88,
    max_chars_per_block=42,
    cell_size=20,
    columns=42,
    bmp_name="PM2FONT3.BMP",
    last_block_alloc=88,
)
CHARSET_SPECS = {spec.name: spec for spec in (CHARSET_A, CHARSET_B)}


@dataclass(frozen=True)
class CharsetEntry:
    index: int
    block: int
    column: int
    char: str
    sjis: bytes

    @property
    def codepoint(self) -> int:
        return ord(self.char)

    def coord(self, spec: CharsetSpec) -> tuple[int, int]:
        return self.column * spec.cell_size, self.block * spec.cell_size


@dataclass(frozen=True)
class CharsetBlock:
    index: int
    pointer_va: int
    raw_offset: int
    chars: tuple[str, ...]
    terminator_index: int
    max_chars: int
    stride: int

    @property
    def count(self) -> int:
        return len(self.chars)

    @property
    def terminator_raw_offset(self) -> int:
        return self.raw_offset + 2 * self.terminator_index


@dataclass
class CharsetTable:
    spec: CharsetSpec
    pointer_array_raw: int
    pointer_array_va: int
    pointer_count: int
    pointer_terminator_raw: int
    blocks: tuple[CharsetBlock, ...]
    entries: tuple[CharsetEntry, ...]

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def chars(self) -> tuple[str, ...]:
        return tuple(e.char for e in self.entries)

    @property
    def char_to_entry(self) -> dict[str, CharsetEntry]:
        # The first occurrence wins, matching the linear scan.
        result: dict[str, CharsetEntry] = {}
        for entry in self.entries:
            result.setdefault(entry.char, entry)
        return result

    def entry_for_char(self, char: str) -> CharsetEntry | None:
        return self.char_to_entry.get(char)

    def coord_for_char(self, char: str) -> tuple[int, int] | None:
        entry = self.entry_for_char(char)
        return None if entry is None else entry.coord(self.spec)

    def duplicates(self) -> dict[str, list[int]]:
        positions: dict[str, list[int]] = {}
        for entry in self.entries:
            positions.setdefault(entry.char, []).append(entry.index)
        return {ch: idxs for ch, idxs in positions.items() if len(idxs) > 1}


def load_charset(image: PEImage, spec: CharsetSpec | str) -> CharsetTable:
    if isinstance(spec, str):
        try:
            spec = CHARSET_SPECS[spec]
        except KeyError as exc:
            raise PM2Error(f"unknown charset {spec!r}") from exc

    pointer_raw = image.va_to_offset(spec.pointer_va)
    pointers: list[int] = []
    terminator_raw = -1
    for i in range(256):
        value = image.read_u32(pointer_raw + 4 * i)
        if value == 0:
            terminator_raw = pointer_raw + 4 * i
            break
        pointers.append(value)
    else:
        raise PM2Error(f"charset {spec.name}: pointer array is not NULL terminated")
    if len(pointers) != spec.expected_blocks:
        raise PM2Error(
            f"charset {spec.name}: expected {spec.expected_blocks} blocks, "
            f"found {len(pointers)}"
        )

    blocks: list[CharsetBlock] = []
    entries: list[CharsetEntry] = []
    for block_index, pointer_va in enumerate(pointers):
        raw = image.va_to_offset(pointer_va)
        if block_index + 1 < len(pointers):
            expected_stride = image.va_to_offset(pointers[block_index + 1]) - raw
            if expected_stride != spec.block_stride:
                raise PM2Error(
                    f"charset {spec.name} block {block_index}: stride "
                    f"0x{expected_stride:x} != 0x{spec.block_stride:x}"
                )
        chars: list[str] = []
        terminator_index = -1
        # Scan one pair past the nominal capacity so the 4-byte zero trailer of
        # full blocks is visible.
        for char_index in range(spec.max_chars_per_block + 1):
            pair = image.data[raw + 2 * char_index : raw + 2 * char_index + 2]
            if len(pair) < 2:
                raise PM2Error(
                    f"charset {spec.name} block {block_index}: truncated at "
                    f"char {char_index}"
                )
            if pair == b"\x00\x00":
                terminator_index = char_index
                break
            if char_index >= spec.max_chars_per_block:
                break
            lead, trail = pair[0], pair[1]
            if not is_sjis_lead(lead) or not is_sjis_trail(trail):
                raise PM2Error(
                    f"charset {spec.name} block {block_index} char {char_index}: "
                    f"invalid SJIS {pair.hex()}"
                )
            try:
                char = pair.decode("shift_jis")
            except UnicodeDecodeError as exc:
                raise PM2Error(
                    f"charset {spec.name} block {block_index} char {char_index}: "
                    f"cannot decode {pair.hex()}"
                ) from exc
            chars.append(char)
            entries.append(
                CharsetEntry(
                    index=len(entries),
                    block=block_index,
                    column=char_index,
                    char=char,
                    sjis=pair,
                )
            )
        if terminator_index < 0:
            raise PM2Error(
                f"charset {spec.name} block {block_index}: no 0x0000 terminator "
                f"within {spec.max_chars_per_block + 1} pairs"
            )
        tail = image.data[
            raw + 2 * terminator_index : raw + 2 * terminator_index + 4
        ]
        if tail != b"\x00\x00\x00\x00":
            raise PM2Error(
                f"charset {spec.name} block {block_index}: terminator is not "
                f"followed by a 4-byte zero tail ({tail.hex()})"
            )
        if len(chars) > spec.max_chars_per_block:
            raise PM2Error(
                f"charset {spec.name} block {block_index}: too many characters"
            )
        blocks.append(
            CharsetBlock(
                index=block_index,
                pointer_va=pointer_va,
                raw_offset=raw,
                chars=tuple(chars),
                terminator_index=terminator_index,
                max_chars=spec.max_chars_per_block,
                stride=spec.block_stride,
            )
        )

    return CharsetTable(
        spec=spec,
        pointer_array_raw=pointer_raw,
        pointer_array_va=spec.pointer_va,
        pointer_count=len(pointers),
        pointer_terminator_raw=terminator_raw,
        blocks=tuple(blocks),
        entries=tuple(entries),
    )


def load_charsets(image: PEImage) -> dict[str, CharsetTable]:
    return {name: load_charset(image, spec) for name, spec in CHARSET_SPECS.items()}


# ---------------------------------------------------------------------------
# Character classification / table statistics
# ---------------------------------------------------------------------------

CLASS_ORDER = (
    "kanji",
    "katakana",
    "hiragana",
    "fullwidth",
    "greek",
    "cyrillic",
    "cjk_punct",
    "symbol",
)


def classify_char(char: str) -> str:
    cp = ord(char)
    if 0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF:
        return "kanji"
    if 0x30A0 <= cp <= 0x30FF:
        return "katakana"
    if 0x3040 <= cp <= 0x309F:
        return "hiragana"
    if 0xFF01 <= cp <= 0xFF60 or 0xFFE0 <= cp <= 0xFFEE:
        return "fullwidth"
    if 0x0370 <= cp <= 0x03FF:
        return "greek"
    if 0x0400 <= cp <= 0x04FF:
        return "cyrillic"
    if 0x3000 <= cp <= 0x303F:
        return "cjk_punct"
    return "symbol"


def is_han(char: str) -> bool:
    cp = ord(char)
    return 0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or 0xF900 <= cp <= 0xFAFF


def is_halfwidth_kana(char: str) -> bool:
    return 0xFF61 <= ord(char) <= 0xFF9F


def is_ascii(char: str) -> bool:
    return ord(char) <= 0x7F


def charset_composition(table: CharsetTable) -> dict[str, int]:
    counts = Counter(classify_char(ch) for ch in table.chars)
    return {name: counts.get(name, 0) for name in CLASS_ORDER}


def charset_stats(table: CharsetTable) -> dict:
    duplicates = table.duplicates()
    return {
        "name": table.name,
        "entry_count": len(table.entries),
        "block_count": len(table.blocks),
        "block_sizes": [block.count for block in table.blocks],
        "pointer_array_raw": f"0x{table.pointer_array_raw:x}",
        "pointer_array_va": f"0x{table.pointer_array_va:x}",
        "pointer_terminator_raw": f"0x{table.pointer_terminator_raw:x}",
        "composition": charset_composition(table),
        "duplicate_count": len(duplicates),
        "duplicates": duplicates,
        "all_double_byte": all(len(e.sjis) == 2 for e in table.entries),
    }


# ---------------------------------------------------------------------------
# String extraction
# ---------------------------------------------------------------------------

PLACEHOLDER_RE = re.compile(r"%[-+ #0-9.]*[sdicuoxXfFeEgGp%]")


@dataclass(frozen=True)
class ExtractedString:
    seq: int
    raw_offset: int
    raw_len: int
    data: bytes
    text: str | None
    decode_error: str | None
    placeholders: tuple[str, ...]

    @property
    def end_offset(self) -> int:
        return self.raw_offset + self.raw_len

    @property
    def decode_ok(self) -> bool:
        return self.text is not None

    @property
    def start_aligned(self) -> bool:
        return self.raw_offset % 4 == 0

    @property
    def sjis_hex(self) -> str:
        return self.data.hex()


def _nul_runs(data: bytes, base: int) -> Iterator[tuple[int, bytes]]:
    start = 0
    while True:
        end = data.find(b"\x00", start)
        if end < 0:
            if start < len(data):
                yield base + start, data[start:]
            return
        if end > start:
            yield base + start, data[start:end]
        start = end + 1


def extract_strings(
    image: PEImage,
    *,
    min_len: int = 4,
    section: str = ".data",
    allow_ascii: bool = True,
    allow_halfwidth: bool = True,
) -> list[ExtractedString]:
    start, end = image.file_backed_range(section)
    region = image.data[start:end]
    records: list[ExtractedString] = []
    for raw_offset, raw in _nul_runs(region, start):
        if len(raw) < min_len:
            continue
        if not is_strict_sjis(
            raw, allow_ascii=allow_ascii, allow_halfwidth=allow_halfwidth
        ):
            continue
        text: str | None
        decode_error: str | None
        try:
            text = decode_sjis(raw)
            decode_error = None
        except UnicodeDecodeError as exc:
            text = None
            decode_error = str(exc)
        placeholders = tuple(PLACEHOLDER_RE.findall(text)) if text is not None else ()
        records.append(
            ExtractedString(
                seq=len(records),
                raw_offset=raw_offset,
                raw_len=len(raw),
                data=raw,
                text=text,
                decode_error=decode_error,
                placeholders=placeholders,
            )
        )
    return records


def string_stats(
    records: Sequence[ExtractedString],
    *,
    charset: CharsetTable | None = None,
    min_len: int | None = None,
    data_range: tuple[int, int] | None = None,
) -> dict:
    placeholder_counts = Counter()
    char_counts: Counter[str] = Counter()
    decoded_bytes = 0
    for record in records:
        if record.text is None:
            continue
        decoded_bytes += record.raw_len
        char_counts.update(record.text)
        placeholder_counts.update(record.placeholders)

    charset_chars = set(charset.chars) if charset is not None else set()
    outside = {c: n for c, n in char_counts.items() if c not in charset_chars}
    aligned = sum(1 for r in records if r.start_aligned)

    stats = {
        "min_len": min_len,
        "data_raw_range": (
            [f"0x{data_range[0]:x}", f"0x{data_range[1]:x}"]
            if data_range is not None
            else None
        ),
        "candidate_count": len(records),
        "decoded_count": len(records) - sum(1 for r in records if r.text is None),
        "decode_error_count": sum(1 for r in records if r.text is None),
        "candidate_bytes": sum(r.raw_len for r in records),
        "decoded_bytes": decoded_bytes,
        "unique_chars": len(char_counts),
        "aligned_start_count": aligned,
        "aligned_ratio": (aligned / len(records)) if records else 0.0,
        "placeholder_total": sum(placeholder_counts.values()),
        "placeholder_counts": dict(
            sorted(placeholder_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ),
        "non_charset_unique_chars": len(outside),
        "non_charset_top": [
            {"char": c, "codepoint": f"U+{ord(c):04X}", "count": n}
            for c, n in sorted(outside.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
    }
    if charset is not None:
        stats["charset_entry_count"] = len(charset.entries)
    return stats


# ---------------------------------------------------------------------------
# BMP (4bpp, BI_RGB) and PNG output
# ---------------------------------------------------------------------------


@dataclass
class BmpImage:
    path: Path | None
    width: int
    height: int
    bpp: int
    compression: int
    top_down: bool
    pixel_offset: int
    row_stride: int
    palette: tuple[tuple[int, int, int], ...]
    pixels: bytes

    @property
    def colors(self) -> int:
        return len(self.palette)

    @property
    def is_grayscale(self) -> bool:
        return all(r == g == b for r, g, b in self.palette)

    def pixel_index(self, x: int, y: int) -> int:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError(f"pixel ({x},{y}) outside {self.width}x{self.height}")
        row = y if self.top_down else self.height - 1 - y
        byte = self.pixels[self.pixel_offset + row * self.row_stride + x // 2]
        return (byte >> 4) if x % 2 == 0 else (byte & 0x0F)

    def gray(self, x: int, y: int) -> int:
        index = self.pixel_index(x, y)
        if index < len(self.palette):
            return self.palette[index][0]
        # A few BMPs declare fewer than 2**bpp palette entries and never use
        # the missing high indices.  Treat an undeclared index as white.
        return 255

    def glyph(self, x0: int, y0: int, size: int) -> list[list[int]]:
        return [
            [self.pixel_index(x0 + dx, y0 + dy) for dx in range(size)]
            for dy in range(size)
        ]

    def gray_rows(self) -> list[bytes]:
        return [
            bytes(self.gray(x, y) for x in range(self.width))
            for y in range(self.height)
        ]


def read_bmp(path: Path | str) -> BmpImage:
    path = Path(path)
    return read_bmp_bytes(path.read_bytes(), path)


def read_bmp_bytes(data: bytes, path: Path | str | None = None) -> BmpImage:
    if len(data) < 54 or data[:2] != b"BM":
        raise PM2Error("not a BMP file")
    pixel_offset = struct.unpack_from("<I", data, 10)[0]
    info_size = struct.unpack_from("<I", data, 14)[0]
    if info_size < 40:
        raise PM2Error(f"unsupported BMP info header size {info_size}")
    width, signed_height, planes, bpp, compression = struct.unpack_from(
        "<iiHHI", data, 18
    )
    if planes != 1:
        raise PM2Error(f"unsupported BMP planes={planes}")
    if bpp != 4:
        raise PM2Error(f"expected 4bpp BMP, got {bpp}bpp")
    if compression != 0:
        raise PM2Error(f"expected BI_RGB BMP, got compression={compression}")
    colors_used = struct.unpack_from("<I", data, 46)[0]
    colors = colors_used or (1 << bpp)
    palette_raw = 14 + info_size
    palette: list[tuple[int, int, int]] = []
    for i in range(colors):
        b, g, r, _ = data[palette_raw + 4 * i : palette_raw + 4 * i + 4]
        palette.append((r, g, b))
    top_down = signed_height < 0
    height = abs(signed_height)
    row_stride = ((width * bpp + 31) // 32) * 4
    needed = pixel_offset + row_stride * height
    if len(data) < needed:
        raise PM2Error(
            f"truncated BMP: need {needed} bytes, file has {len(data)}"
        )
    return BmpImage(
        path=Path(path) if path is not None else None,
        width=width,
        height=height,
        bpp=bpp,
        compression=compression,
        top_down=top_down,
        pixel_offset=pixel_offset,
        row_stride=row_stride,
        palette=tuple(palette),
        pixels=data,
    )


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    )


def write_png_gray(
    path: Path | str, width: int, height: int, rows: Iterable[bytes]
) -> None:
    rows = list(rows)
    if len(rows) != height:
        raise PM2Error(f"PNG row count {len(rows)} != height {height}")
    if any(len(row) != width for row in rows):
        raise PM2Error("PNG row width mismatch")
    raw = b"".join(b"\x00" + bytes(row) for row in rows)
    body = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + _png_chunk(b"IDAT", zlib.compress(raw, 9))
        + _png_chunk(b"IEND", b"")
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def write_image_gray_png(image: BmpImage, path: Path | str, *, scale: int = 1) -> None:
    rows: list[bytes] = []
    for y in range(image.height):
        row = bytearray()
        for x in range(image.width):
            row.extend([image.gray(x, y)] * scale)
        for _ in range(scale):
            rows.append(bytes(row))
    write_png_gray(path, image.width * scale, image.height * scale, rows)


def write_glyph_png(
    image: BmpImage,
    x0: int,
    y0: int,
    size: int,
    path: Path | str,
    *,
    scale: int = 4,
) -> None:
    rows: list[bytes] = []
    for dy in range(size):
        row = bytearray()
        for dx in range(size):
            row.extend([image.gray(x0 + dx, y0 + dy)] * scale)
        for _ in range(scale):
            rows.append(bytes(row))
    write_png_gray(path, size * scale, size * scale, rows)


# ---------------------------------------------------------------------------
# Disc / manifest access (read-only)
# ---------------------------------------------------------------------------


def manifest_lookup(
    virtual_path: str, manifest_path: Path | str = DEFAULT_MANIFEST
) -> tuple[int, int] | None:
    path = Path(manifest_path)
    if not path.exists():
        return None
    wanted = virtual_path.replace("\\", "/").upper()
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row.get("type") != "FILE":
                continue
            if row["path"].replace("\\", "/").upper() == wanted:
                return int(row["lba"]), int(row["size"])
    return None


def read_disc_file(
    disc_dir: Path | str,
    virtual_path: str,
    *,
    manifest_path: Path | str = DEFAULT_MANIFEST,
    tools_dir: Path | str | None = None,
) -> bytes:
    """Read a file from the CUE/BIN image using data/file_manifest.csv.

    This reuses tools/extract_dc_disc.py without modifying it.  The open track
    handles are closed afterwards.
    """
    located = manifest_lookup(virtual_path, manifest_path)
    if located is None:
        raise PM2Error(f"{virtual_path} not found in {manifest_path}")
    lba, size = located
    import sys

    candidate = Path(tools_dir) if tools_dir is not None else PROJECT_ROOT / "tools"
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))
    from extract_dc_disc import Disc  # type: ignore

    disc = Disc(str(disc_dir))
    try:
        buf = io.BytesIO()
        disc.file_at(lba, size, buf)
        return buf.getvalue()
    finally:
        for handle in (getattr(disc, "f3", None), getattr(disc, "f5", None)):
            if handle is not None:
                handle.close()


def load_font_image(
    *,
    special: str,
    explicit_path: Path | str | None = None,
    font_dir: Path | str | None = None,
    disc_dir: Path | str | None = None,
    manifest_path: Path | str = DEFAULT_MANIFEST,
) -> tuple[BmpImage, str]:
    """Load PM2FONT.BMP / PM2FONT3.BMP from a path, directory, or the disc."""
    if explicit_path is not None:
        return read_bmp(explicit_path), str(explicit_path)
    if font_dir is not None:
        path = Path(font_dir) / special
        return read_bmp(path), str(path)
    if disc_dir is not None:
        raw = read_disc_file(
            disc_dir, f"PATTERN/{special}", manifest_path=manifest_path
        )
        return read_bmp_bytes(raw, f"{disc_dir}:PATTERN/{special}"), (
            f"{disc_dir}:PATTERN/{special}"
        )
    # Default: extracted PATTERN directory if present, else the disc image.
    path = DEFAULT_FONT_DIR / special
    if path.exists():
        return read_bmp(path), str(path)
    if Path(DEFAULT_DISC_DIR).exists():
        raw = read_disc_file(
            DEFAULT_DISC_DIR,
            f"PATTERN/{special}",
            manifest_path=manifest_path,
        )
        return read_bmp_bytes(raw, f"{DEFAULT_DISC_DIR}:PATTERN/{special}"), (
            f"{DEFAULT_DISC_DIR}:PATTERN/{special}"
        )
    raise PM2Error(
        f"cannot find {special}; pass --font-dir, --disc-dir, or an explicit path"
    )
