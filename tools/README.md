# tools 目录说明

本目录保存项目的所有 Python 工具。按用途分为四类：核心流水线工具、数据审计工具（`audit/`）、模拟器/GDB 调试工具、上游参考工具（`upstream/`）。

所有脚本默认从**项目根目录**运行；`audit/` 下的新工具内部用 `Path(__file__).resolve().parents[2]` 推导项目根目录，默认路径不依赖当前工作目录。

推荐的 Python 解释器：

```bash
PY=/home/edo/.workbuddy/binaries/python/versions/3.13.12/bin/python3
```

---

## 1. 核心流水线工具（tools 根目录）

用于提取、生成、写回汉化盘，是正常构建链路的一部分。

| 工具 | 用途 |
|---|---|
| `config.py`（配 `pm3.toml`） | 分盘配置层：active_lang、每盘 charset/分配表/字体/补丁/标签路径 |
| `charset_lib.py` / `build_charset.py` | 冻结字符集定义与 manifest 生成（繁盘 标准表∪日语残留∪例外） |
| `t2z_convert.py` | 全量译文繁体化整理（OpenCC s2tw + 词表，差异报告 + 入库） |
| `alloc_full.py` | 全量预分配（原生槽优先 → 空白 donor → 噪声；断言一槽一字） |
| `gate_charset.py` | 字符集门禁：manifest/分配表/译文/标签/字形全量对齐，越界退出 1 |
| `extract_dc_disc.py` | 从 DC 镜像按 manifest 提取文件 |
| `extract_dc_evx.py` | 解压 ABP_/EVX0 容器；提供 `decompress()` 给其他工具复用 |
| `extract_pm3_images.py` | 从 DC 镜像与 XP FPA 提取全部图片资源到 `pm3source/pics/`（BMP 转换、WIC 解压、生成 INDEX） |
| `pack_dc_evx.py` | 重新打包 ABP_/EVX0 |
| `patch_evx_text.py` | 按槽位分配把译文写回 EVX；提供 `SjisEncoder` / `decode_sjis()` |
| `write_dc_disc.py` | 按 Track LBA 把补丁文件写回 CUE/BIN 镜像 |
| `patch_hidden_talk.py` | 生成 Track5 隐藏区 NAMEIN/_talk0..2 的 ABP 补丁（含 NAMEIN_OVERRIDES）；`--equal-length [NAME...]` 启用等长回填（不足补 0x20、超长报错，f8 锚点不移动），默认 NAMEIN |
| `patch_hidden_ui.py` | 隐藏区 96 状态容器高频 UI 标签等长汉化（词表 data/text/ui_labels.json） |
| `patch_hidden_fill.py` | 隐藏区容器批量填入 XP 官方繁中（读 DB hidden_seg_map，等长整段替换 + 控制码指纹硬门，按 pair/score 准入，产出缺失清单 work/hidden-align/） |
| `align_hidden_containers.py` | DC 隐藏区 100 容器 ↔ XP 143 EVX 结构对齐入库（hidden_files/hidden_seg_map） |
| `gft_slots.py` / `alloc_gft_slots.py` | GFT 字库槽位统计与分配 |
| `write_gft_glyphs.py` | 把字形写入 GFT 字库 |
| `match_translations.py` | 原文与 XP 译文匹配 |
| `export_all_text.py` / `export_pm3xp_text.py` | 导出文本表 |
| `export_matches_csv.py` / `query_text.py` | 导出/查询匹配结果 |
| `repair_macro_mismatch.py` / `apply_manual_translation.py` | 宏占位符修复与人工译文应用 |

---

## 2. 数据审计工具（tools/audit/）

这些工具由 `work/dbg/` 下的一次性调试脚本规范化而来，用于**验证数据层正确性**，不参与构建。全部支持 `--help`。

### 2.1 镜像/扇区级

```bash
# 逐 2352 字节扇区比较原版与补丁盘，映射回 manifest 文件与隐藏区槽位
$PY tools/audit/disc_sector_diff.py
# 校验补丁文件是否按 manifest LBA 正确写回镜像
$PY tools/audit/verify_disc.py out/pm3-hant patches
```

- `disc_sector_diff.py`：默认 `reference/dc-game` 对 `out/pm3-hant`；输出 `work/dbg/sector-diff-hant.json`。关键判据：`unexpected changes: 0`。
- `verify_disc.py`：默认 manifest `data/file_manifest.csv`；输出 `OK/FAIL` 计数，失败时退出码 1。

### 2.2 EVX/ABP 解码级

