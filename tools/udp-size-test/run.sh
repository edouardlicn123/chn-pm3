#!/usr/bin/env bash
# Reproduce the GDI size investigation end-to-end (headless, no wine/GUI).
#
# Requires: .NET 8 SDK, the UDP source checkout under tools/upstream/, and the
# original CUE/BIN. Every rebuild copies ~1.2 GB and takes a few minutes.
#
# Environment overrides:
#   DOTNET       dotnet binary (default: dotnet on PATH)
#   UDP_SRC_CUE  source image (default: reference/dc-game/*.cue)
#   UDP_WORK     scratch/output dir (default: work/udp-size-repro)
#   UDP_STEPS    subset: "A" "B" "C" "D" "E" (default: "A B C D E")
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
UPSTREAM="$ROOT/tools/upstream/UniversalDreamcastPatcher/src/UniversalDreamcastPatcher.Core"
SRC_CUE="${UDP_SRC_CUE:-$ROOT/reference/dc-game/Princess Maker Collection (Japan).cue}"
DOTNET="${DOTNET:-dotnet}"
WORK="${UDP_WORK:-$ROOT/work/udp-size-repro}"
STEPS="${UDP_STEPS:-A B C D E}"

export DOTNET_CLI_HOME="${DOTNET_CLI_HOME:-$HOME/.workbuddy/dotnet-home}"
export DOTNET_NOLOGO=1 DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
export TMPDIR="${TMPDIR:-$HOME/.workbuddy/tmp}"
mkdir -p "$WORK" "$TMPDIR" "$DOTNET_CLI_HOME"

if [ ! -f "$UPSTREAM/UniversalDreamcastPatcher.Core.csproj" ]; then
  echo "ERROR: UDP source missing. Clone it into tools/upstream/UniversalDreamcastPatcher" >&2
  exit 1
fi
if [ ! -f "$SRC_CUE" ]; then
  echo "ERROR: source image not found: $SRC_CUE" >&2
  exit 1
fi

echo "== 1/4 prepare headless Core =="
python3 "$HERE/prepare_core.py" "$UPSTREAM" "$HERE/build/Core"

echo "== 2/4 build harness =="
"$DOTNET" build "$HERE/harness.csproj" -c Release -o "$HERE/bin"

echo "== 3/4 generate DCP patches =="
python3 "$HERE/make_patches.py" "$WORK"

run_case() {
  local tag="$1" patch="$2" outdir="$3" fmt="$4"
  mkdir -p "$outdir"
  echo "== case $tag : $patch -> $fmt =="
  set +e
  "$DOTNET" "$HERE/bin/harness.dll" "$SRC_CUE" "$WORK/$patch" "$outdir" "$fmt" \
      > "$WORK/run-$tag.log" 2>&1
  local rc=$?
  set -e
  grep -E '^(SUCCESS|ERROR|FOLDER|FILES_)' "$WORK/run-$tag.log" || true
  echo "exit=$rc"
}

verify_edit() {
  # Read the replaced/added files straight back out of the produced GDI.
  local gdi="$1"
  if [ ! -f "$gdi/disc.gdi" ]; then
    echo "  verify_edit: no disc.gdi, skip"
    return
  fi
  local mark
  mark="$(python3 -c "import sys;sys.path.insert(0,'$HERE');from make_patches import REPLACE_MARK;print(REPLACE_MARK.decode())")"
  echo "  -- verify overwrite --"
  python3 "$HERE/verify_replace.py" "$gdi" EVX/1END.EVX \
      --expect-mark "$mark" --expect-size 8388608 | grep -E '找到|匹配|RESULT' || true
  echo "  -- verify added file --"
  python3 "$HERE/verify_replace.py" "$gdi" CHNTEST.TXT \
      --expect-size 28 | grep -E '找到|匹配|RESULT' || true
}

for step in $STEPS; do
  case "$step" in
    A) run_case A empty.dcp "$WORK/out-empty" Gdi ;;
    B) run_case B big.dcp   "$WORK/out-big"   Gdi ;;
    C) run_case C huge.dcp  "$WORK/out-huge"  Gdi ;;
    D) run_case D empty.dcp "$WORK/out-cue"   CueBin ;;
    E) run_case E edit.dcp  "$WORK/out-edit"  Gdi
       verify_edit "$WORK/out-edit/edit [GDI]" ;;
    *) echo "unknown step $step" >&2; exit 2 ;;
  esac
done

echo "== 4/4 compare =="
python3 "$HERE/compare.py" "$WORK/out-empty" "$WORK/out-big" "$WORK/out-huge" "$WORK/out-edit" 2>/dev/null || true
echo
echo "Logs: $WORK/run-*.log ; outputs: $WORK/out-*/"
