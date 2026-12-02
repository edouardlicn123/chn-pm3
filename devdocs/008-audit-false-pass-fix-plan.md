# 计划：审计假通过根因修复 + 收尾清理

日期：2026-12-03
状态：执行中（审计脚本与 3 处行宽数据已修复并验证；剩余路径/文档/控制符收尾）
前置：[004-exe-embedded-text-plan.md](004-exe-embedded-text-plan.md)（其行宽「0 风险」结论曾由本计划订正审计数据源后才成立）

## 1. 背景与根因

本轮发现 `tools/audit/` 下多个审计脚本存在**假通过**：脚本正常退出、报告「0 风险 / OK」，但实际未检查任何数据，使 `devdocs/004` 记录了一个无证据支撑的「行宽 0 风险」结论。

| 脚本 | 根因 | 假通过表现 |
|---|---|---|
| `evx_line_width_audit.py` | 查 `pm3xp.zh_hant`，该列恒为 NULL（pm3xp 文本存 `units.text`）→ 参与判定的菜单段 = 0 | 报告「行宽溢出风险: 0 处」但实际 0 段参与判定 |
| `verify_applied_segments.py` | 始终 `return 0` | 即使有 FAIL 也退出 0 |
| `evx_control_diff.py` | 无差异计数、不按差异退出 | 有控制符丢失也退出 0 |
| `macro_placeholder_check.py` | 无计数、不按不一致退出 | 宏占位符不一致也退出 0 |

**订正原则**（贯穿本计划）：审计失败必须**非零退出**；「测了什么」必须打印计数；结论必须有独立于被测实现的对照量（见 004 同款教训）。

## 2. 已完成（附验证证据）

### 2.1 审计脚本修复

- `evx_line_width_audit.py`：改为直接比对**解压后的二进制**（原始 `reference/dc-game-extracted/EVX/*.EVX` vs 补丁 `patches/EVX-{hant,hans}/*.EVX`），解压偏移 `0x18`、剥 16 字节头、按 `\x00` 分段；新增 `--version {hant,hans}`；打印检查文件数/段数/参与判定菜单段数；**有风险即退出 1**。
- `verify_applied_segments.py`：`return 1 if cnt["FAIL"] else 0`。
- `evx_control_diff.py`：新增 `total_diffs`，打印「共 N 个文件、M 处差异」，**有差异即退出 1**。
- `macro_placeholder_check.py`：新增 `checked`/`mismatches` 计数与汇总行，**不一致即退出 1**。

### 2.2 真实行宽溢出修复（数据层，经管线生成）

审计订正后浮出 3 处真实溢出。编辑 DB `data/text/pm_text.sqlite3`（备份 `/tmp/pm_text.sqlite3.bak-linewidth`），再用 `patch_evx_text.py --only` 仅重生成受影响文件（避免覆盖 `2EVENT.EVX` 的 `patch_recode_borrow.py` 后处理 recode）。

| unit_id | file:seg | 旧（宽度） | 新（宽度） |
|---|---|---|---|
| 237 | 2INIT.EVX seg42 | `季節性的考試時用` (28) | `季節考試用` / `季节考试用` (22) |
| 1110 | 2M03.EVX seg214 (DB seq=212) | line3 `就因為是貴族，所以才要變強` (26) | `是貴族就要變強` / `是贵族就要变强` (14) |
| 2866 | BDYTEST.EVX seg18 | `貧乏症`(6)+`滿面春風`(8) → 24 | `貧乏`/`贫乏`(4)+`春風`/`春风`(4) → 18 |

重生成命令（已验证退出 0）：
```
python3 -B tools/patch_evx_text.py --version hant --only 2INIT,2M03,BDYTEST --out-dir patches/EVX-hant
python3 -B tools/patch_evx_text.py --version hans --only 2INIT,2M03,BDYTEST --out-dir patches/EVX-hans
```

### 2.3 杂项修复

- 新增 `.gitmodules`（子模块 `tools/upstream/UniversalDreamcastPatcher`，钉 commit `b3c73161…`）；此前 gitlink 存在但缺 `.gitmodules`，`git submodule status` 报错。
- `.gitignore` 增加 `data/text/*.sqlite3.bak-*`。
- `git rm --cached` 移除误追踪的全量文本备份 `data/text/pm_text.sqlite3.bak-ai`(28.5MB) 与 `.bak-hans`(29.6MB)（**文件保留在磁盘**，仅移出 git 追踪；遵守不提交全量游戏文本的红线）。
- `tools/run_flycast.sh`、`tools/run_flycast_dbg.sh`：引入 `ROOT="$(cd "$(dirname "$0")/.." && pwd)"`，替换硬编码项目路径（外部模拟器安装路径 `/home/edo/flycast-app/...` 不动）。

