#!/usr/bin/env python3
"""Phase 3: render Chinese glyphs into the PM2 bitmap font atlases.

PM2 draws text from two 4bpp grayscale bitmaps:

  * PATTERN/PM2FONT.BMP   1024x512   16x16 cells  64 columns  (character table A)
  * PATTERN/PM2FONT3.BMP  1024x1024  20x20 cells  42 columns  (character table B)

The slot of a character is its index in the EXE character table, so a borrowed
slot is rendered at the coordinates recorded in the allocation table
(devdocs/005 §4.4).  The atlases are never grown: only the pixels inside the
target cells change, every other byte of the file is copied verbatim.

Rendering model, derived from the original atlases themselves:

  * The palettes hold a background index (0) plus a grayscale ramp that stops
    at 122 - the original glyphs never use a value between 1 and 121.  The
    original rendering is therefore "hard edge + antialiasing above the
    edge": pixels below a coverage threshold stay background, the rest are
    spread over the existing ramp from 122 to 255.
  * The glyph body is aligned to the *ideographic face box* of the font (the
    union box of many CJK glyphs), not to the ink box of a single character,
    so that every glyph keeps the same baseline and the same size inside the
    cell - the way a Japanese bitmap font does it.
  * The coverage threshold is calibrated per atlas so that the rendered
    glyphs carry the same ink weight (mean gray per cell) as the original
    atlas.

Usage:
  python3 tools/pm2/render_pm2_glyphs.py --dry-run
  python3 tools/pm2/render_pm2_glyphs.py \
      --allocation data/text/pm2_slot_allocation.csv \
      --out-dir out/pm2-glyphs

Requires Pillow (the system python3 3.12 has it; the 3.13 toolchain used for
the other PM2 scripts does not).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pm2_common import (  # noqa: E402
    CHARSET_A,
    CHARSET_B,
    DEFAULT_EXE,
    PEImage,
    classify_char,
    load_charsets,
    read_bmp_bytes,
    write_png_gray,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ALLOCATION = PROJECT_ROOT / "data/text/pm2_slot_allocation.csv"
DEFAULT_OUT_DIR = PROJECT_ROOT / "out/pm2-glyphs"
DEFAULT_FONT = "/usr/share/fonts/opentype/source-han-cjk/SourceHanSansSC-Medium.otf"

# Reference characters used to measure the ideographic face box of the font.
FACE_REFERENCE = "的一是不了人我在有他这为之大来以个中上们"

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover - depends on the interpreter
    print(
        "error: Pillow is required for glyph rendering; "
        "use an interpreter that has it (e.g. the system python3)",
        file=sys.stderr,
    )
    raise SystemExit(2)


# --------------------------------------------------------------------------
# Palette helpers
# --------------------------------------------------------------------------


def palette_ramp(palette: tuple[tuple[int, int, int], ...]) -> tuple[list[int], list[int]]:
    """Return (gray values, indices) of the usable ramp, brightest first.

    Index 0 is the background.  Duplicate gray values keep their lowest
    index (PM2FONT3.BMP declares 255 on indices 1..5).
    """
    seen: dict[int, int] = {}
    for index, (r, g, b) in enumerate(palette):
        if index == 0:
            continue
        gray = (r + g + b) // 3
        seen.setdefault(gray, index)
    grays = sorted(seen, reverse=True)
    return grays, [seen[g] for g in grays]


def gray_for_coverage(value: int, threshold: int, floor: int, ceiling: int) -> int:
    """Map a coverage value onto the atlas gray ramp (0 = background)."""
    if value < threshold:
        return 0
    if ceiling <= threshold:
        return ceiling
    pos = (value - threshold) / (ceiling - threshold)
    gray = floor + pos * (ceiling - floor)
    return int(round(min(ceiling, max(floor, gray))))


def nearest_index(gray: int, ramp_grays: list[int], ramp_indices: list[int]) -> int:
    best = 0
    best_delta = None
    for value, index in zip(ramp_grays, ramp_indices):
        delta = abs(value - gray)
        if best_delta is None or delta < best_delta:
            best_delta = delta
            best = index
    return best


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


class CellRenderer:
    """Render one character into a cell-sized coverage map (0..255)."""

    def __init__(
        self,
        font_path: str,
        cell: int,
        supersample: int = 4,
        face_ratio: float = 0.94,
        dilate_weight: float = 0.8,
    ):
        self.cell = cell
        self.supersample = supersample
        self.big = cell * supersample
        self.face_ratio = face_ratio
        self.dilate_weight = dilate_weight

        probe = ImageFont.truetype(font_path, 64)
        union = self._union_bbox(probe, FACE_REFERENCE)
        extent = max(union[2] - union[0], union[3] - union[1]) / 64.0
        size = max(8, round(self.big * face_ratio / extent))
        self.font = ImageFont.truetype(font_path, size)
        self.face_box = self._union_bbox(self.font, FACE_REFERENCE)
        self.notdef = self._coverage("\ue000")

    @staticmethod
    def _union_bbox(font, chars: str) -> tuple[int, int, int, int]:
        boxes = [font.getbbox(ch) for ch in chars]
        boxes = [b for b in boxes if b is not None]
        return (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )

    def _draw(self, char: str) -> "Image.Image":
        img = Image.new("L", (self.big, self.big), 0)
        draw = ImageDraw.Draw(img)
        draw.text((0, 0), char, font=self.font, fill=255)
        return img

    def _coverage(self, char: str) -> "Image.Image":
        img = self._draw(char)
        bbox = self.font.getbbox(char)
        if bbox is None:
            bbox = (0, 0, self.big, self.big)
        # Place the ideographic face box symmetrically inside the cell.
        inset = self.big * (1.0 - self.face_ratio) / 2.0
        px = int(round(inset - self.face_box[0]))
        py = int(round(inset - self.face_box[1]))
        canvas = Image.new("L", (self.big, self.big), 0)
        canvas.paste(img, (px, py))
        return canvas.resize((self.cell, self.cell), Image.LANCZOS)

    def coverage(self, char: str) -> list[int]:
        return list(self._coverage(char).getdata())

    def dilated(self, coverage: list[int]) -> list[int]:
        """Snap the strokes to the pixel grid.

        The original atlas was drawn on the pixel grid (a horizontal stroke is
        one solid row), while a TTF renders the same stroke across two rows
        with half coverage each.  Taking the maximum of every pixel and its
        four neighbours (weighted) restores the original density without
        turning the glyph into a blob.
        """
        weight = self.dilate_weight
        if weight <= 0:
            return coverage
        cell = self.cell
        out = list(coverage)
        for dy in range(cell):
            for dx in range(cell):
                best = coverage[dy * cell + dx]
                for ndy, ndx in ((dy - 1, dx), (dy + 1, dx), (dy, dx - 1), (dy, dx + 1)):
                    if 0 <= ndx < cell and 0 <= ndy < cell:
                        best = max(best, coverage[ndy * cell + ndx] * weight)
                out[dy * cell + dx] = int(round(best))
        return out

    def missing(self, char: str) -> bool:
        """True when the font has no glyph and only the .notdef box is drawn."""
        return self.coverage(char) == self.notdef


# --------------------------------------------------------------------------
# Atlas writing
# --------------------------------------------------------------------------


def write_cell(pixels: bytearray, image, x: int, y: int, size: int,
               values: list[list[int]]) -> None:
    """Write a cell of palette indices into the 4bpp pixel data.

    The atlases are stored bottom-up, so the scanline of the cell's first row
    is the *highest* scanline of the cell and the rows run backwards.
    """
    row = y if image.top_down else image.height - 1 - y
    for dy in range(size):
        scanline = row + dy if image.top_down else row - dy
        base = image.pixel_offset + scanline * image.row_stride
        for dx in range(size):
            index = values[dy][dx]
            offset = base + (x + dx) // 2
            byte = pixels[offset]
            if (x + dx) % 2 == 0:
                byte = (byte & 0x0F) | (index << 4)
            else:
                byte = (byte & 0xF0) | index
            pixels[offset] = byte


def atlas_mean_gray(image, spec, table, *, only_kanji: bool = True) -> float:
    """Mean gray value per cell over the atlas (ink weight baseline)."""
    total = 0.0
    count = 0
    for entry in table.entries:
        if only_kanji and classify_char(entry.char) != "kanji":
            continue
        x, y = entry.coord(spec)
        for dy in range(spec.cell_size):
            for dx in range(spec.cell_size):
                total += image.gray(x + dx, y + dy)
        count += spec.cell_size * spec.cell_size
    return total / count if count else 0.0


def calibrate_threshold(histogram: dict[int, int], target: float,
                        floor: int, ceiling: int) -> tuple[int, float]:
    """Pick the coverage threshold whose rendered mean gray hits the target."""
    total = sum(histogram.values())
    best = (0, None)
    for threshold in range(0, 256):
        mean = sum(
            count * gray_for_coverage(value, threshold, floor, ceiling)
            for value, count in histogram.items()
        ) / total
        delta = abs(mean - target)
        if best[1] is None or delta < best[1]:
            best = (threshold, delta)
    threshold = best[0]
    mean = sum(
        count * gray_for_coverage(value, threshold, floor, ceiling)
        for value, count in histogram.items()
    ) / total
    return threshold, mean


def render_atlas(
    *,
    atlas_bytes: bytes,
    spec,
    table,
    jobs: list[tuple[str, int, int]],
    font_path: str,
    supersample: int,
    face_ratio: float,
    dilate_weight: float,
    threshold: int | None,
) -> tuple[bytes, dict]:
    image = read_bmp_bytes(atlas_bytes)
    ramp_grays, ramp_indices = palette_ramp(image.palette)
    floor, ceiling = ramp_grays[-1], ramp_grays[0]
    renderer = CellRenderer(
        font_path, spec.cell_size, supersample, face_ratio, dilate_weight
    )

    coverages: dict[str, list[int]] = {}
    missing: list[str] = []
    for char, _x, _y in jobs:
        if renderer.missing(char):
            missing.append(char)
            continue
        coverages[char] = renderer.dilated(renderer.coverage(char))

    histogram: dict[int, int] = {}
    for values in coverages.values():
        for value in values:
            histogram[value] = histogram.get(value, 0) + 1

    target = atlas_mean_gray(image, spec, table)
    if threshold is None:
        threshold, achieved = calibrate_threshold(
            histogram, target, floor, ceiling
        )
    else:
        achieved = sum(
            count * gray_for_coverage(value, threshold, floor, ceiling)
            for value, count in histogram.items()
        ) / max(1, sum(histogram.values()))

    pixels = bytearray(atlas_bytes)
    written = 0
    for char, x, y in jobs:
        if char not in coverages:
            continue
        values = coverages[char]
        grid = []
        for dy in range(spec.cell_size):
            row = []
            for dx in range(spec.cell_size):
                gray = gray_for_coverage(
                    values[dy * spec.cell_size + dx], threshold, floor, ceiling
                )
                row.append(0 if gray == 0 else nearest_index(gray, ramp_grays, ramp_indices))
            grid.append(row)
        write_cell(pixels, image, x, y, spec.cell_size, grid)
        written += 1

    out = bytes(pixels)
    changed = sum(1 for a, b in zip(atlas_bytes, out) if a != b)
    report = {
        "atlas": spec.bmp_name,
        "cell": spec.cell_size,
        "written": written,
        "missing_glyphs": missing,
        "threshold": threshold,
        "face_ratio": face_ratio,
        "dilate_weight": dilate_weight,
        "font_size": renderer.font.size,
        "face_box": list(renderer.face_box),
        "ramp_grays": ramp_grays,
        "ramp_indices": ramp_indices,
        "target_mean_gray": round(target, 2),
        "rendered_mean_gray": round(achieved, 2),
        "changed_bytes": changed,
    }
    return out, report


# --------------------------------------------------------------------------
# PNG preview
# --------------------------------------------------------------------------


def preview_sheet(out_bytes: bytes, spec, jobs, path: Path, columns: int = 16,
                  scale: int = 4) -> None:
    image = read_bmp_bytes(out_bytes)
    rows = max(1, (len(jobs) + columns - 1) // columns)
    cell = spec.cell_size
    width = columns * cell
    height = rows * cell
    canvas = [[0] * width for _ in range(height)]
    for index, (_char, x, y) in enumerate(jobs):
        col = index % columns
        row = index // columns
        for dy in range(cell):
            for dx in range(cell):
                canvas[row * cell + dy][col * cell + dx] = image.gray(x + dx, y + dy)
    out_rows = []
    for row in canvas:
        line = bytearray()
        for value in row:
            line.extend([value] * scale)
        for _ in range(scale):
            out_rows.append(bytes(line))
    write_png_gray(path, width * scale, height * scale, out_rows)


# --------------------------------------------------------------------------


def read_allocation(path: Path) -> list[dict]:
    import csv

    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    return [r for r in rows if r.get("kind") == "borrow"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--exe", type=Path, default=DEFAULT_EXE)
    ap.add_argument("--allocation", type=Path, default=DEFAULT_ALLOCATION)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    ap.add_argument("--font", default=DEFAULT_FONT)
    ap.add_argument("--supersample", type=int, default=4)
    ap.add_argument("--face-ratio", type=float, default=0.94)
    ap.add_argument("--dilate-weight", type=float, default=0.8,
                    help="neighbour weight used to snap strokes to the pixel grid")
    ap.add_argument("--threshold", type=int, default=None,
                    help="coverage threshold; default: calibrated to the atlas ink weight")
    ap.add_argument("--only", action="append", default=[],
                    help="render only these characters (repeatable)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if not args.allocation.exists():
        print(f"error: allocation table not found: {args.allocation}", file=sys.stderr)
        return 2

    borrow = read_allocation(args.allocation)
    if args.only:
        wanted = set(args.only)
        borrow = [r for r in borrow if r["char"] in wanted]
    if not borrow:
        print("nothing to render (no borrow rows)")
        return 1

    image = PEImage.from_path(args.exe)
    tables = load_charsets(image)

    from pm2_common import load_font_image

    reports = []
    for spec in (CHARSET_A, CHARSET_B):
        atlas, source = load_font_image(special=spec.bmp_name)
        # BmpImage.pixels holds the complete BMP file, header included.
        atlas_bytes = atlas.pixels
        x_key, y_key = ("a_x", "a_y") if spec is CHARSET_A else ("b_x", "b_y")
        jobs = [(r["char"], int(r[x_key]), int(r[y_key])) for r in borrow]
        out_bytes, report = render_atlas(
            atlas_bytes=atlas_bytes,
            spec=spec,
            table=tables[spec.name],
            jobs=jobs,
            font_path=args.font,
            supersample=args.supersample,
            face_ratio=args.face_ratio,
            dilate_weight=args.dilate_weight,
            threshold=args.threshold,
        )
        report["source"] = source
        reports.append(report)
        print(
            f"{spec.bmp_name}: wrote {report['written']} glyphs, "
            f"threshold={report['threshold']}, "
            f"ink {report['rendered_mean_gray']} vs original {report['target_mean_gray']}, "
            f"changed bytes={report['changed_bytes']}, "
            f"missing={len(report['missing_glyphs'])}"
        )
        if report["missing_glyphs"]:
            print("   missing glyphs: " + "".join(report["missing_glyphs"][:40]))
        if args.dry_run:
            continue
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / spec.bmp_name).write_bytes(out_bytes)
        preview_sheet(
            out_bytes,
            spec,
            jobs,
            args.out_dir / f"{Path(spec.bmp_name).stem}_borrow_sheet.png",
        )

    if args.dry_run:
        print("dry-run: nothing written")
        return 0

    report_path = args.out_dir / "render_report.json"
    report_path.write_text(
        json.dumps(reports, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"wrote {args.out_dir}")
    print(f"wrote {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
