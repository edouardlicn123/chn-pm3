#!/bin/bash
# Flycast 启动包装脚本（美少女梦工场 DC 汉化测试）
# 崩溃原因：/dev/shm 默认只有 10M，flycast 启动时分配 VMEM 需要更大的 tmpfs，
#          系统重启后挂载丢失会导致秒崩退出。这里启动前确保挂载 2G tmpfs。

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

# /dev/shm 不足 2G 时重新挂载
SHM_SIZE=$(df -B1 --output=size /dev/shm | tail -1 | tr -d ' ')
if [ "${SHM_SIZE:-0}" -lt 2000000000 ]; then
    mount -t tmpfs -o size=2G,mode=1777 tmpfs /dev/shm 2>/dev/null
fi

export DISPLAY="${DISPLAY:-:0}"

# 用法：
#   tools/run_flycast.sh [镜像目录或 .cue] [flycast 额外参数...]
#   A 盘基线 = out/pm3-hant   B 盘对照 = out/pm3-hant-ui-dev/b-font-orig
#   C 盘含 UI 标签 = out/pm3-hant-ui-dev/c-ui-labels
#   繁盘标准制 = out/pm3-zht（默认）
DEFAULT_CUE="$ROOT/out/pm3-zht/Princess Maker Collection (Japan).cue"
CUE="$DEFAULT_CUE"
if [ $# -gt 0 ]; then
    case "$1" in
        *.cue) CUE="$1"; shift ;;
        */)    CUE="$1/Princess Maker Collection (Japan).cue"; shift ;;
    esac
fi
exec /home/edo/flycast-app/usr/bin/flycast "$CUE" "$@"