### 2.4 当前审计快照（2026-12-03 实测）

| 审计 | hant | hans | 退出码 |
|---|---|---|---|
| 行宽 `evx_line_width_audit.py` | 44 文件 / 50 菜单段 / **0 风险** | 44 / 54 / **0 风险** | 0 / 0 |
| 解码 `evx_decode_audit.py` | OK=44 FAIL=0 | OK=44 FAIL=0 | 0 / 0 |
| 控制符 `evx_control_diff.py` | 10 文件 / **23 处差异**（见 §3.3） | — | 1（正确报告已知遗留） |
| 宏 `macro_placeholder_check.py` | 94 段 / 0 不一致 | — | 0 |
| 应用校验 `verify_applied_segments.py` | FAIL=0 | — | 0 |

## 3. 剩余工作（按优先级）

### 3.1 [P0] tools 中硬编码 `/home/edo/chn-pm3` 绝对路径清理

**约束**：项目约定工具内不得硬编码 `/home/edo/chn-pm3`（`tools/README.md`）；路径须相对仓库根计算。
**ROOT 推导**：
- `tools/*.py`（直接在 tools/ 下）→ `Path(__file__).resolve().parents[1]` = 仓库根
- `tools/audit/*.py` → `parents[2]`

**待改文件**（13 个 .py）：
- `sys.path.insert(0, '/home/edo/chn-pm3/tools')` 类（脚本自身在 tools/，import 同目录 `gdb_rsp_client`）→ 改为 `str(Path(__file__).resolve().parent)`：
  `catch-death.py:7`、`catch-death2.py:13`、`tea-capture.py:6`、`tea-dump-ram.py:4`
- `OUT`/`SRC`/`SNAP`/`CUR`/`D` 指向 `work/...` 的常量 → 改为 `ROOT / "work/..."`：
  `tea-capture.py:9`、`tea-dump-ram.py:7`、`tea-analyze.py:5`、`tea-analyze2.py:5`、`tea-analyze3.py:5,37`、`tea-analyze4.py:5`、`fixA-autopsy.py:5`、`gen-fixA-patch.py:6,7`、`sh4dis.py:5,65`
- `export_pm3xp_text.py:51` 函数默认参数 `root="/home/edo/chn-pm3"` 与 `:102` 回落 → 默认 `Path(__file__).resolve().parents[1]`
- `export_all_text.py:384` 仅 help 文本示例 `e.g. /home/edo/chn-pm3` → 改为 `.`（低优先，可顺手改）

**执行步骤**：逐个 Read 确认 `Path`/`os` 是否已 import（缺则补 `from pathlib import Path`），再 Edit；改完 `python3 -B -m py_compile` 全部 13 文件。
**验证**：`grep -rn '/home/edo/chn-pm3' tools/*.py` 无输出；`py_compile` 全过；`tools/pm2/README.md:27` 等文档示例同步改 `.`（见 §3.2）。
**风险**：这些是取证/调试脚本，改动不影响主构建管线；但必须保持原有语义（路径指向不变，只是从绝对变相对）。

### 3.2 [P1] 文档漂移订正

| 位置 | 漂移 | 订正 |
|---|---|---|
| `devdocs/INDEX.md:29` + `docs/experience-and-methodology.md`（约 L49） | 写「26 处」控制符差异 | 改为 **23 处**（实测） |
| `devdocs/004-exe-embedded-text-plan.md` L113–121 | 「行宽 0 风险」结论来自当时未订正的审计 | 保留结论（现已证据成立），追加一句：审计脚本数据源已订正（原查 0 段），结论方为有效 |
| `devdocs/INDEX.md` 时间线 | 缺 008 | 追加 008 行 |
| 若干文档示例写死 `/home/edo/chn-pm3`：`data/text/README.md:24,27`、`README.md:32`、`tools/pm2/README.md:27`、`devdocs/005-PM2翻译计划.md:4` 等「范围：」行 | 绝对路径示例 | 改为 `.` 或 `$(pwd)` 或仓库相对描述（「范围：」行属描述性，可选） |
| 生成产物 `data/text/pm2_controls_summary.json`、`pm2_string_stats.json` 内嵌旧路径 | 生成输出 | 重新生成覆盖（低优先，或留待下次生成） |

