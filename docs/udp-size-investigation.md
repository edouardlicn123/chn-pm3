# UDP 工具链实测报告：GDI 生成、镜像大小控制与 GD-ROM 容量上限

> 调查日期：2026-11-30
> 对象：Universal Dreamcast Patcher (UDP) 2.1.9，源盘为《Princess Maker Collection (Japan)》Redump CUE/BIN
> 结论可复现：见 [tools/udp-size-test/README.md](../tools/udp-size-test/README.md)

---

## 0. 调查目标

用户提出两个问题，本轮用**实跑工具链 + 读源码 + 查硬件规格**三条证据链回答：

1. 把 UDP 工具链拉下来实际生成一个 GDI，看它**能否控制输出为「同样大小」**；
2. **大于标准尺寸的文件/镜像，实体机器是否读不了**。

先给结论：

- UDP **没有「保持原盘尺寸」的开关**，但它把输出**恒定填充到 GD-ROM 标准满容量**（末轨结束 LBA 固定 549150）。因此输出大小**可预测、与补丁内容无关**，同一源盘 + 任意不超容量的补丁 → 全盘字节数完全相同。
- 若输出格式选 **CUE/BIN**，实测总字节数与原盘**严格一致（差 0 字节）**；若输出 **GDI**，与原盘 CUE/BIN 差 −450 扇区，这是**格式转换差异**，不是容量差异。
- **替换已有文件与新增文件同样有效**：把 `EVX/1END.EVX` 从 288 B 改成 8 MiB、同时新增一个文件，实测 `FILES_OVERWRITTEN=1 / FILES_ADDED=1`，从产物 ISO 里读回确认内容确已替换，全盘字节数仍与基线差 0（实验 E）。
- 「总体文件不超容量」要按**重建后的紧凑 ISO 布局**算，不是把原盘文件大小简单相加。UDP 会回收原厂 padding 并重新紧凑排布，因此实际余量明显大于原盘看起来的空余（+100 MiB 新增文件实测成功）。
- UDP **硬性拒绝**生成超过 GD-ROM 标准容量的镜像，报错 `Disc image is too big for GD-ROM, can't build`。所以走 UDP 根本不会产出「超标准尺寸」的成品。
- 实体机侧：GD-ROM 高密度区物理容量固定 504,150 扇区 / 1,185,760,800 字节。能生成（≤ 549150 LBA）的标准镜像，**模拟器、ODE、真实光驱都能读**；超标准镜像在格式与工具层面就不存在，谈不上「读不了」。刻录 CD-R 另有限制（约 700 MB），必须转 CDI。

---

## 1. 环境与工具链落地

本环境是 Linux（deepin/ostree），没有 wine / mono / dotnet 全局安装，UDP 是 GUI 程序。采用**绕开 GUI、直接调用其 Core 库**的方案：

| 组件 | 来源 | 落地位置 |
|---|---|---|
| UDP 源码 | `git clone --depth 1 DerekPascarella/UniversalDreamcastPatcher` | `tools/upstream/UniversalDreamcastPatcher/` |
| UDP Linux 发布包 | release 2.1.9 `UniversalDreamcastPatcher.v2.1.9-linux-x64.tar.gz` | `tools/upstream/udp-release/` |
| .NET 8 SDK | `dotnet-sdk-8.0.404-linux-x64.tar.gz` | `/home/edo/.workbuddy/dotnet/`（隔离目录，非项目内） |
| 无头 CLI harness | 本项目自写 | `tools/udp-size-test/` |

关键做法：UDP 的 `src/UniversalDreamcastPatcher.Core` 是纯托管库，只有 `UdpNatives` 私有 NuGet 包（xdelta3 / CHD 原生二进制）不可得。本调查只用**整文件替换**和 **GDI/CUE-BIN 输出**，不需要 xdelta 与 CHD，因此 `prepare_core.py` 复制 Core 后做两处改写：写死程序集版本、移除 `UdpNatives` 引用，保留公开的 `System.IO.Hashing`。随后 `dotnet build` 编译 `Program.cs`，直接调用 `PatchApplier.ApplyAsync`。

