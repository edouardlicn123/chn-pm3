# chn-pm3 汉化方案（草案）

> 目标：为 Dreamcast《プリンセスメーカーコレクション / Princess Maker Collection》（产品号 **T-44801M**）制作可复现、可增量维护的中文补丁。
>
> 状态：实证阶段，技术阻塞已突破。镜像验盘、解包、文件清单、**ABP 私有压缩破解**、44 个 EVX 全量解压与日文文本提取均已完成，详见 [disc-layout.md](disc-layout.md)。DOS 中文底本、DC 日文原文、XP 繁中 PM3 三源文本均就位并全量导入统一 SQLite 数据库（`data/text/pm_text.sqlite3`，DC 54 文件 / 7,777 单元、DOS 264 文件 / 66,268 行、XP 143 文件 / 19,263 单元）。**翻译路线已定：直接翻译 DC 日文版，不整段套用 DOS 中文；名词术语从 DOS 版提取，XP 繁中 PM3 作为对齐参照。** XP 与 DC 的 44 个同名 EVX 已验证逐条对齐（17/44 段数完全一致，其余少量增删）。

---

## 0. 结论先行

1. **目标盘是 WinCE 游戏，不是常见的 Katana 原生 DC 游戏。** 盘内有 `0WINCEOS.BIN`，Sega Retro 也把本作列入 Dreamcast Windows CE 游戏分类。这意味着它可能更接近 Windows 版移植，文本与资源格式有机会直接沿用 PC 版。
2. **首选翻译路线：移植官方中文 PC 版文本——底本已就位。** 已从精讯中文化 DOS 版《美少女梦工场 2》提取出 264 个脚本、约 10.9 万汉字（见 `reference/dos-cn/`）。文本质量与术语一致性远好于从零翻译。下一关键问题是确认 DC 版文本与 DOS 版能否对齐。
3. **备选路线：日文文本 → AI 翻译 → 人工校对。** 参考 `prism_dc_cn`、`deSPIRIA-ReWrite-CN` 等项目的工作流。
4. **字体策略建议“繁体优先、简体其次”。** DC 日文 Shift-JIS 字库覆盖大量繁体汉字；简体专有用字（梦、战、国、门等）通常缺失，需要重建字库或补字，风险显著更高。
5. **DC 版文本已可完整提取并入库。** 逆向 `MENU.EXE` 的 SH-4 解压例程（VA 0x13260）破解了 ABP 位流 LZSS；`tools/extract_dc_evx.py` 将 44 个 EVX 全部解压（0 失败）。`EVX0` 是空字符分隔字符串表；`tools/export_all_text.py` 按此结构导出全部文本单元并连同 DOS 脚本导入 SQLite（`data/text/`，详见该目录 README）。当前工作重心是双语对齐、字库覆盖分析与回填工具。

---

## 1. 已确认事实与来源

