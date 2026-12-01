#!/usr/bin/env bash
# 重新下载参考项目的工具与文档到 tools/upstream/
# 来源均为公开 GitHub 仓库；授权见各子目录 LICENSE / README。
set -u
cd "$(dirname "$0")"

get() {
  local url="$1" dest="$2"
  if [ -s "$dest" ]; then
    echo "SKIP $dest"
    return 0
  fi
  mkdir -p "$(dirname "$dest")"
  if curl -sSfL --retry 5 --retry-delay 2 --max-time 120 "$url" -o "$dest"; then
    echo "OK   $dest $(wc -c < "$dest")"
  else
    echo "FAIL $dest"
    rm -f "$dest"
    return 1
  fi
}

P="https://raw.githubusercontent.com/BSoD123456/prism_dc_cn/master"
R="https://raw.githubusercontent.com/FibrizoReturns/RentAHeroNo1-ChinesePatch-Dreamcast/main"
D="https://raw.githubusercontent.com/zhaohuahua7-web/deSPIRIA-ReWrite-CN/main"

fail=0

# prism_dc_cn — 完整工具链与字体资产
for f in LICENSE .gitignore README.md \
         charset.py findstr.py fondrw.py fonfile.py fonmkr.py main.py maker.py \
         mark.py modzh_ipt.py report.py scode.py script.py sdcmp.py sdialog.py \
         sect.py semit.py smod.py tst_recur.py \
         assets/README.md assets/OFL-License-RHR.txt tools/README.md \
         tips/ghidra_funcs.c; do
  get "$P/$f" "prism_dc_cn/$f" || fail=$((fail+1))
done
get "$P/assets/ResourceHanRoundedCN-Regular.ttf" "prism_dc_cn/assets/ResourceHanRoundedCN-Regular.ttf" || fail=$((fail+1))
get "$P/tools/buildgdi.exe" "prism_dc_cn/tools/buildgdi.exe" || fail=$((fail+1))

# Rent-A-Hero No.1 — 字库工艺文档与比对脚本
for f in README.md README_EN.md CHANGELOG.md INSTALL.md tools/compare_track03.py; do
  get "$R/$f" "RentAHeroNo1-ChinesePatch-Dreamcast/$f" || fail=$((fail+1))
done
get "$R/docs/%E6%8A%80%E6%9C%AF%E8%AF%B4%E6%98%8E.md" "RentAHeroNo1-ChinesePatch-Dreamcast/docs/技术说明.md" || fail=$((fail+1))

# deSPIRIA — 补丁工具与说明
for f in README.md CHANGELOG.md LICENSE RELEASE_NOTES_build43.md \
         tools/apply_patch.ps1 tools/create_patch.py; do
  get "$D/$f" "deSPIRIA-ReWrite-CN/$f" || fail=$((fail+1))
done

echo "=== download finished, failures=$fail ==="
exit $fail
