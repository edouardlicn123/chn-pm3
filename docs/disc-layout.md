# DC 镜像勘查报告

日期：2026-11-30
镜像目录：`reference/dc-game/`（`Princess Maker Collection (Japan).cue` + Track 3 / Track 5）

## 1. 镜像校验

| 项 | 结果 |
|---|---|
| 轨道布局 | CUE 为 5 轨，MODE1/2352；Track03 ≈ 839 MB、Track05 ≈ 344 MB |
| Track03 MD5/SHA1 | 与 Dumpcast 的 `T-44801M V1.004` 记录**完全一致** |
| Track05 MD5/SHA1 | 与 Dumpcast 记录不同（同一镜像的另一份 rip，不影响内容识别） |
| 卷标 | Track03 PVD 卷标 `PM1`；Track05 无标准 `CD001` PVD |
| 系统 | 根目录含 `0WINCEOS.BIN`，确认为 Windows CE for Dreamcast 游戏 |

## 2. 文件系统解包

数据轨是 ISO9660，但扇区 LBA 有非标准偏移，且 Track03/Track05 是**连续编址的同一文件系统**：

| 区域 | 映射公式 |
|---|---|
| 根目录 / 目录项所在扇区 | 目录项 LBA − 45000 = 物理扇区（Track03） |
| Track03 文件数据 | 文件 LBA − 45000 = 物理扇区 |
| Track05 文件数据 | 文件 LBA − 402556 = Track05 内相对扇区 |

工具：`tools/extract_dc_disc.py`，清单：`data/file_manifest.csv`。

**清单规模**：1041 个文件，约 209.5 MiB。主要目录：

| 目录 | 内容 |
|---|---|
| `EVX/` | 44 个 `*.EVX`，事件脚本/文本包（**文本主战场**） |
| `FONT/` | `*.GFT` 字库文件 |
| `TALK/` | 语音 WAV |
| `EVENT/`、`ENDING/`、`JOB/` 等 | BMP 事件图、结局图、工作图 |
| `WIC/` | 4 个 `*.WIC`，同为 ABP 容器 |
| 根目录 | `PRIMA2.EXE`（PM2 主程序）、`PM3.EXE`、`MENU.EXE`、`0WINCEOS.BIN` |

确认合集内容：根目录同时有 `PRIMA2.EXE` 和 `PM3.EXE`，即 PM2 + PM3，与 Sega Retro 记录一致；Dumpcast 帖中"PM1+PM2"的说法不成立。

#### 版本确证（2026-11-30 复核）

四条互相独立的证据同时指向 PM2 + PM3，可以定论：

1. **PM2 主程序自证**：`PRIMA2.EXE` 内含 ASCII 串 `Princess Maker 2`、`@NINELIVES`、资源路径 `\CD-ROM\PATTERN\pm2font.bmp`、`PATTERN\PM2EQUIP.BMP`。
2. **PM3 安装信息自证**：`INST/INST.ABP` 与 `INST.IBD` 明写 `[AppName] "Princess Maker3JP"`、`[SOFT NAME] "プリンセス･メーカー〜ゆめみる妖精〜"`、`PM3WIN.EXE`、`ID_PM3JP.DAT`、`NINELIVES\\PM3`；`MIDI/PM3MIDI.TXT` 首行"★プリメ３用の音楽対応表"。
3. **脚本命名分层**：EVX 中 `2EVENT/2M00..2M05/2NAMEIN` 等属 PM2，`3EVENT/3M00/3M01` 属 PM3；无 `1*` 前缀文件。`1END.EVX` 内容是"体験版なので、ここまでで終わりです"，是体验版遗留提示，不代表含 PM1。
4. **外部权威**：Sega Retro（T-44801M, 2001-07-19, GeneX/Ninelives）明确为"Princess Maker 2 and Princess Maker: Yumemiru Yousei"（后者即 PM3）。全盘 manifest 中无任何 PM1 文件/字符串。

> 注意：这确认的是**作品构成**，不等于 DC 版 PM2 与精讯 DOS 版 PM2 文本一致。实测 DC `2EVENT.EVX` 的"学級委員/奨学金"事件在 DOS 繁中底本中 0 命中（學級委員/獎學金/資金援助/授業料 均无），说明两者是 PM2 的不同版本/译本，路线 A 的直接移植假设需重新评估。

## 3. EVX / ABP 格式分析

已提取 `EVX/`、`FONT/`、`WIC/` 与根目录文件到 `reference/dc-game-extracted/`。

### 3.1 头部结构（44 个 EVX 全部一致）

| 偏移 | 长度 | 含义 |
|---|---|---|
| 0x00 | 4 | 魔数 `41 42 50 5f`（`ABP_`） |
| 0x04 | 4 | **解压后字节数**（LE u32，如 `1END.EVX` = 292，`2EVENT.EVX` = 25356） |
| 0x08–0x17 | 16 | 全零 |
| 0x18 | 4 | 内容魔数 `13 ab d5 a2`（WIC 文件此处为 `73 68 d2 ab`） |
| 0x1c | 4 | 随文件变化（疑似校验值/ID） |
| 0x20 | 4 | 随文件变化（疑似校验值/ID） |
| 0x24 | 4 | 固定 `06 00 07 00`（版本/参数标记） |
| 0x18 起 | – | **压缩位流起点**（含 `13 ab d5 a2` 等字段本身） |

压缩比随文件大小从 1.01（1END）到 2.25。**已确认不是加密，而是私有位流 LZSS。**

### 3.2 解压算法（已破解 ✅）

通过反汇编 `MENU.EXE` 的 SH-4 代码定位到解压函数 **VA `0x13260`** 及其位读取器 **VA `0x13160`**，完整还原算法：