```bash
# 解压并校验 EVX0 结构不变量（magic/f4/f8/长度）
$PY tools/audit/evx_decode_audit.py reference/dc-game-extracted/EVX

# 对比原版与补丁 EVX 的文本段差异
$PY tools/audit/evx_segment_diff.py --only 2INIT,2NAMEIN,BIRTHDAY --max 12

# 反推 ABP LZSS 语义（off/ridx/zero_term 组合），用 44 个原版 EVX 做自洽校验
$PY tools/audit/abp_semantics_probe.py
```

### 2.3 隐藏区/姓名输入专项

```bash
# 对比隐藏区 NAMEIN/_talk0..2 的逐段文本
$PY tools/audit/hidden_segment_diff.py --version hant --max 40

# 按 seq 并排显示 DC 原文、XP 译文、补丁文本
$PY tools/audit/namein_align_probe.py

# 检查补丁是否改变了 %macro 占位符
$PY tools/audit/macro_placeholder_check.py
```

已确认：当前补丁中 `HIDDEN/NAMEIN` 的 seg24/25 是修正后的「名字/姓氏」，不再互换。

### 2.4 隐藏区回填结果自检

```bash
# 四查：控制码指纹 / %macro 与 #nn 占位符 / ASCII 数字 / 汉字零重叠（jp2t 归一）
# 输出 work/hidden-align/verify/checklist.csv（逐段 OK/WARN/FAIL）
$PY tools/audit/verify_applied_segments.py

# 生成实机核对清单（按屏幕分组、合并 46 个职业文件里的重复副本）
$PY tools/make_verify_checklist.py

# 生成下一轮待复核清单（低分 561 / 配对存疑 725（剔除 dc-only）/ 超长 79 / 缺字 1）
$PY tools/make_review_checklist.py
```

判据：`FAIL` 只允许出现 0 条；`WARN` 目前仅提示「译文比日文短」（正常，中文更紧凑）。
`ctrl-mismatch` 表示 XP 段的坐标/换行码与 DC 不同，**禁止**等长回填（会把文字画到错误位置）。

### 2.4 文本来源/控制码/菜单专项

```bash
# 全盘 SJIS 文本/hex 搜索并映射到 manifest 文件（改 UI 前先溯源真实来源）
$PY tools/audit/find_bytes_in_disc.py

# 提取 EXE 内嵌 SJIS 串（PRIMA2.EXE/PM3.EXE 等）到 work/exe-strings/
$PY tools/audit/extract_exe_strings.py

# 审计 EVX 控制码（\x1b 序列）在补丁中是否丢失
$PY tools/audit/evx_control_diff.py

# 逐行可见宽度审计：对比原版/补丁菜单段行宽分布，捕捉"幻影折行"（补格溢出窗口宽导致菜单上移/裁切）
$PY tools/audit/evx_line_width_audit.py

# 借字码位同代性验证：镜像已填段 vs 当前分配表重编码，分配表演进后必跑
$PY tools/audit/borrow_code_consistency.py --limit 40
```

---

## 3. 模拟器/GDB 调试工具（tools 根目录，保留）

- `gdb_rsp_client.py`：Python GDB RSP 客户端，卡死时抓 SH4 现场。
- `sh4dis.py`：SH-4 反汇编辅助。
- `run_flycast.sh` / `run_flycast_dbg.sh`：启动脚本。

> 注意：TEA 异常捕获（tea-*）、崩溃捕获（catch-death*）、fixA 补丁（gen-fixA-patch/fixA-autopsy）
> 等死机调查期一次性工具已随结案清理，git 历史（fbce25a）可恢复。

---

## 4. 上游参考与测试工具

- `upstream/prism_dc_cn/`、`upstream/RentAHeroNo1-ChinesePatch-Dreamcast/`、`upstream/deSPIRIA-ReWrite-CN/`、`upstream/UniversalDreamcastPatcher/`：第三方参考实现，只读，不要修改。
- `udp-size-test/`：Universal Dreamcast Patcher 补丁格式测试台。

---

## 5. 给 Agent 的约定

1. 需要验证补丁数据是否正确时，优先使用 `tools/audit/` 下的工具，不要临时重写 `work/dbg/` 里的一次性脚本。
2. 这些脚本默认路径均相对项目根目录；不要在工具里写死 `/home/edo/chn-pm3`。
3. 修改任何审计工具后，至少跑一次 `--help` 和对应 smoke test。
4. `tools/audit/` 是新规范化目录；`work/dbg/` 中的同名 `.py` 是历史一次性脚本，保留作为取证记录但不再维护。
5. 分盘构建（devdocs/007）用 `--lang zht|zhs`；`SjisEncoder` 对登记在 `pm3.toml` 的分配表自动加载冻结集，越界字直接报错。全量校验跑 `tools/gate_charset.py --lang zht`。
