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

# 当前指向 C 盘（UI 标签中文版，2026-12-02 用户切换）：
#   A 盘基线   = out/pm3-hant
#   B 盘对照   = out/pm3-hant-ui-dev/b-font-orig（字库原版）
#   C 盘最新   = out/pm3-hant-ui-dev/c-ui-labels（+73 容器状态标签中文）
exec /home/edo/flycast-app/usr/bin/flycast \
    "$ROOT/out/pm3-hant-ui-dev/c-ui-labels/Princess Maker Collection (Japan).cue" "$@"
