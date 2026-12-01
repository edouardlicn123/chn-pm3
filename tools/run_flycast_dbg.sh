#!/bin/bash
# Flycast 调试模式启动（美少女梦工场卡死排查）
# - 自编译 ENABLE_GDB_SERVER 版，端口 3263（Debug.GDBEnabled=1）
# - TRACE 级日志写入 flycast.log（cwd 下）
# - stdout 重定向捕获 WinCE 串口调试输出（Debug.SerialConsoleEnabled=1）
# 卡死后执行: python3 /home/edo/chn-pm3/tools/gdb_rsp_client.py
#   （连接即自动中断模拟，然后 regs / code / dump / c）

SHM_SIZE=$(df -B1 --output=size /dev/shm | tail -1 | tr -d ' ')
if [ "${SHM_SIZE:-0}" -lt 2000000000 ]; then
    mount -t tmpfs -o size=2G,mode=1777 tmpfs /dev/shm 2>/dev/null
fi

export DISPLAY="${DISPLAY:-:0}"
mkdir -p /home/edo/chn-pm3/work/dbg
cd /home/edo/chn-pm3/work/dbg

# stdout/stderr 落盘：stderr 含 flycast 日志 + DebugAgent 输出；stdout 含 WinCE 串口输出
# 卡死后直接 tail -100 stderr.log / grep WinCE stdout.log 即可，不依赖后台任务缓冲
exec >>stdout.log 2>>stderr.log

ulimit -c unlimited 2>/dev/null

GDB_BIN=/home/edo/chn-pm3/work/tmp/gdb-build/build/flycast
[ -x "$GDB_BIN" ] || { echo "debug flycast binary missing: $GDB_BIN"; exit 1; }

# 可用环境变量 DISC 指定镜像；默认汉化版 pm3-hant
DISC="${DISC:-/home/edo/chn-pm3/out/pm3-hant/Princess Maker Collection (Japan).cue}"

exec "$GDB_BIN" \
    -config log:Verbosity=6 \
    -config log:LogToFile=1 \
    -config Debug:SerialConsoleEnabled=1 \
    -config Debug:GDBEnabled=1 \
    -config Debug:GDBPort=3263 \
    "$DISC" "$@"
