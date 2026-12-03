# 阶段性开发文档索引（devdocs/）

本目录收录**阶段性开发文档**（devdoc）：各阶段的计划、根因排查、决策记录与进度快照。文档带日期与状态，结论可能被后续阶段修正——引用前先看「被修正记录」。
长期有效的技术事实见 [../docs/INDEX.md](../docs/INDEX.md)。

## 文档时间线

| # | 日期 | 文档 | 状态 | 一句话产出 |
|---|---|---|---|---|
| 1 | 2026-11-30 | [001-PLAN.md](001-PLAN.md) | 持续演进 | 总方案草案：版本信息、技术路线、风险与分阶段任务；翻译路线已定（直译 DC 日文，XP 繁中对齐参照） |
| 2 | 2026-12-01 | [002-patch-data-root-cause.md](002-patch-data-root-cause.md) | 阶段收口 | 从模拟器层回退到补丁数据层的根因定位：NAMEIN seg24/25 XP 译文译反 + 变长替换前移 627B，确立等长回填路线 |
| 3 | 2026-12-02 | [003-ui-localization-and-menu-offset.md](003-ui-localization-and-menu-offset.md) | 部分被修正 | UI 中文化决策、A/B/C/D 盘体系、v1 固化、隐藏容器 100 个盘点 |
| 4 | 2026-12-02 | [004-exe-embedded-text-plan.md](004-exe-embedded-text-plan.md) | 执行中 | EXE 内嵌文本汉化计划：文本真实来源全景（PRIMA2.EXE/PM3.EXE/0xa6000）、四阶段路线、编码器借字回退改造 |
| 5 | 2026-12-02 | [005-PM2翻译计划.md](005-PM2翻译计划.md) | Phase 0/1 推进中 | PM2 独立翻译管道：PRIMA2.EXE 明文 SJIS、两张 BMP 字模集、8,682 条字符串提取、容量门禁 |
| 6 | 2026-12-02 | [006-untranslated-ui-text-locations.md](006-untranslated-ui-text-locations.md) | §5 已入库 | 用户 7 张截图未翻译 UI 的位置清单：全部在隐藏区未翻译容器（074 状态面板/075 商店/090 配置）+ PM3.EXE 描述表 |
| 7 | 2026-12-02 | [007-PLAN-pipeline-split.md](007-PLAN-pipeline-split.md) | 已批准待开工 | 分盘管线 + 标准制字符集冻结：繁盘=日语残留∪教育部常用4808∪呐欸諳，简盘延后；config(pm3.toml)→繁体整理→冻结→预分配→字库重制→门禁 |
| 8 | 2026-12-03 | [008-audit-false-pass-fix-plan.md](008-audit-false-pass-fix-plan.md) | 收尾中 | 审计假通过根因修复：4 个审计脚本改非零退出+计数；订正 3 处真实行宽溢出；26→23 控制符差异实测；硬编码路径/文档漂移清理 |
| 9 | 2026-12-03 | [009-IMPL-zht-pipeline.md](009-IMPL-zht-pipeline.md) | 待实机验收 | 007 全链路落地：繁盘冻结集 5,599、分配 5,599、10 册字体重制、镜像 out/pm3-zht 数据层校验全 PASS；门禁 gate_charset 固化 |
| 10 | 2026-12-03 | [010-PLAN-shop-merchant-menu.md](010-PLAN-shop-merchant-menu.md) | 已执行（审计通过，待实机验收） | 商店/招呼菜单/行商人/生日礼物 + PM3.EXE 24 条商品描述回填：148 段、8/8 容器 PASS、FAIL 0 |
| 11 | 2026-12-03 | [011-STATUS-missing-translations.md](011-STATUS-missing-translations.md) | v4 已写盘 322 段（累计 applied 1,253，待实机验收）；§12 XP 复定位 4,449/5,297（84.0%）；§13 六门禁全 PASS（FAIL 0）；§14 P0 复核 81/81 + 字节级 PASS | 缺口盘点 + P0（PM3.EXE 80 条 + 商品 25 槽，70 条/1,435B）+ P1 试点（4 句）+ 首批批量（65 段，审计 FAIL 0）；§10 实证剩余对白在 XP 基本都有源，纠正 8 个容器错位（#73→SAKABA 等）与 dc-only 假阴性原因 |

## 被修正记录（防引用过期结论）

| 旧结论 | 修正后 | 依据 |
|---|---|---|
| 「NAMEIN 补丁是花字元凶」 | 花字真根因=重建镜像摧毁 1183 个扇区头（mode 字节错），恢复头部后花字消失 | `ui-localization` 阶段 expE~expK 实验 |
| 「96 个隐藏容器全是死数据」 | 表述过宽：状态标签来自 EXE，但 `0xa6000` 是 PM3 主菜单**活容器** | `exe-embedded-text-plan` 全盘溯源 |
| 「NAMEIN 等长回填可解决显示串位」（待办#1 假设） | 字节 1:1 后症状仍在→真因=**幻影折行**（段尾补格溢出菜单窗口宽，菜单底部锚定整体上移）；数据侧宽度维度此前未审计 | 2026-12-02 菜单偏移收口（exe-embedded-text-plan §5） |
| 「确认按钮显示借字乱形 相微改一ト」 | 实为译文「稍微改一下」，是菜单偏移的表现；用户输入的日文名「CCCCCC」不是乱码 | 用户澄清（2026-12-02） |
| 「繁盘 5,123 字 / 可捐 953 / 冲突 143 / 23 个简体 exe 标签」 | 实测 5,599 字 / 可捐 1,803（空白 320）/ 冲突 348 / exe 简体 0（仅 2 条繁体化改动） | 007 ERRATA + 009 §3 |
| 「disc_sector_diff --extra … unexpected 0」可直接作为 zht 盘证据 | 脚本默认 `--patched out/pm3-hant`（旧盘），须显式 `--patched out/pm3-zht`；订正后 zht 盘 2,097 扇区、unexpected 0 | 011 §14.2 |

## 当前遗留（截至 2026-12-03）

1. 繁盘 `out/pm3-zht/` 待用户实机验收（结构清单见 009 §6，隐藏区新增段验收点见 011 §11.7/§13.5，累计 applied 1,253）；简盘（zhs）延后；
2. `#99.75` fuzzy 配对（ctrl/digit 双不符）与 hidden_fill 172 段超长 → 下一轮 DB 修稿；
3. t2z 异体建议 19 类（了/瞭、只/隻、污/汙…）待译法决策（`work/t2z-report-2026-12-03/`）；
4. 23 处 `\x1b#NN\x1b#` 装饰字形丢失（原记 26，经订正审计实测）+ 译文错字（纊纊→爸爸等）→ 下一轮 DB 修稿；
5. PM3 主菜单 0xa6000 容器翻译（EXE 计划第二阶段）；
6. PM2：P0-9 控制码清单、P0-10 容量门禁终判、译文回填未开始（PM2 由另一 AI 分线推进）；
7. G32ZN2 分册映射目视验证 → 借字重排（备选，繁盘已重制 G32，可视验收结果关闭）；
8. 稳定后：隐藏区 96 容器结构匹配翻译。

方法论铁律与全项目教训沉淀：[../docs/experience-and-methodology.md](../docs/experience-and-methodology.md)。