> 注：Xvfb 无头 GUI 方案在本环境失败（ostree 只读挂载导致 apt 无法安装，deepin deb 源返回错误页），故未采用。CLI harness 反而更可控、可脚本化。

---

## 2. 源码里的决定性常量

`src/UniversalDreamcastPatcher.Core/DiscUtilsGD/DiscUtils.Iso9660/GDROM/GDromBuilder.cs`：

```csharp
const int GD_START_LBA = 45000;
const int GD_END_LBA   = 549150;      // 固定上限
...
_builder.LBAoffset = GD_START_LBA;
_builder.EndSector = GD_END_LBA;      // 给 ISO builder 设终点
...
track3.FileSize = (GD_END_LBA - GD_START_LBA) * DATA_SECTOR_SIZE;
lastTrack.FileSize = (GD_END_LBA - GD_START_LBA - firstFileStart) * DATA_SECTOR_SIZE;
```

`CDBuilder.cs` 的容量判定：

```csharp
long desiredLength = (EndSector - LBAoffset) * SectorSize;   // (549150-45000)*2048
if (totalLength < desiredLength)
    totalLength = desiredLength;                            // 不足 → 补零填满
else
    throw new Exception("Disc is too big, exceeds the desired end sector.");  // 超出 → 拒绝
```

`PatchApplier.ApplyAsync` 以 `TruncateData = false` 调用 `GDromBuilder`，即**不裁剪尾部 padding**。这两段代码直接决定了下面所有实验结果：

- 内容少于标准容量 → 补零填到 549150；
- 内容超过标准容量 → 抛异常，不生成镜像。

`GD_END_LBA - GD_START_LBA = 504150` 扇区，正是 GD-ROM 高密度区的标准容量。

---

## 3. 实验设计

源盘固定为 `reference/dc-game/Princess Maker Collection (Japan).cue`（5 轨：T1 数据 450 扇区、T2 音轨、T3 数据 356,764 扇区、T4 音轨、T5 数据 146,594 扇区；合计 505,542 扇区 / 1,189,034,784 字节）。

`.dcp` 就是普通 ZIP，条目按相对路径映射到盘内文件；空 ZIP = 纯重建。

| 实验 | 补丁内容 | 输出格式 | 目的 |
|---|---|---|---|
| **A** | 空补丁（0 改动） | GDI | 基线：纯重建一次，看输出尺寸 |
| **B** | 新增 `BIGTEST.DAT` = 100 MiB | GDI | 补丁内容变化后，输出大小是否变 |
| **C** | 新增 `HUGETEST.DAT` = 1 GiB | GDI | 超标准容量时的行为 |
| **D** | 空补丁 | CUE/BIN | 同格式往返，总字节是否与原盘一致 |
| **E** | 把已有 `EVX/1END.EVX` 从 288 B 换成 8 MiB（写入可识别标记）＋新增 `CHNTEST.TXT` 28 B | GDI | 「改已有文件」是否生效、变长后总大小是否仍恒定 |

---

## 4. 实测结果

### 4.1 尺寸总表（2352 字节/扇区）

| 场景 | T1 | T2 | T3 | T4 | T5 | 全盘总字节 | 与原盘差 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 原盘 Redump CUE/BIN | 450 | 942 | 356,764 | 792 | 146,594 | **1,189,034,784** | — |
| A 空补丁 → GDI | 450 | 792 | 295,015 | 717 | 208,118 | **1,187,976,384** | −1,058,400 |
| B +100 MiB → GDI | 450 | 792 | 243,815 | 717 | 259,318 | **1,187,976,384** | −1,058,400 |
| E 替换 8 MiB + 新增 → GDI | 450 | 792 | 290,919 | 717 | 212,214 | **1,187,976,384** | −1,058,400 |
| D 空补丁 → CUE/BIN | 450 | 942 | 295,165 | 717 | 208,268 | **1,189,034,784** | **±0** |
| C +1 GiB → GDI | — | — | — | — | — | **失败，无 disc.gdi** | — |

