# 计划：审计假通过根因修复 + 收尾清理

日期：2026-12-03
状态：**全部完成**（2026-12-03 10:00）；P0/P1/P2/P4 收口，P3 权限位噪音按约定未动
进度更新（2026-12-03 10:00）：
- §3.1 [P0] 完成：上一轮文件整理已删除 tea-*/catch-death*/fixA-* 脚本，仅 export_all_text.py help 示例改 `.`。tools 全局硬编码 0 命中，py_compile 全过。
- §3.2 [P1] 完成：INDEX.md 补 008 行、26→23 订正；004 正文"26 处"按红线保留为历史叙述、头部加订正块；文档绝对路径示例改相对；两个 pm2 JSON 内嵌路径改相对。
- §3.3 [P2] 完成——**定性翻转 + 审计订正**（用户先选 A「补回」，dump 取证后改选「订正审计误报」）：
  - 23 个差异段的真因不是控制符丢失，而是**装饰字形随意译被合法替换**：日文 `\x1b#09\x1b#麗`（美术「美」+麗）→ 中文「漂亮」、`切\x1b#19\x1b#琢磨` → 「競爭心」，两个装饰字无中文对应语义，按项目既定译法整体省略（铁证：`tools/apply_manual_translation.py:19` 注释 + `docs/ai-translations.md` 全部 260 条底稿）。
  - 数字分布：原版 10 种 #NN 码，8 种色码（04/05/06/08/0A/0B/0E/17）补丁数量完全一致，仅 #09(24→0)、#19(1→0) 被省略 → 证明只丢了"有意译的两个美术字"，色码零丢失。机械补回会渲染出「美漂亮」，属错误。
  - 处置：`evx_control_diff.py` 的 `ctrl_profile()` 把 `#09`/`#19` 装饰对**成对剔除后再取签名**（白名单 `DECOR_GLYPHS`，其他 #NN 色码仍严格参与比对），并计数合法省略数（25 对/23 段）。审计现 exit 0。反向验证：人为删色码 #0B 仍 exit 1（门禁未放松）；装饰省略正确放行。
  - 译文零改动、实机零风险；本项从"翻译质量遗留"重分类为"审计误报"。
- §3.5 [P4] 完成：全部审计 exit 码符合预期（行宽 0/0、解码 44/44、宏 0、应用 0 FAIL、控制符修正后 exit 0 + 合法省略 25 对）；git diff --check clean。
- 跨会话修复：008 §2.3 的 .gitmodules+gitlink 与本会话"排除非代码类"决策碰撞（gitlink 已移除），依用户最新决策移出 .gitmodules 追踪（磁盘保留）、.gitignore 补 .gitmodules 与 out/ 忽略。
- §3.4 [P3] 未动：权限位噪音（core.fileMode）属非 bug 的可选项，按约定仅在用户要求时处理。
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

### 3.3 [P2] 23 处控制符差异 —— 已完成（定性：审计误报，非译文缺陷）

`evx_control_diff.py` 曾报告 10 文件 23 处差异。dump 取证后定性翻转：**不是控制符丢失，而是装饰字形随意译被合法替换**。

- 日文 `\x1b#09\x1b#麗`（美术「美」修饰「麗」）→ 中文「漂亮」；`切\x1b#19\x1b#琢磨` → 「競爭心」。两个美术字无中文对应语义，按项目既定译法整体省略（铁证：`tools/apply_manual_translation.py:19` 注释、`docs/ai-translations.md` 全部 260 条底稿均如此）。机械补回会渲染「美漂亮」，属错误。
- 数字分布佐证：原版 10 种 `#NN`，8 种色码（04/05/06/08/0A/0B/0E/17）补丁数量完全一致，仅 `#09`(24)、`#19`(1) 被省略 → 只丢了"有意译的两个美术字"，结构色码零丢失。
- **处置（用户 2026-12-03 定：订正审计误报）**：`evx_control_diff.py` 的 `ctrl_profile()` 将 `#09`/`#19` 装饰对成对剔除后再取签名（白名单 `DECOR_GLYPHS`），其他 `#NN` 色码/菜单/宏/换行仍严格比对；计数合法省略 25 对（分布 23 段）。审计现 exit 0。反向验证：人为删 `#0B` 色码仍 exit 1（门禁未放松）。
- **译文零改动、实机零风险**；原「A 补回方案」作废（会引入错误字形），原「B 留待」无需。
- 若未来要恢复 `#09`/`#19` 的显示（如改译回「美麗」），属新的译文风格决策，另起任务。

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
