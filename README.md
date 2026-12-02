# chn-pm3
dreamcast美少女梦工场2+3合集汉化。

## 文档体系

文档分两类，各有索引：

- **技术文档 `docs/`**（长期有效）：格式破解、数据事实、机制分析与工程说明 → [docs/INDEX.md](docs/INDEX.md)，其中[经验与方法论](docs/experience-and-methodology.md)沉淀全项目铁律与教训。
- **阶段性开发文档 `devdocs/`**（带日期/状态，结论可能被后续修正）：各阶段计划、根因排查与决策记录 → [devdocs/INDEX.md](devdocs/INDEX.md)，含「被修正记录」表防引用过期结论。

## 方案与勘查

- [汉化方案（草案）](devdocs/001-PLAN.md)：版本信息、技术路线、风险与分阶段任务。
- [DC 镜像勘查报告](docs/disc-layout.md)：验盘、解包、文件清单、ABP 压缩格式破解始末。
- [DC 字库汉字覆盖分析](docs/font-coverage.md)：GFT 格式破解；DC 只有日文 JIS 字形，繁中缺 160 高频字、简体覆盖率 64%。
- [简繁汉字显示方案调研](docs/font-solutions.md)：Rent-A-Hero / prism_dc_cn / deSPIRIA 的字库做法，以及迁移到本作 GFT 的五条路径与推荐顺序。
- [槽位分配表工程说明](docs/slot-allocation.md)：GFT 码位映射、分配算法与 7 类冲突校验；实测 1,966 字零冲突。
- [回写工具与镜像大小约束](docs/write-back.md)：同尺寸 CUE/BIN 扇区写回、EVX/ABP 重压缩、GDIbuilder/UDP 重建路线，以及镜像能否变大的结论。
- [UDP 工具链实测报告](docs/udp-size-investigation.md)：实跑 UDP 2.1.9 生成 GDI，验证输出大小恒定、CUE/BIN 输出与原盘差 0 字节、替换已有文件实测生效、超容量被拒绝，以及「改文件」的容量口径与边界条件。
- [DC 日文 → 繁中译文匹配报告](docs/translation-matching.md)：从 XP 繁中 PM3 序列对齐回填 4,924 条繁体译文（占含 CJK 单元 90.28%），DOS PM2 严格检索 0 命中；乱码与无对应文档搁置，简体字段已建待填。

## 文本底本

- **DC 日文原文**：44 个 EVX 已全部解压，5703 行 / 约 7.5 万日文字，见 `reference/dc-text/INDEX.md`；提取工具 `tools/extract_dc_evx.py`（逆向自 SH-4 解压例程）。
- **精讯 DOS 繁体中文**：PM2 的 264 个脚本（约 10.9 万汉字），见 `reference/dos-cn/INDEX.md`；提取工具 `tools/extract_pm2_dos.py`。
- **XP 繁体中文 PM3**：`PM3XP_V_25.img` 内 143 个 EVX（16,199 条含汉字），与 DC 的 PM3 剧情逐条对齐；提取工具 `tools/extract_pm3xp_disc.py`（ISO9660）→ `tools/extract_pm3xp_fpa.py`（FPA/ABP_）→ `tools/export_pm3xp_text.py`。
- 注意：完整游戏文本仅作本地参考，已加入 `.gitignore`，不要提交。

## 统一文本数据库

- [数据库说明](data/text/README.md)：`data/text/pm_text.sqlite3` 收录 DC 日文（54 文件 / 7,777 单元）、DOS 繁中（264 文件 / 66,268 行）、XP 繁中 PM3（143 文件 / 19,263 单元）三源全部文本，含 JSONL 中间产物、FTS5 全文索引与查询工具。
- 生成：`python3 tools/export_all_text.py /home/edo/chn-pm3 data/text`
- 查询：`python3 tools/query_text.py stats|search|file|dump`（详见数据库说明）。

**翻译路线（已定）**：直接翻译 DC 日文版，不整段套用 DOS 中文；名词术语从 DOS 版提取。XP 繁中 PM3 作为对齐参照。

## 参考项目与工具

### 已下载到 `tools/upstream/`

