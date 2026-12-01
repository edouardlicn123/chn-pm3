#!/usr/bin/env python3
"""Make a headless-buildable copy of Universal Dreamcast Patcher's Core project.

The upstream Core project references a private NuGet package (UdpNatives, which
ships xdelta3/CHD native binaries) and derives its assembly version from a
version.txt two directories up. Neither is available/needed for a pure GDI
rebuild with whole-file patches. This script copies Core and rewrites the
.csproj so `dotnet build` works with only the public System.IO.Hashing package.

Usage:
  python3 prepare_core.py <upstream Core dir> <output Core dir> [version]
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    src = Path(sys.argv[1]).resolve()
    dst = Path(sys.argv[2]).resolve()
    version = sys.argv[3] if len(sys.argv) >= 4 else "2.1.9.0"

    csproj = src / "UniversalDreamcastPatcher.Core.csproj"
    if not csproj.is_file():
        print(f"ERROR: not a Core project: {src}", file=sys.stderr)
        return 1

    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)

    p = dst / csproj.name
    s = p.read_text(encoding="utf-8")

    # 1) Replace the version-deriving PropertyGroup with a fixed version.
    fixed = (
        "  <PropertyGroup>\n"
        f"    <Version>{version}</Version>\n"
        f"    <AssemblyVersion>{version}</AssemblyVersion>\n"
        f"    <FileVersion>{version}</FileVersion>\n"
        "  </PropertyGroup>"
    )
    s, n = re.subn(
        r"  <PropertyGroup>\s*<!-- Read and parse version.*?</PropertyGroup>",
        lambda _m: fixed,
        s,
        count=1,
        flags=re.S,
    )
    if n != 1:
        print("WARNING: version PropertyGroup not matched; using upstream", file=sys.stderr)

    # 2) Drop the private native package; keep System.IO.Hashing (public).
    s, n2 = re.subn(r'^\s*<PackageReference Include="UdpNatives".*?\n', "", s, flags=re.M)
    if n2 == 0:
        print("WARNING: UdpNatives reference not found", file=sys.stderr)

    p.write_text(s, encoding="utf-8")
    print(f"prepared {dst} (version {version}, UdpNatives removed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