### 4.2 A vs B：输出大小与补丁内容无关

- A：`SUCCESS=True`，`FILES_ADDED=0`
- B：`SUCCESS=True`，`FILES_ADDED=1`（100 MiB 新文件确实写进盘）
- **A 与 B 全盘字节数差 = 0**，数据轨合计扇区都是 503,133。

但各轨分配明显变化：T3 从 295,015 → 243,815 扇区，T5 从 208,118 → 259,318 扇区。原因是 UDP 把 CDDA 音轨放在数据中间，会按第一条音轨之后的数据量重算 T3/T5 分界；音轨 LBA 从 340165 移到 288965。**总量恒定，内部分区随内容浮动**。

两份 `disc.gdi` 的末轨都精确终止于 **LBA 549150**：

```
A: track05.bin  LBA 341,032 + 208,118 = 549,150
B: track05.bin  LBA 289,832 + 259,318 = 549,150
```

这就是 `GD_END_LBA` 常量。

### 4.3 D：CUE/BIN 输出与原盘严格同尺寸

UDP 输出 CUE/BIN 时由 `RedumpAssembler` 把重建的 GDI 重新打包成 Redump 风格。实测**全盘总字节 1,189,034,784，与原盘差 0 字节**，连 505,542 总扇区数都一样。

各轨仍有差异（T3 356,764 → 295,165、T5 146,594 → 208,268、T4 792 → 717），但 75 扇区的 pregap 在音轨与数据轨之间重新归属后总和守恒。生成的 `.cue` 也保留了 `REM SINGLE-DENSITY AREA` / `REM HIGH-DENSITY AREA` 两段注释，格式合法。

> 这也解释了 A/B 的 −1,058,400 B（= 450 扇区 = T1 大小）：GDI 格式不把音轨 pregap（INDEX 00）计入 `.raw`，而 Redump CUE/BIN 计入 `.bin`。**GDI 与 CUE/BIN 的总字节天然不可直接比较**。

### 4.4 C：超容量被硬性拒绝

```
SUCCESS=False
ERROR=An unexpected error occurred.
Disc image is too big for GD-ROM, can't build
EXIT=1
```

输出目录只留下 3 个音轨文件（track01.bin / track02.raw / track04.raw），**没有 disc.gdi、没有数据轨**。对应 `CDBuilder.cs` 的 `throw new Exception("Disc is too big, exceeds the desired end sector.")` 被 `PatchApplier` 包装成友好提示。

也就是说：UDP 不是「生成后让实体机读不了」，而是**根本不生成**。

### 4.5 后台任务状态的坑

历次重建的后台任务通知均报 `failed`，但读日志实际都是 `SUCCESS=True` / `EXIT=0`（C 是预期的 `EXIT=1`）。原因是外层 `tail` 与 shell 退出码组合，以及超长任务的通知判定。**验收必须以日志里的 `SUCCESS=` 与 `EXIT=` 为准**，不能只看任务状态。

### 4.6 E：替换已有文件确实生效

日志：

```
SUCCESS=True
FOLDER=.../out-edit/edit [GDI]
FILES_PATCHED=0
FILES_OVERWRITTEN=1      <-- 覆盖已有文件
FILES_ADDED=1            <-- 同时新增文件
EXIT=0
```

源码侧对应 `PatchApplier.cs` 的合并逻辑，替换与新增走同一个分支：

```csharp
foreach (var entry in Directory.EnumerateFileSystemEntries(patchDir)) {
    ...
    var target = Path.Combine(sourceDir, name);
    File.Copy(entry, target, overwrite: true);   // 同名即覆盖
}
```

为排除「原文件被保留、另加了一份同名文件」的可能，用 `tools/udp-size-test/verify_replace.py` 直接解析产物 GDI 的 ISO9660 目录并读回文件内容：