**待核实**：`devdocs/` 下是否存在 `PLAN.md`（ls 仅见 `001-PLAN.md`）；原 summary 提到的「7 个失效相对链接」需确认实际文件——若在 `001-PLAN.md` 内引用了 `docs/` 下文件却未加 `../docs/` 前缀，则修正前缀。执行时先 `grep` 定位再改，不臆断。

**验证**：`grep -rn '26 处\|26处' devdocs docs` 仅命中历史叙述（应改 23）；Markdown 链接 `grep -rn '\[.*\](\.\./docs'` 与实际文件存在性核对。

### 3.3 [P2] 23 处控制符差异（需用户决策）

`evx_control_diff.py` 报告 10 个文件 23 处差异，性质为：原始 EVX 中存在的装饰字形引用 `\x1b#NN\x1b#`（如 `\x1b#09\x1b#` 对应「美」）在翻译时丢失。这是**翻译质量遗留**，非管线 bug（审计现已正确报告并退出 1）。

**选项**（请用户定）：
- **A. 现在修**：用 `evx_control_diff.py` 输出的 seg→原始文本，按 `raw_hex == segment.hex()` 映射到 `units` 行（`source='dc'`, `rel_path='EVX/<name>.EVX'`），把 `\x1b#NN\x1b#` 对补回 `units.zh_hant`/`zh_hans`，重生成 `patches/EVX-{hant,hans}`，再对 `2EVENT`/`3M01` 重跑 `patch_recode_borrow.py`。
- **B. 留待下一轮 DB 修稿**：保持审计退出 1 作为门禁提醒，本计划不动这 23 行译文。

**红线**：不得直接手改二进制；所有文本改动走 DB → `patch_evx_text.py` 管线；重生成后必须复核 `2EVENT.EVX` seg4094 recode `0x88AE` 未被覆盖。

### 3.4 [P3] 权限位噪音（可选）

`git status` 显示 ~296 项变更，其中约 204 项是跨文件系统拷贝到 `/media` 导致的纯权限位变化（`100644→100755`），非内容改动。`git diff --check` 干净。

**处理**（仅在用户要求时）：`git config core.fileMode false` 或批量 `chmod` 回退；不属 bug 修复。

### 3.5 [P4] 最终验证收口

全部改动后执行：
```bash
# 语法
python3 -B -m py_compile <所有改动的 .py>
bash -n tools/run_flycast.sh tools/run_flycast_dbg.sh tools/upstream/download.sh
# 审计
python3 -B tools/audit/evx_line_width_audit.py            # 0 风险, exit 0
python3 -B tools/audit/evx_line_width_audit.py --version hans
python3 -B tools/audit/evx_decode_audit.py patches/EVX-hant   # 44/44
python3 -B tools/audit/evx_decode_audit.py patches/EVX-hans
python3 -B tools/audit/evx_control_diff.py >/dev/null; echo $?  # 1（23 已知，除非 §3.3 选 A）
python3 -B tools/audit/macro_placeholder_check.py; echo $?      # 0
# 卫生
git -C /media/edo/data/git/chn-pm3 diff --check           # 干净
git -C /media/edo/data/git/chn-pm3 submodule status       # 正常工作
git -C /media/edo/data/git/chn-pm3 ls-files | grep '\.bak'  # 应无 .bak
grep -rn '/home/edo/chn-pm3' tools/*.py tools/audit/*.py  # 应无输出
```

## 4. 不做的事 / 红线

- **不自动 commit / push**（用户未要求）。
- 不重生成全部 44 个补丁——会覆盖 `2EVENT.EVX` 的 recode；只用 `--only` 触碰目标文件。
- 不假设任意 CJK 字符可编码：编辑 DB 文本后必须跑 `patch_evx_text.py` 回读验证，未分配槽位即报错（本轮已踩：`坚` 无槽位）。
- 不直接手改二进制补丁；文本改动唯一通路 = DB → `patch_evx_text.py`。
- 不把全量游戏文本/资源提交进 git（`.bak` 已移出追踪）。
- 不修改 `devdocs/` 中已完结文档的正文结论；若需订正走「头部追加 ERRATA 块 + 新建接替文档」路线（本计划对 004 的处理是追加说明而非改结论，因结论本身现已成立）。
