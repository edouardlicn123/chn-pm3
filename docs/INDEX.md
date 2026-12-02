# 技术文档索引（docs/）

本目录收录**长期有效**的技术文档：格式破解、数据事实、机制分析与工程说明。文档内容随实证更新，但不记录阶段性决策过程。

阶段性开发文档（计划、排查、进度）见 [../devdocs/INDEX.md](../devdocs/INDEX.md)；
全项目经验与方法论沉淀见 [experience-and-methodology.md](experience-and-methodology.md)。

## 1. 镜像与格式

| 文档 | 内容 |
|---|---|
| [disc-layout.md](disc-layout.md) | DC 镜像勘查：验盘、解包、文件清单、ABP 私有压缩格式破解始末 |
| [write-back.md](write-back.md) | 回写工具与镜像大小约束：同尺寸 CUE/BIN 扇区写回、EVX/ABP 重压缩、Track LBA 基准 |
| [udp-size-investigation.md](udp-size-investigation.md) | UDP 工具链实测：GDI 生成、镜像大小恒定结论、容量上限口径 |

## 2. 字库

| 文档 | 内容 |
|---|---|
| [font-coverage.md](font-coverage.md) | GFT 格式破解；DC 原版纯日文 JIS 字形集的繁/简覆盖能力量化 |
| [font-solutions.md](font-solutions.md) | 简繁汉字显示方案调研（Rent-A-Hero / prism_dc_cn / deSPIRIA）与五条迁移路径 |
| [slot-allocation.md](slot-allocation.md) | GFT 槽位分配算法、借字码位映射与冲突校验（1,966 字零冲突） |

## 3. 文本与翻译

| 文档 | 内容 |
|---|---|
| [translation-matching.md](translation-matching.md) | DC 日文 → XP 繁中逐条对齐回填（4,924 条，占 90.28%） |
| [text-backfill.md](text-backfill.md) | EVX 文本回填：变长替换 + 重压缩（注意：隐藏区 NAMEIN 后改等长回填，见 devdoc） |
| [ai-translations.md](ai-translations.md) | AI 补译清单（manual_ai），供人工审校 |

## 4. 经验与方法论

| 文档 | 内容 |
|---|---|
| [experience-and-methodology.md](experience-and-methodology.md) | 全项目方法论铁律与关键技术教训（扇区/等长/幻影折行/借字/溯源） |

## 相关索引

- 工具清单：[../tools/README.md](../tools/README.md)
- 文本数据库说明：[../data/text/README.md](../data/text/README.md)
- 文本底本（日文/繁中原文）：项目根 [../README.md](../README.md)「文本底本」节