| 检查 | A（空补丁基线） | E（替换补丁） |
|---|---|---|
| `EVX/1END.EVX` 条目数 | 1 | 1 |
| 条目大小 | 288 B | **8,388,608 B** |
| 开头字节 | `ABP_$...`（原 EVX 容器头） | `PM3CN-REPLACED-1END-EVX-XXX...`（测试标记） |
| `CHNTEST.TXT` | 不存在 | 存在，28 B，内容正确 |
| 全盘字节 | 1,187,976,384 | **1,187,976,384（差 0）** |
| 末轨结束 LBA | 549150 | **549150** |

结论：**已有文件可以被替换、可以任意变长，且不影响镜像总大小**；替换是覆盖而非并存。

> 解析时踩到的一个坑（已记录在验证器里）：GD-ROM 的 ISO9660 目录项 `extent` 字段存的是**绝对 FAD/LBA**（本盘 root extent = 45020），不是相对卷起点的逻辑块号。只有 PVD 位置（逻辑块 16 → FAD 45016）需要 `+ GD_START_LBA`。此外 GDI 数据轨是 MODE1/2352，每个物理扇区前 16 字节是扇区头，ISO 用户数据在 `[16:2064]`；还需按 `disc.gdi` 的数据轨 `[lba, lba+扇区数)` 把 FAD 映射到 track03 / track05 文件。

---

## 5. 回答一：能否控制「同样大小」的文件？

分三层，避免混淆：

1. **镜像总大小**：UDP 不提供「保持原尺寸」选项，但输出**恒定等于 GD-ROM 标准满容量**，因此大小完全可预测、可复现（官方称 deterministic / byte-identical）。同一源盘、任意不超容量的补丁，全盘字节数一模一样 —— 实测 A = B = 1,187,976,384 B。
   - 源是 Redump CUE/BIN、输出也选 **CUE/BIN** → 与原盘**严格同尺寸**（D 实测差 0 字节）。
   - 输出 **GDI** → 与原盘 CUE/BIN 差 450 扇区，属格式差异，不是变大或变小。
   - 若源本来就是标准 TOSEC GDI，输出 GDI 通常也同尺寸（两者都是 549150 终止），本轮未单独实测，属合理推断。

2. **单个文件大小**：UDP 是**文件级补丁**，被替换的文件可以任意变长、可以新增文件，只要总量不超 549150 LBA，镜像总大小不受影响（B 已证明）。这正是它比同尺寸扇区写回（`tools/write_dc_disc.py`）强的地方。

3. **想要「更小」的镜像**：UDP 给不了（它总是填满）。要裁剪 padding 得用 GDIbuilder 的 `-truncate`，或专门的 trimmed GDI 工具。GDI 格式本身允许小于标准，`.gdi` 描述文件按 TOC 给出真实 LBA。

**一句话**：UDP 不能「保持某个指定尺寸」，但能保证「永远输出标准满容量」；对汉化而言这反而更安全 —— 译文变长不会撑爆镜像，也不会改变镜像总大小。

---

## 5.1 「只要不超容量就能改文件」—— 成立，但口径要说清

这基本正确，但「容量」和「改」各有具体口径，混淆会踩坑。

### 容量：指重建后的紧凑 ISO 内容，不是原盘轨道大小

- 严格说不是「GDI 的最大容量」。**GDI 只是 TOC 描述文件，没有容量概念**；上限来自 **GD-ROM 高密度区物理规格**：`GD_END_LBA − GD_START_LBA = 504150` 扇区，按 2048 B 用户数据算 = **1,032,499,200 B ≈ 984.7 MiB**，正是 `CDBuilder.cs` 里的 `desiredLength`。
- UDP 判定的是**重建后紧凑排布的 ISO 内容总长度**（所有文件 + 目录项 + 路径表 + 启动文件），既不是原盘各轨字节数，也不是单个文件大小。
- 本盘实测：`data/file_manifest.csv` 共 **1,078 个文件、合计 219,645,140 B ≈ 209.5 MiB**。空补丁 GDI 的数据轨有 503,583 扇区，其中约 **774 MiB 是补零 padding**；UDP 重建时把这些 padding 回收、文件紧凑重排，所以**真实可用余量约 775 MiB**。实验 B 的 +100 MiB 正是从这部分腾出来的。
- 这解释了为什么 `docs/write-back.md` 里同尺寸写回路线说「余量很小」：`write_dc_disc.py` 是**按固定 LBA 原地覆写**，不能挪动文件，单个文件受限于**原 extent 大小**。**两条路线的余量口径完全不同**，不能混为一谈：UDP 是整盘重排（余量大），原地写回是就地填缝（余量小）。