| 项目 | 结论 | 来源 |
|---|---|---|
| 游戏 | Princess Maker Collection / プリンセスメーカーコレクション，Dreamcast | Sega Retro |
| 发行 | GeneX 发行，Ninelives 开发，2001-07-19，¥5,800 | [Sega Retro 旧版本页](https://segaretro.org/index.php?oldid=539486&title=Princess_Maker_Collection) |
| 产品号 | 初版 `T-44801M`；Dorikore 廉价版 2003-03-06，`T-44801M-1`，¥2,800 | 同上；[GameFAQs Release Data](https://gamefaqs.gamespot.com/dreamcast/580063-princess-maker-collection/data) |
| 包含作品 | **已定论：PM2 + PM3（ゆめみる妖精 / Yumemiru Yousei）**。盘内 `PRIMA2.EXE` 自证 PM2、INSTALL 信息自证 `Princess Maker3JP`、脚本 `2*`/`3*` 分层、无 PM1 痕迹；Dumpcast 帖的"PM1+PM2"不成立 | Sega Retro；盘内 `PRIMA2.EXE`、`INST/INST.ABP`、`MIDI/PM3MIDI.TXT`；[disc-layout.md 版本确证](disc-layout.md) |
| 系统 | Windows CE for Dreamcast；盘内 `0WINCEOS.BIN`；WinCE 游戏约 50 款 | [DCEmulation: Windows CE](https://dcemulation.org/index.php?title=Windows_CE)；[Sega Retro 分类](https://segaretro.org/Category:Dreamcast_Windows_CE_games) |
| 镜像版本 | `V1.004`，构建日期 `20010616`，5 轨 GDI | Dumpcast |
| 轨道结构 | Track03：839 MB 数据轨；Track04：音频；Track05：344 MB 数据轨 | Dumpcast |
| 中文 PC 版 | 精讯资讯发行过繁体《2 精致版》《梦幻妖精》，以及 1·2·3 黄金合集；大陆有简体黄金版/绚丽版 | 叔音OKATU；[Wikiwand 美少女夢工場](https://www.wikiwand.com/zh-hk/美少女夢工場) |

**Dumpcast 给出的校验值（用于验盘，不要拿未校验的镜像开工）：**

```text
disc.gdi     MD5 89bc7dc40c4b9125885122084f168211
track03.bin  MD5 6dc8425f6684819105a29c1ff4235651
             SHA1 f2ec271f2d8bc8b1b807b35bb9fbf8353bf163a4
track05.bin  MD5 123ee994a113ce5a31434dd825a159d3
             SHA1 fbb0d3000f3b9e44ae6541a9fa2f0ea8670e87a7
```

> 复核结论：Dumpcast 的"PM1+PM2"与盘内证据矛盾，已排除；确认为 PM2 + PM3。详见 [disc-layout.md 版本确证](disc-layout.md)。

---

## 2. 前置材料与合规边界

### 必须准备

- [ ] 合法持有的日版 DC 镜像：`T-44801M V1.004`，优先 TOSEC 风格 GDI。
- [x] 中文文本底本：精讯 DOS 繁体版已提取，264 个脚本存于 `reference/dos-cn/`（**仅本地参考，不要提交完整文本**，见下方红线）。
- [ ] 精讯繁体 Windows/合集版或大陆简体黄金版（可选，用于对照 DOS 版与 DC 版差异）。
- [ ] Windows 环境（用于旧版 PC 游戏安装、部分 DC 打包工具）＋ Linux/macOS 均可的脚本环境。
- [ ] 模拟器：Flycast（主力）、Redream（辅助）。注意有资料称 Redream 对 WinCE 游戏支持不佳，因此**不要只靠 Redream 验收**。

### 仓库红线

本仓库**只提交**：

- 脚本、配置、文档；
- 翻译文本表（日文原文可保留少量用于定位，但不应提交完整受版权保护的游戏脚本）；
- 补丁差分（`.dcp` / xdelta）与校验值；
- 截图用于 bug 反馈时的最小必要片段。

**不提交**：游戏镜像、原版/成品 GDI、中文 PC 游戏本体、完整提取脚本资源、原声音乐。

---

## 3. 技术路线

### 3.1 阶段 A：镜像勘查（Discovery）

目标：把“WinCE 游戏”这个模糊判断变成具体文件清单。

1. 校验镜像 MD5/SHA1，确认与 Dumpcast 记录一致。
2. 提取 Track03、Track05 的文件系统：
   - 用 `gditools` / `Universal Dreamcast Patcher` 提取；
   - 或直接用 `7-Zip` / `isoinfo` 读取 ISO9660 层（若格式标准）。
3. 建立基线清单：`路径 / 大小 / 时间戳 / SHA256 / 文件类型`。
4. 识别关键文件：
   - `0WINCEOS.BIN`：WinCE 运行环境；
   - `GAME.EXE` 或类似可执行文件：SH-4 Windows CE 程序；
   - `*.TNF` / 字体目录：位图字体；
   - 数据归档：脚本、图像、音频；
   - 标题/菜单图像：PVR/TGA/BMP 等。
5. 判断 Track03 与 Track05 分别是 PM2 还是 PM3。

**产出**：`docs/disc-layout.md`、`data/file_manifest.csv`。

---

### 3.2 阶段 B：文本与字库分析

目标：确认文本藏在哪里、什么编码、能否安全回写。

1. 对 EXE 和数据文件做字符串扫描：
   - 优先尝试 Shift-JIS / CP932；
   - 同时尝试 UTF-16LE（WinCE API 常见）；
   - 用已知标题字符串（如「プリンセスメーカー」）做锚点定位。
2. 区分三类文本：
   - **脚本文本**：对白、事件、结局；
   - **系统文本**：菜单、状态栏、帮助、VMU 存档名；
   - **图像内文字**：标题、结局插画、按钮贴图。
3. 提取字体文件，建立字符覆盖表：
   - 收集日文原文全部字符；
   - 收集目标中文文本全部字符；
   - 输出“缺字表”。
4. 判断文本容器：
   - 固定长度槽位：中文必须等长或更短；
   - 指针表 + 连续文本：可移到空闲区/新增文件后改指针；
   - 压缩归档：需要写解包/封包器。

参考：OpenReliant 的 [StarLancer DC 格式文档](https://github.com/OpenReliant/openreliant/blob/HEAD/docs/formats/dreamcast.md) 展示了 WinCE 游戏常见结构：PC 格式归档 + 自定义文本表 + `.TNF` 字体 + PVR 纹理缓存。本作未必相同，但可以作为排查模板。

**产出**：`docs/text-format.md`、`data/text_index.csv`、`data/glyph_coverage.json`。

---

### 3.3 阶段 C：翻译策略

> **决策（2026-11-30）：采用「直译 DC + 术语借用」混合路线。** 不整段套用 DOS 中文文本——实测表明 DOS 精讯 PM2 与 DC PM2 不对齐（DC `2EVENT` 的学級委員/奨学金剧情在 DOS 底本 0 命中）。具体做法：以 DC 日文为唯一翻译源，逐条翻译；名词术语从 DOS 版提取为术语表；新发现的 XP 繁中 PM3（`reference/pm3winxp`）与 DC PM3 逐条对齐，作为 PM3 部分的中文参照。以下路线 A/B 保留为历史分析。

#### 路线 A（历史分析，已不采用）：移植官方中文 PC 版文本

1. 底本已提取到 `reference/dos-cn/`：`TXEV` 事件、`TXEE` 结局、`TXRT` 主循环、`TXJO` 打工、`TXRP` 冒险等；`DIALOGUE.txt` 为含汉字行的摘录。
2. 清洗控制符：`@P/@C/@T` 是显示控制，`TXLC(...)`、`LOAD(...)`、`IF (...)` 等是脚本指令，不是对白。
3. 与 DC 日文文本按顺序/ID 对齐：
   - 完全相同的条目直接映射；
   - PC 版多出的条目记录为 DC 版独有；
   - DC 版多出的条目需要补译。
4. 建立术语表，统一译名：女儿、父亲、打工、课程、武者修行、结局、属性、恶魔、王子等。
5. 若目标是简体，用 OpenCC 做繁转简，再人工校订简繁差异与专有名词。

优点：文风接近当年官方版，术语稳定。
风险：PC 版与 DC 版文本顺序可能不同，需要人工对齐。

#### 路线 B（备选）：AI 翻译 + 人工校对

1. 从 DC 日文文本生成 `id / ja / zh` TSV。
2. 先跑术语表与角色名替换，再交给大模型分段翻译。
3. 人工校对优先顺序：主线事件 → 高频率菜单 → 结局 → 低频率提示。
4. 参考 `prism_dc_cn` 的 CC0 文本发布方式与 `deSPIRIA-ReWrite-CN` 的 build 迭代方式。

优点：不依赖中文 PC 版。
风险：文风不稳定，需要大量校对；成人向/隐喻台词容易误译。

**产出**：`translations/pm2.tsv`、`translations/pm3.tsv`、`docs/glossary.md`。

---

### 3.4 阶段 D：回写、字库与打包

1. 按阶段 B 判定的文本容器写回程序：
   - 固定槽位：压缩表达 + 同义替换，避免溢出；
   - 指针表：把中文文本追加到新文件或空闲区，修改指针；
   - 归档：写解包/封包脚本，保持文件头校验一致。
2. 字体处理（详见 [font-solutions.md](font-solutions.md)）：
   - **结论：不需要改引擎。** 实测 DC 有 4,876 个译文用不到的汉字槽位，只需 160 个（简体粗估约 897 个）即可补齐；走「字形重排 + 槽位重编码」——把缺字字形写进空闲槽位，译文用对应 SJIS 码编码；
   - **繁中字形源**：XP 版 `K0CHIN` 是裸 GFT、24×24 1bit、13,094 字，索引 = Big5 汉字（trail byte 0x40–0xFD）从 `0xA440` 起的密集序号（已渲染验证「一」=0、「夢」=3396、「妳」=828），可直接切片取字形；少数 K0CHIN 未收字（如「哪」）用 OFL TTF 补绘；
   - **槽位分配已实现**：`tools/gft_slots.py` 建立 SJIS 码 ↔ 字形 index ↔ Unicode 的双向映射（ZN1=主区前 2965 码、ZN2=后续 3766 码，共 6731 槽位）；`tools/alloc_gft_slots.py` 从译文用字自动生成分配表并执行 7 类冲突校验（详见 [slot-allocation.md](slot-allocation.md)）。实测 XP 繁中 1,966 字 → 1,806 同形沿用 + 160 借用，零错误；
   - **简体字形源**：复用 `prism_dc_cn` 的 `fonmkr.py`（Pillow + OFL TTF 渲染 24×24 1bit，描边/阴影）；
   - **过渡期**：用 JIS 兼容措辞让翻译先跑；不应借近义字顶替（Rent-A-Hero 后来已全部改回本字）。
3. 图像内文字：
   - 一期建议不做，明确列为已知限制；
   - 二期可用 PVR 编辑工具重绘标题、菜单图。
4. 回写工具已落地：`tools/write_dc_disc.py` 做同尺寸 CUE/BIN 扇区级写回（跳过 2352 扇区头、零填充、回读校验），`tools/pack_dc_evx.py` 做 ABP/EVX 重压缩（44/44 往返一致且通常比原压缩更小）；两者均通过自测。超过原 extent 或需要新增文件时，转 GDI 走 GDIbuilder `-rebuild` / UDP DCP 重建，详见 [write-back.md](write-back.md)。
5. 用 `Universal Dreamcast Patcher` 对比原版与改版 GDI，生成 `.dcp` 补丁。
6. 补丁发布前用脚本从原版 GDI 重新打一次，验证可复现。

**产出**：`tools/pack_patch.py`、`.dcp` 补丁、`docs/build.md`。

---

### 3.5 阶段 E：测试与验收

测试矩阵至少覆盖：

- [ ] 从原版 GDI 打补丁成功，校验值一致；
- [ ] Flycast 能启动，标题画面正常；
- [ ] PM2 / PM3 两个游戏都能进入（若确为合集双游戏）；
- [ ] 新游戏、存档、读档、VMU 存档名；
- [ ] 日程/课程/打工/冒险/结局各抽 2–3 条文本；
- [ ] 日历、属性页、菜单无乱码、无缺字、无溢出；
- [ ] 至少通一条短结局线；
- [ ] Redream 能跑则记录，不能跑则写明“未支持/未测试”；
- [ ] 实机（GDEMU/烧录盘）可选，不作为一期阻塞项。

**验收标准**：补丁可从原盘确定性重建；主菜单与主流程 100% 可读；严重崩溃为 0；缺字/溢出有明确清单。

---

## 4. 分阶段任务表

| 阶段 | 关键任务 | 完成标志 |
|---|---|---|
| A 勘查 | 验盘、解包、文件分类、确认收录作品 | `disc-layout.md` 与文件清单完成 |
| B 文本/字库 | 定位文本、确定编码、生成缺字表 | `text-format.md` 完成，能稳定提取样本文本 |
| C 翻译 | 中文底本对齐或 AI 翻译 + 校对 | 术语表与首批 TSV 完成 |
| D 回写 | 写回脚本、字体方案、生成 `.dcp` | 从原盘重建补丁成功 |
| E 测试 | Flycast 全流程抽测 | 测试报告与已知问题清单完成 |
| F 发布 | README、Releases、校验值、Issue 模板 | 补丁与构建说明公开发布 |

---

## 5. 主要风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 收录作品信息冲突（PM1+PM2 vs PM2+PM3） | 翻译底本选错 | 以盘内标题/脚本为准，不采信单一二手资料 |
| WinCE 格式与常见 Katana 补丁流程不同 | 工具链不适用 | 先做文件勘查；`dc-decomp-kickoff` 主要面向 Katana 游戏，仅作参考 |
| Redream 对 WinCE 支持差 | 测试结果误判 | 以 Flycast 为主，实机可选 |
| 简体字库缺失 | 大量方块字 | 繁体优先；简体路线单独做字库工程 |
| **DC 字库只有 JIS/CP932 字形**：XP 繁中 1,966 字中缺 160 个（含「妳爸說您嗎啊你她」等高频字），简体 GB2312 覆盖率仅 64.1% | 直接灌入繁中/简体译文会大面积缺字 | 详见 [font-coverage.md](font-coverage.md)；正解是扩字库（追加字形到 GFT）或移植 XP 版 `K*CHIN` 繁中 GFT；过渡期用 JIS 兼容措辞 |
| 文本长度变化导致溢出/崩溃 | 游戏不可玩 | 优先用指针表外移文本；固定槽位则压缩表达 |
| 中文 PC 版与 DC 版文本不对齐 | 移植工作量爆炸 | 先做小样本对齐验证，再决定是否继续路线 A |
| 版权 | 法律风险 | 只发布补丁差分/脚本/文档，不发布镜像与完整游戏资源 |

---

## 6. 可用工具与参考项目

### 补丁与镜像

- [Universal Dreamcast Patcher](https://github.com/DerekPascarella/UniversalDreamcastPatcher)：`.dcp` 补丁制作与应用，支持 GDI/CUE/CHD。
- [closedsockets/dreamcast-translation-kit](https://github.com/closedsockets/dreamcast-translation-kit)：GDI 提取与翻译辅助工具链。

### 逆向与排查

- [OpenReliant Dreamcast 格式文档](https://github.com/OpenReliant/openreliant/blob/HEAD/docs/formats/dreamcast.md)：WinCE 游戏文件结构范例。
- [dc-decomp-kickoff 讨论](http://dreamcast-talk.com/forum/viewtopic.php?t=19537)：字符串指针映射、PVR 文本图排查；注意其 Katana 前提。
- [gitendo/pm2txt](https://github.com/gitendo/pm2txt)：PM2 **DOS 版**脚本文本展开器；其格式（`0x0401` 头 + 6 字节循环密钥 + 自定义 LZSS）已在本项目 `tools/extract_pm2_dos.py` 中复现并验证。此格式**不适用于 DC 版**，仅作为中文底本来源。
- [Vacirr/PrincessMaker2RefineTranslateTool](https://github.com/Vacirr/PrincessMaker2RefineTranslateTool)：Steam Refine 版翻译工具，仅作术语/流程参考。
- [amayra/arc_conv](https://github.com/amayra/arc_conv)：通用视觉小说解包工具，是否支持本作未知。

### 同类汉化工程

- [BSoD123456/prism_dc_cn](https://github.com/BSoD123456/prism_dc_cn)：AI 翻译 + Python 改 GDI 的完整流程。
- [zhaohuahua7-web/deSPIRIA-ReWrite-CN](https://github.com/zhaohuahua7-web/deSPIRIA-ReWrite-CN)：带哈希校验与分 build 迭代的补丁发布范例。
- [FibrizoReturns/RentAHeroNo1-ChinesePatch-Dreamcast](https://github.com/FibrizoReturns/RentAHeroNo1-ChinesePatch-Dreamcast)：重建 3,292 字简体码表的案例。

### B 站调研（2026-11-30）

用多组关键词检索（「美少女梦工场 DC 汉化」「Princess Maker Collection」「T-44801M」「梦工场 收藏集」等）：

- **未发现** DC 版《Princess Maker Collection / 美少女梦工场 2+3 合集》的汉化发布、补丁或实况视频。B 站搜索 API 触发 412 风控，索引可能不全，但至少公开检索层面没有可复用补丁。
- 系列其他平台内容很多：PC/Steam 版全结局录屏、PSP《美少女梦工厂5》汉化发布（BV1WAsC64ERk）、《美少女梦工厂12345安卓手机版》等。
- 有价值的邻近资源：UP 主「江湖任我行不行」发布了 **PCE-CD《美少女梦工厂2》AI 汉化**（BV1QTnS6VEnB，2026-10-25），称剧情文本已翻译、流程可通关、少量场景残留日文字符，附百度网盘地址。平台不同，但可作为 PM2 术语/文本参考，也可尝试联系作者。
- DC 汉化圈近期活跃（如《燃烧吧！正义学园》简体完整汉化、《July》AI 汉化、《任性的桃天使1》PS/DC 中文版），说明 DC 汉化技术社区存在，但没有现成的本作成果。

结论：**没有可复用补丁，本项目仍需从零做**；PCE-CD AI 汉化是值得优先接触的旁证资源。

### DOS 中文底本提取（2026-11-30）

- **来源**：用户下载的精讯中文化 DOS 版 PM2（Big5 繁体）。
- **格式**：`*.LBX` 容器（末尾 6 字节 TOC 指针 + 20 字节目录项）→ 内部 `*.TXT` 脚本以 `0x0401` 开头，经 6 字节密钥 `13 A2 B4 6C 79 4C` 循环相减，再经自定义 LZSS 解压；`0x0C` 为换行。
- **工具**：`tools/extract_pm2_dos.py`；输出在 `reference/dos-cn/`。
- **成果**：264 个脚本，约 10.9 万汉字；255 个文件含汉字。3 个文件用到 Big5 扩展字符（HKSCS），已处理，无失败项。
- **分布**：结局 `TXEE` 97 个 / 5.8 万字；事件 `TXEV` 46 个 / 1.6 万字；主循环 `TXRT` 16 个 / 1.1 万字；打工 `TXJO` 15 个；冒险 `TXRP` 44 个；购物/训练等 `TXS/TXS2/TXTR/TXTX` 45 个。
- **注意**：脚本中夹杂大量控制码（`@P`、`@C`、`@T`、`TXLC(...)`、`LOAD(...)`、`IF (...)`）；对白行常以「」包裹。`DIALOGUE.txt` 是含汉字行的摘录，保留原始控制码。
- **合规**：这些是受版权保护的完整游戏文本，仅作本地翻译底本；**不要提交到公开仓库**，发布时只提供补丁差分。

---

## 7. 下一步需要你决定或提供

1. **镜像**：能否提供合法持有的 `T-44801M V1.004` GDI？没有它只能停留在纸面方案。
2. **目标字形**：做繁体、简体，还是先繁后简？我建议先繁体验证流程。
3. **中文底本**：精讯 DOS 繁体版已提取完成（264 脚本 / 10.9 万汉字）。还需确认 DC 版文本是否与之对齐；若你另有精讯 Windows/合集版或简体版，可作为对照。
4. **范围**：只汉化文字，还是也处理标题/结局图片内文字？建议一期只做文字。

确认以上四点后，就可以进入阶段 A：验盘、解包、产出第一版文件清单。