- **位流 MSB-first**：32 位 `state` 窗口 + `avail` 计数；每次取 `state` 最高位作控制位，`state <<= 1`、`avail--`；`avail` 耗尽时从输入读一个新的 LE u32 重装。
- **控制位 = 1** → 字面量：再读 8 位输出 1 字节。
- **控制位 = 0** → 回溯引用：读 12 位偏移 `off`（0 表示结束）、读 4 位长度 `ln`，复制 `ln + 2` 字节，源为环形缓冲 `ring[(off + i) & 0xfff]`。
- **环形缓冲** 4096 字节，写索引初值 1；复制出的字节同时写回 ring。
- **压缩数据从文件偏移 0x18 开始**——头部的 `13 ab d5 a2`、`01 06 e4 08` 等字段其实就是位流的前几个 word，并非独立元数据。这是之前反复失败的根因。

判据验证：`1END.EVX` 解压 292/292，`2EVENT.EVX` 解压 25356/25356，全部精确匹配头部记录的解压后大小。解压结果以 `EVX0` 魔数开头，`2EVENT` 内还含作者署名 `This is EVX(Lib) File. By WILD_BUG (O.Akaogi) & take.i`。

实现：`tools/extract_dc_evx.py`。**44 个 EVX 全部解压成功，0 失败**，输出日文原文 5703 行 / 约 7.5 万日文字，保存在 `reference/dc-text/`。文本是 `EVX0` 混合容器（文本块 + 指针/控制数据交错），工具用 SJIS 合法字节区间扫描提取可读行，保留了 `%frstname`、`[01 ...]`、`G1521` 等占位符与控制码。

### 3.3 主程序中的线索

- `PRIMA2.EXE`：搜索不到 `ABP_` 或 `13 ab d5 a2`；ABP 处理不在 PM2 主程序。
- `PM3.EXE`、`MENU.EXE`：各含 1 处 `ABP_` 字符串（文件偏移 0x2c4c / 0x2810），附近是一张指针表；`PM3.EXE` 还含 4 处 `EVX` 和 1 处 `.EVX` 字符串（0xc680、0xf658、0x37ef5、0x37efd）。
- 这两个 EXE 是 **SH-4 Windows CE PE**（machine 0x1a6，imagebase 0x10000，4 个段 `.text/.rdata/.data/.pdata`）。
- 关键突破：`ABP_` 字符串（VA `0x13410`）在 `MENU.EXE` 中被 `0x131fc`、`0x1323a` 两处 `mov.l` 引用；沿此定位到 `0x131f0` 的文件类型分派函数，进而找到真正调用解压例程 `0x13260` 的路径。
- 用 capstone 的 `skipdata=True` 全量反汇编 `.text`（约 9.9 万条指令）才找到这些引用——普通线性反汇编会在内嵌常量池处提前停止。
- 魔数 `13 ab d5 a2` 与 `ABP_` 字符串地址在代码中**没有硬编码比较**，解压函数不校验它们——它们只是位流的开头数据。这解释了为何静态搜魔数一无所获。

### 3.4 参考项目排查（按用户建议）

| 项目 | 结论 |
|---|---|
| `BSoD123456/prism_dc_cn` | 整套 Python 工具处理的是另一款游戏的未压缩字节码 `SCRIPT.BIN`；Ghidra 函数库 `ghidra_funcs.c` 是脚本解析器，无解压例程 |
| `closedsockets/dreamcast-translation-kit` | README 明确排除 compressed text / custom encoding，不适用 |
| `FibrizoReturns/RentAHeroNo1-...` | 技术说明讲另一款游戏的文本池与字库重建，无 ABP 内容；方法论（先看文本载体结构、字库墨量一致）可借鉴 |
| `gitendo/pm2txt`、`ValleyBell/ExtractorsDecoders` | DOS 版 LBX 提取器，已用于中文底本 |
| 全网检索 ABP_ / 魔数 | 无该格式公开资料；搜索结果被同名成人影片编号与无关 ABP 格式污染 |

## 4. 当前结论与下一步

**已完成**：验盘、解包、完整文件清单、确认 2+3 合集、**ABP 位流 LZSS 完全破解**、44 个 EVX 全部解压、日文原文提取 5703 行。

**最大技术阻塞已解除**：DC 版日文文本已可稳定提取。剩下的是工程问题：

1. **文本结构解析**：`EVX0` 是混合容器，需解析其文本块/指针表结构，确定每条对白的槽位与可回写空间（为回写补丁做准备）。当前 `*.txt` 是按 SJIS 字节区间扫描的行，不含槽位信息。
2. **与 DOS 中文底本逐条对齐**：初步看 DC 版与 DOS 版具体事件并非简单一一对应（DC 有「学級委員/奨学金」等事件，DOS 底本未直接搜到对应词），可能是版本差异或译法不同。需建立对齐表，评估移植路线覆盖率。
3. **字库分析**：检查 `FONT/*.GFT` 的字形覆盖，确认繁体汉字是否够用。
4. **WIC 文件**：同为 ABP 容器但第二魔数不同（`73 68 d2 ab`），可用同一解压器处理。

**产物**：`tools/extract_dc_evx.py`、`reference/dc-text/`（44 个 `.bin` 解压原文 + 44 个 `.txt` 日文行 + `INDEX.md`）。

## 5. 合规提醒

`reference/dc-game/` 内是用户合法持有的游戏镜像，体积大且受版权保护，**不要提交到公开仓库**。`.gitignore` 已排除镜像与提取文件。发布时只提供补丁差分（BPS/DCP）、源码与文档。