### 改：可以覆盖/新增/变长，但有以下边界

1. **可替换、可新增、可任意变长/变短** —— 实验 E 已实测，且是覆盖（`overwrite: true`）而非并存，ISO 里同名条目始终只有 1 个。
2. **路径必须与原盘 ISO 内路径一致**（目录层级要对，大小写不敏感；`;1` 版本后缀属 ISO 层）。路径写错就变成「新增一个文件」，原文件仍留在盘上占空间。
3. **不能删除文件**。DCP 的语义是「源盘全量文件 + 补丁覆盖/新增」，`PatchApplier` 没有 drop 分支。要腾空间只能缩小内容，不能移除资源。
4. **xdelta 差分要求源盘文件精确匹配**，版本不对会报 `The patch references a file that is missing from your source disc image`。
5. **`bootsector/IP.BIN` 可随补丁覆盖启动扇区**；**CDDA 音轨不能通过 DCP 修改**，UDP 原样保留源盘音轨（实验 A–E 的音轨 LBA/大小都随之重排但内容不变）。
6. **ISO9660 约束仍在**：文件名/目录层级限制、extent 连续分配、大文件不能跨音轨区；单个文件当然也受总容量约束。
7. **UDP 是整盘重建，所有文件 LBA 都会变**（E 里 `1END.EVX` 的 FAD 从 353,524 → 349,429）。因此**不能先用 `write_dc_disc.py` 按固定 LBA 写回、再把结果交给 UDP 应用** —— 两条发布链路必须二选一。
8. **超容量是构建期硬失败**，不会产出「能生成但实体机读不了」的半成品；失败时输出目录只剩音轨残留（实验 C）。

**对汉化的实际含义**：209.5 MiB 真实内容 vs 984.7 MiB 上限，译文与字库膨胀几十 MiB 毫无压力。真正要守的是**补丁路径与原盘一致**、**别把两套写盘流程混用**，而不是担心容量。

---

## 6. 回答二：大于标准尺寸的文件实体机读不了吗？

### 6.1 先明确「标准尺寸」是物理规格