| 项目 | 来源 | 本项目用途 | 授权/备注 |
|---|---|---|---|
| `prism_dc_cn` | [BSoD123456/prism_dc_cn](https://github.com/BSoD123456/prism_dc_cn) | 13-bit 字库槽位码表、TTF→24×24 位图渲染、同形沿用+空槽分配、GDI 重打包流程；本项目槽位算法与 `buildgdi.exe` 来源 | MIT，附 OFL 字体；详情见 [tools/upstream/README.md](tools/upstream/README.md) |
| `RentAHeroNo1-ChinesePatch-Dreamcast` | [FibrizoReturns/RentAHeroNo1-ChinesePatch-Dreamcast](https://github.com/FibrizoReturns/RentAHeroNo1-ChinesePatch-Dreamcast) | `docs/技术说明.md` 提供 3,292 字简中字库重建工艺（48px 渲染→墨迹包围盒→24×24 居中→墨量一致） | 授权见仓库 README |
| `deSPIRIA-ReWrite-CN` | [zhaohuahua7-web/deSPIRIA-ReWrite-CN](https://github.com/zhaohuahua7-web/deSPIRIA-ReWrite-CN) | DC 中文补丁发布/应用脚本范例，佐证动态文本与中文字体适配可行性 | 授权见仓库 LICENSE |

完整文件清单、来源与授权说明见 [tools/upstream/README.md](tools/upstream/README.md)，可用 `bash tools/upstream/download.sh` 重新下载。各项目实际采用的写盘/补丁方式对比见 [write-back.md 第 8 节](docs/write-back.md)。

### 其他调研过的项目（未落地到仓库）

| 项目 | 来源 | 结论/用途 |
|---|---|---|
| GDIbuilder | [Sappharad/GDIbuilder](https://github.com/Sappharad/GDIbuilder) | `buildgdi.exe` 上游；`-rebuild` 支持文件级替换/新增并重建数据轨，大小可变。见 [write-back.md](docs/write-back.md) |
| Universal Dreamcast Patcher | [DerekPascarella/UniversalDreamcastPatcher](https://github.com/DerekPascarella/UniversalDreamcastPatcher) | `.dcp` 文件级补丁格式，支持 GDI/CUE-BIN/CHD 源镜像；发布补丁用。**源码与 Linux 发布包已克隆到 `tools/upstream/`，并实跑验证**，见 [实测报告](docs/udp-size-investigation.md) |
| dreamcast-translation-kit | [closedsockets/dreamcast-translation-kit](https://github.com/closedsockets/dreamcast-translation-kit) | GDI 提取/翻译辅助；README 明确不支持压缩文本，不适用本作 ABP 格式 |
| pm2txt | [gitendo/pm2txt](https://github.com/gitendo/pm2txt) | DOS PM2 LBX/TXT 提取器参考，已用于中文底本提取 |
| ExtractorsDecoders | [ValleyBell/ExtractorsDecoders](https://github.com/ValleyBell/ExtractorsDecoders) | DOS LBX 提取/解码参考 |

验盘依据（Dumpcast 校验记录、Sega Retro 产品资料）不是代码项目，详见 [disc-layout.md](docs/disc-layout.md)。

### 本项目自研工具

- `tools/extract_dc_disc.py`：CUE/BIN 解包；`tools/extract_dc_evx.py`：ABP/EVX 解压；`tools/pack_dc_evx.py`：ABP/EVX 重压缩。
- `tools/extract_pm2_dos.py`：DOS 繁中 PM2 提取；`tools/extract_pm3xp_disc.py` + `tools/extract_pm3xp_fpa.py` + `tools/export_pm3xp_text.py`：XP 繁中 PM3 提取。
- `tools/gft_slots.py` + `tools/alloc_gft_slots.py`：GFT 码位映射、分配表生成与 7 类冲突校验。
- `tools/write_dc_disc.py`：同尺寸 CUE/BIN 写回（详见 [write-back.md](docs/write-back.md)）。
- `tools/udp-size-test/`：UDP 无头 CLI harness + 测试补丁生成 + GDI 尺寸对比 + ISO9660 内容读回验证，可一键复现五个重建实验（见 [实测报告](docs/udp-size-investigation.md)）。
- `tools/match_translations.py`：DC 日文→繁中序列对齐匹配、新建 `zh_hant`/`zh_hans` 字段并回填繁体译文，产出 `dc_translation` 状态表与 `data/text/translation_matches.csv`（见 [匹配报告](docs/translation-matching.md)）。
- 槽位分配命令：`python3 tools/gft_slots.py`；`python3 tools/alloc_gft_slots.py --jsonl data/text/pm3xp_text.jsonl`，产物 `data/text/slot_allocation.{json,csv}`。

当前状态：镜像验盘通过，确认 PM2+PM3 合集；ABP 私有压缩已破解；DC/DOS/XP 三源文本全部导入 SQLite；GFT 字库映射破解、槽位分配表自动生成与 7 类冲突校验均已实现（XP 繁中 1,966 字零冲突）；同尺寸镜像写回工具 `tools/write_dc_disc.py` 与 ABP 重打包工具 `tools/pack_dc_evx.py` 已实现并通过自测（44/44 EVX 往返一致）；UDP 2.1.9 工具链已拉取并实跑五次重建，确认输出大小恒定为标准满容量、CUE/BIN 输出与原盘差 0 字节、替换已有文件（288 B → 8 MiB）覆盖生效且总大小不变、超标准容量会被工具直接拒绝；重建后紧凑布局可用余量约 775 MiB。DC 日文文本已完成繁中译文回填：4,924 条写入 `units.zh_hant`（90.28%），简体字段 `zh_hans` 已建立待填；乱码 57 条、无对应文档 44 条、序列对齐未配对 429 条按用户要求搁置。下一阶段：人工复核 `review=Y` 队列、简体转换与校订、名词术语表统一、字形补绘与回填。
