# Devdoc：从模拟器层回退到补丁数据层的根因定位

日期：2026-12-01  
范围：`/home/edo/chn-pm3`  
状态：执行中

## 0. 背景与决策

此前围绕 flycast 的 MMU/TLB、KData 跳板、GD-ROM HLE、GWES/WMGR 做了多轮取证和修复，但汉化盘仍在相同流程卡死；用户提供的原版/汉化版截图对照显示：

- 原版不卡；
- 汉化版出现生日文本串到名称输入、左下乱码/空框；
- 这些现象优先指向**补丁数据内容/槽位错位**，而不是模拟器异常。

因此本轮执行**只动数据层与工具链**，不再修改 flycast。只有数据层被证明完全干净后，才允许重新考虑模拟器层。

> 方法论铁律：先排除数据层，再怀疑映射层，最后才怀疑引擎。

## 1. 已确认证据

| 事项 | 结论 | 来源 |
|---|---|---|
| 原版是否卡死 | 不卡 | 用户实测 |
| Track4 音轨间隙 | 792 扇区 | `docs/write-back.md` |
| Track5 绝对 LBA 基址 | `402556` | `docs/write-back.md`、`tools/write_dc_disc.py:40` |
| 汉化盘改动范围 | 44 个 EVX + 10 个 FONT/GFT | 逐扇区对账（按正确基址重做） |
| 旧解压器语义 | 错误 | `tools/extract_dc_evx.py` |
| ABP 解压语义 | 旧实现 `src=off, ridx=1, off=0 terminator` 正确；`src=off-1, ridx=0` 为等价重参数化 | 44/44 原版 + 44/44 补丁字节精确匹配 |

注意：`tools/write_dc_disc.py` 当前源码已使用 `LBA_T5 = 402556`；此前“漏算 792 扇区”的错误发生在人工/外部对账计算中，不代表写回工具本身一定错。仍需独立 diff 确认。

## 2. 目标

1. 修对 ABP/EVX 解压器，使 44 个原版 EVX 全部按头部声明长度完整解出。
2. 生成原版 vs 汉化版的扇区/文件级改动清单。
3. 解码改动 EVX，找到第一个文本错位或越界 seq。
4. 判断根因属于以下哪一类：
   - A：补丁脚本写错目标文件（多 Track/绝对 LBA 计算错）；
   - B：补丁脚本写错文件内偏移（段表/锚点/字节序错位）；
   - C：字库分册/码位映射错位；
   - D：数据层正确，问题仍在引擎/模拟器层。
5. 若根因在 A/B/C，修正并重建镜像，再启动验证。
6. 更新 issue/doc，纠正过时叙述。

## 3. 执行步骤与判据

### 步骤 1：ABP 解压语义实验（已完成）

批量尝试 `src=off / off-1 / off+1`、`off=0` 终止/合法、`ridx=1/0` 的组合，并与 `reference/dc-text/*.EVX.bin` 做**字节精确比较**。

结论：

- 旧实现 `src=off, ridx=1, off=0 terminator`：**44/44 字节精确匹配**。
- `src=(off-1)&0xFFF, ridx=0`：**44/44 字节精确匹配**，只是环形索引整体平移 1 的等价写法。
- `src=off-1` 配 `ridx=1`：0/44，这正是此前误以为“旧解压器错”的来源。
- 原版、当前 `patches/EVX`、`patches/EVX-hant`、`patches/EVX-hans` 四组共 176 个 EVX 全部通过 `EVX0` 结构校验。

因此 **ABP 容器层不是根因，不修改解压器/压缩器**。此前“off=0 必须合法、src 必须 off-1”的判断被证伪：它不是唯一解，只是等价重参数化。

探针：`work/dbg/abp_semantics_probe.py`  
审计器：`work/dbg/evx_decode_audit.py`

### 步骤 2：原版 vs 汉化版逐扇区对账

使用独立脚本（不复用写回工具的映射逻辑）比较：

```text
reference/dc-game
out/pm3-hant
```

输出：

- 差异扇区列表；
- 绝对 LBA；
- 所属 track 与 track 内扇区号；
- 映射到 manifest 的文件名；
- 是否在预期补丁文件集合内。

判据：差异必须全部落在 44 EVX + 10 GFT 的 extent 内；若出现集合外差异，先停下分析。

### 步骤 3：解码 EVX 并找第一个错位点

对原版和汉化版的每个改动 EVX：

1. 解 ABP 得 `EVX0` payload；
2. 按 `\x00` 分段；
3. 与原版同 seq 对齐；
4. 标记变化段；
5. 输出第一个变化 seq 的文件名、段号、旧字节、新字节。

若中文译文段出现在错误 seq，或段数/锚点异常，即为直接证据。

### 步骤 4：定位补丁生成侧错误

重点检查：

- `tools/patch_evx_text.py` 的段表与 `f8` 锚点处理；
- `tools/pack_dc_evx.py` 的 LZSS 编码是否与解码器严格互逆；
- `tools/write_dc_disc.py` 的 `locate()` 与 manifest LBA；
- `patches/` 与 `out/pm3-hant/` 中文件是否一一对应。