多份独立实测（[dc-dinocrisis-doc](https://github.com/vs-sr-dev/dc-dinocrisis-doc/blob/master/docs/03-the-two-areas.md)、[dc-platformnotes-doc](https://github.com/vs-sr-dev/dc-platformnotes-doc/blob/main/dc-platform-notes.md)）对商业 GD-ROM 做了全扇区普查，结论一致：

- 高密度区 **TRACK 03 = 504,150 扇区 = 1,185,760,800 字节**（MODE1/2352）；
- 不同厂商、不同年份的盘，这个数**逐字节相同**；
- 实际内容不足的部分是**补零 padding**（"a third of the disc is a hole"）；
- 高密度区起始绝对 LBA = 45000，结束 = 549150。

所以「大于标准尺寸」在 GD-ROM 世界里**不是一个合法状态**：物理盘容量固定，压盘时一律填到这个上限；镜像格式（GDI/CUE-BIN）与构建工具也按这个上限生成。

### 6.2 分场景

| 场景 | 能否读 > 549150 LBA 的镜像 | 说明 |
|---|---|---|
| **UDP / GDIbuilder 生成** | **不会生成** | 源码里 `EndSector = GD_END_LBA` + 溢出抛异常；UDP 实测报错 `Disc image is too big for GD-ROM` |
| **Flycast 等模拟器** | 一般能加载任意长度 track 文件 | 按 `.gdi` TOC 读，但超出标准 LBA 的部分游戏侧不会访问；无实际意义 |
| **ODE（GDEMU / MODE）** | 不宜，实践中不存在 | ODE 按 `.gdi` TOC 模拟 GD-ROM，从 SD 卡文件读取；**小于标准（trimmed GDI）很常见且可玩**（[gdi-utils](https://github.com/Alternating/gdi-utils) 明确说明转换后可在 GDEMU 启动）。但 LBA 超过标准会让游戏通过 GD-ROM 系统调用（FAD = LBA + 150）寻址越界，固件也有 track 数上限（GDromBuilder 要求 1–97 条高密度轨）。本环境无真机，此项为基于规格与工具行为的**推断**，非实测 |
| **真实 GD-ROM 光驱 / 原版盘** | 读不了 | 物理高密度区就 504,150 扇区，固件按固定 TOC 寻址，超出部分不存在 |
| **刻录 CD-R（GD-R / MIL-CD）** | 更刻不下 | 普通 CD-R 约 700 MB，而标准 GD-ROM 高密度区 1.2 GB；转 CDI 必须**裁剪 / 重压缩内容**（去掉 padding、重编码视频、改 IP.BIN/FAD）。超 1.2 GB 的镜像连转换工具都拒绝 |

### 6.3 更准确的说法

不是「实体机读不了超尺寸镜像」，而是：

1. **工具层**：UDP/GDIbuilder 直接拒绝生成；
2. **格式层**：GD-ROM 容量固定，超标准镜像不是合法 GD-ROM；
3. **硬件层**：真实光驱物理上装不下；ODE 虽能读任意大小 SD 文件，但超出标准 LBA 的部分对游戏无意义且可能越界；
4. **可生成即可读**：只要 UDP 成功输出（≤ 549150 LBA），这份镜像在模拟器 / ODE / 真实盘上都是标准 GD-ROM，与商业原版盘同构。

对本项目的直接含义：**只要补丁能被 UDP 成功应用，成品就一定能给实体机用**；反之若译文/资源膨胀到触发那条异常，UDP 会拦下来，需要精简资源而不是担心兼容性。

---

## 7. 对本项目的决策更新

| 事项 | 之前判断 | 实测修正 |
|---|---|---|
| UDP 输出大小 | 「不保证与原盘一致」 | **恒定标准满容量**；CUE/BIN 输出与原盘差 0 字节；GDI 输出与 CUE/BIN 源差 450 扇区（格式差异） |
| 文件变长的影响 | 担心数据轨变大 | 总量不变，只是 T3/T5 分界与内部 padding 重排 |
| 替换已有文件 | 仅从源码推断可行 | **实测生效**：288 B → 8 MiB 覆盖成功，ISO 内同名条目唯一，总大小不变 |
| 可用余量 | 「原盘约 1.18 GB，余量很小」 | 那是原地写回的口径；UDP 重排后真实内容仅 209.5 MiB，可用余量约 775 MiB |
| 超容量风险 | 推测实体机读不了 | **工具直接拒绝生成**，风险在构建期暴露，不会流到玩家端 |
| 发布格式 | GDI + `.dcp` | 维持不变；若要与原 Redump CUE/BIN 严格同尺寸，让玩家选 CUE/BIN 输出 |

`docs/write-back.md` 第 9 节已据此补充实测数据；严格同尺寸的另一条路仍是 `tools/write_dc_disc.py` 原地扇区写回。

---

## 8. 复现方法

```bash
# 1) 工具链已在 tools/upstream/UniversalDreamcastPatcher/ 与 tools/udp-size-test/
# 2) 需要 .NET 8 SDK；本环境用隔离目录
export DOTNET=/home/edo/.workbuddy/dotnet/dotnet
export UDP_SRC_CUE="reference/dc-game/Princess Maker Collection (Japan).cue"

# 3) 一键复现五个实验（每次重建约 1.2 GB，共约 15–25 分钟）
bash tools/udp-size-test/run.sh

# 或只跑某几个
UDP_STEPS="A B E" bash tools/udp-size-test/run.sh

# 4) 只看已有产物的尺寸对比
python3 tools/udp-size-test/compare.py \
  work/udp-size-repro/out-empty work/udp-size-repro/out-big \
  work/udp-size-repro/out-edit

# 5) 单独验证 E 的替换内容是否真的写进了 ISO
MARK=$(python3 -c "import sys;sys.path.insert(0,'tools/udp-size-test');from make_patches import REPLACE_MARK;print(REPLACE_MARK.decode())")
python3 tools/udp-size-test/verify_replace.py \
  "work/udp-size-repro/out-edit/edit [GDI]" EVX/1END.EVX \
  --expect-mark "$MARK" --expect-size 8388608
```

`run.sh` 会：`prepare_core.py` → `dotnet build` → `make_patches.py`（4 个补丁）→ 5 次 `harness.dll` → 实验 E 自动调用 `verify_replace.py` 读回验证 → `compare.py`。日志写在 `work/udp-size-repro/run-*.log`。

本轮实测产物在 `work/udp-test/`（已被 `.gitignore` 排除，不入库）。

---

## 9. 结论摘要

1. UDP 成功从原版 CUE/BIN 重建出可启动结构的 GDI，五个实验全部有明确结果。
2. **输出大小与补丁内容无关**：空补丁、+100 MiB 新增、8 MiB 替换 + 新增，全盘字节数两两差 0；末轨都终止在 LBA 549150。
3. **替换已有文件实测生效**：`EVX/1END.EVX` 288 B → 8 MiB，ISO 内同名条目唯一、内容确已覆盖，总大小不变。
4. **CUE/BIN 输出与原盘严格同尺寸**（1,189,034,784 B，差 0）；GDI 输出差 −450 扇区属格式差异。
5. **+1 GiB 超容量补丁被拒绝**：`Disc image is too big for GD-ROM, can't build`，不产出镜像。
6. 源码根因：`GD_END_LBA = 549150` + `CDBuilder` 的「不足补零 / 超出抛异常」；`PatchApplier` 的 `File.Copy(..., overwrite: true)` 决定替换语义。
7. 容量口径：上限 984.7 MiB 是 GD-ROM 高密度区物理规格；本盘真实内容仅 209.5 MiB，UDP 回收约 774 MiB padding 后余量约 775 MiB —— 与原地写回路线的「余量小」不是一回事。
8. GD-ROM 高密度区固定 504,150 扇区 / 1,185,760,800 B，超标准镜像在工具与格式层面就不合法；能生成的标准镜像实体机可读。
9. 汉化实务：译文变长不会撑大成品镜像，也不会影响实体机兼容性；要守的是补丁路径一致、不混用两套写盘流程，而不是担心容量。

---

## 附：证据来源

- UDP 源码（本地）：`tools/upstream/UniversalDreamcastPatcher/src/UniversalDreamcastPatcher.Core/`
  - `Patching/PatchApplier.cs`、`Patching/PatchBuilder.cs`
  - `DiscUtilsGD/DiscUtils.Iso9660/GDROM/GDromBuilder.cs`、`CDBuilder.cs`
- UDP README：<https://github.com/DerekPascarella/UniversalDreamcastPatcher>
- GD-ROM 全扇区普查：<https://github.com/vs-sr-dev/dc-dinocrisis-doc/blob/master/docs/03-the-two-areas.md>
- 平台规格对照：<https://github.com/vs-sr-dev/dc-platformnotes-doc/blob/main/dc-platform-notes.md>
- Dreamcast 硬件规格（GD-ROM 章节）：<https://github.com/chriz2600/DreamcastHDMI/blob/master/Documents/Dreamcast_Hardware_Specification_Outline.pdf>
- GDIbuilder（End LBA / padding 设计）：<https://github.com/Sappharad/GDIbuilder>
- GDI pregap / trimmed 兼容 ODE：<https://github.com/Alternating/gdi-utils>
- GDEMU→MODE 的真实 `.gdi` 布局样例：<https://github.com/DerekPascarella/Convert-GDEMU-SD-Card-to-MODE>