判据：能够用一条明确的公式或索引错误解释步骤 3 的第一个错位点。

### 步骤 5：修复与重建

修复后重新生成：

```text
patches/EVX/*.EVX
patches/FONT/*.GFT
out/pm3-hant/
```

验收：

- 解压后段数与预期一致；
- 改动段只出现在 DB 中标记为已翻译的 seq；
- 逐扇区 diff 只落在预期 extent；
- 用未改动的 flycast 启动，截图流程与原版一致，不再卡死。

### 步骤 6：文档收口

更新：

- `devdocs/PLAN.md`（若涉及路线调整）
- `docs/write-back.md`（若发现工具假设错误）
- `work/dbg/fixA/github-issue.md`（删除过时死因叙述）
- 新建 `work/dbg/patch-data-root-cause.md` 总结报告

## 4. 回滚与隔离

- 修改任何工具前先备份为 `.bak-20261201`。
- 不动 `reference/dc-game/` 原始镜像。
- 不动 `/media/edo/data/git/flycast`。
- 不启动 flycast 截图，除非步骤 5 已完成且用户明确要求验证。

## 5. 根因结论（已实证）

**不是多 Track 偏移计算错误，也不是 ABP 解压错误。**

根因是隐藏区 `HIDDEN/NAMEIN` 的官方 XP 繁中译文自身把两行译反，而 `tools/patch_hidden_talk.py` 的 `INDEX_MODE` 按 seq 1:1 照搬：

| seg | DC 日文原文 | XP 译文（错误） | 修正后 |
|---|---|---|---|
| 24 | `\x1b[01...娘の名前...%frstname2...` | `小女孩的姓氏` + `%frstname2` | `小女孩的名字` + `%frstname2` |
| 25 | `\x1b[02...娘の名字...%fmlyname2...` | `小女孩的名字` + `%fmlyname2` | `小女孩的姓氏` + `%fmlyname2` |

这正是“改名字/改姓氏”界面标签对调的直接证据。其它 44 个 EVX 的字节码尾部（f8 锚点之后）全部与原文逐字节一致，说明变长替换与锚点平移是正确的；扇区对账也显示 804 个差异扇区全部落在 54 个预期文件 + 4 个隐藏区槽位内，无越界写入。

`tools/patch_hidden_talk.py` 已加 `NAMEIN_OVERRIDES`，重新生成并写回 `out/pm3-hant` 的 Track 5，隐藏区校验 PASS。

## 5b. 补充根因：变长替换导致 NAMEIN 文本区整体前移 627 字节（已修）

用户实机复核发现 seg24/25 修正后流程仍错乱。量化对比确认：

- NAMEIN 解压后原版 11120 字节，变长补丁后 10493 字节，**文本区整体前移 627 字节**；
- f8 锚点同步前移（0x100d32 → 0x100abf），f8 之后的字节码逐字节一致——即字节码未改，但引用的段绝对位置全部搬家；
- 这解释了"文本 1:1 对、字库对，但显示仍串位"的现象。

修复策略：**等长回填**（借鉴用户 PC98 项目 loveEscalatorTL 的组内等长方法论）：

- `tools/patch_hidden_talk.py` 新增 `--equal-length [NAME...]`（默认 NAMEIN）：
  - 译文编码后不足原段长度 → 尾部补 `0x20`（原版文本含 0x20，可渲染；**禁止 0x00**，EVX 段以 0x00 终止）；
  - 超长 → 报错列出需精简的段，绝不静默移位；
  - 7 个超长段由 `EQ_OVERRIDES` 精简版译文解决（seg33/37/46/61/68/75/76）。
- 实测：11120→11120（+0），f8 保持 0x100d32，字节码区与原版逐字节一致，53 段补格，verify PASS，全盘 sector diff unexpected=0。

待实机验证：若症状消失 → 移位根因收口；若仍在 → 转查字库槽位/code→glyph 映射层。

## 6. 执行记录

| 步骤 | 状态 | 结果摘要 |
|---|---|---|
| 1 解压语义 | 完成 | 旧语义正确；176 个 EVX 全部结构校验通过，ABP 层干净 |
| 2 扇区对账 | 完成 | 804 差异扇区，全部落在预期 54 文件 + 4 隐藏槽位，unexpected=0 |
| 3 EVX 错位定位 | 完成 | 44 个 EVX 字节码尾部逐字节一致；首个内容错位在 HIDDEN/NAMEIN seg24/25 |
| 4 生成侧根因 | 完成 | XP 官方 `_NAMEIN.EVX` seg24/25 译反，被 INDEX_MODE 照搬 |
| 5 修复重建 | 完成（数据层） | 已加覆盖表、重生成 NAMEIN.ABP、写回镜像、verify PASS；实机截图待用户确认 |
| 6 文档收口 | 完成 | 已写 `work/dbg/patch-data-root-cause.md`，并改写 `work/dbg/fixA/github-issue.md` |
