# UDP 无头重建 / 镜像大小验证工具

绕开 Universal Dreamcast Patcher 的 GUI，直接调用它的 `Core` 库做 GDI / CUE-BIN 重建，用于验证「输出镜像大小是否可控」「超标准容量会发生什么」。

完整调查结论见 [docs/udp-size-investigation.md](../../docs/udp-size-investigation.md)。

## 为什么需要 harness

UDP 是 .NET 8 GUI 程序；本环境（Linux）没有 wine / mono / 全局 dotnet，且 Xvfb 因 ostree 只读挂载装不上。但它的 `src/UniversalDreamcastPatcher.Core` 是纯托管库，可以直接被控制台程序引用。唯一障碍是私有 NuGet 包 `UdpNatives`（xdelta3 / CHD 原生二进制），而**整文件替换 + GDI/CUE-BIN 输出**这条路径用不到它。

## 文件

| 文件 | 作用 |
|---|---|
| `Program.cs` | CLI harness，调用 `PatchApplier.ApplyAsync`，输出 `SUCCESS= / ERROR= / FILES_*` |
| `harness.csproj` | 引用 `build/Core/` |
| `prepare_core.py` | 从 `tools/upstream/UniversalDreamcastPatcher/src/UniversalDreamcastPatcher.Core` 复制一份可编译 Core：写死版本、移除 `UdpNatives` |
| `make_patches.py` | 生成 4 个 ZIP 补丁：`empty.dcp` / `big.dcp`(100 MiB) / `huge.dcp`(1 GiB) / `edit.dcp`(替换 `EVX/1END.EVX` 为 8 MiB + 新增 `CHNTEST.TXT`) |
| `compare.py` | 对比多个 GDI 输出目录的轨大小、总字节、末轨结束 LBA |
| `verify_replace.py` | 直接解析产物 GDI 的 ISO9660 目录并读回指定文件，验证替换/新增是否真的写进盘 |
| `run.sh` | 一键复现 A/B/C/D/E 五个实验，E 自动调用验证器 |

## 前置条件

- .NET 8 SDK（`dotnet` 在 PATH，或用 `DOTNET` 环境变量指定路径）
- UDP 源码已克隆到 `tools/upstream/UniversalDreamcastPatcher/`
- 原版镜像 `reference/dc-game/Princess Maker Collection (Japan).cue`
- 约 8–10 GB 空闲磁盘（每次重建会复制约 1.2 GB 源盘并写出约 1.2 GB 成品）

## 复现

```bash
export DOTNET=/home/edo/.workbuddy/dotnet/dotnet   # 或系统 dotnet
bash tools/udp-size-test/run.sh                     # 全部五个实验

UDP_STEPS="A B E" bash tools/udp-size-test/run.sh   # 只跑 A、B、E
python3 tools/udp-size-test/compare.py \
  work/udp-size-repro/out-empty work/udp-size-repro/out-big \
  work/udp-size-repro/out-edit

# 单独验证替换内容（E 也会自动做这一步）
MARK=$(python3 -c "import sys;sys.path.insert(0,'tools/udp-size-test');from make_patches import REPLACE_MARK;print(REPLACE_MARK.decode())")
python3 tools/udp-size-test/verify_replace.py \
  "work/udp-size-repro/out-edit/edit [GDI]" EVX/1END.EVX \
  --expect-mark "$MARK" --expect-size 8388608
```

`run.sh` 的输出目录默认 `work/udp-size-repro/`，可用 `UDP_WORK` 覆盖；源盘用 `UDP_SRC_CUE` 覆盖。

> 后台运行注意：本环境任务通知曾误报 `failed`，但日志里其实是 `SUCCESS=True / EXIT=0`。**验收以 `run-*.log` 中的 `SUCCESS=` 和 `EXIT=` 为准**。

## 实测结果（2026-11-30）

| 实验 | 补丁 | 输出 | 结果 | 全盘字节 |
|---|---|---|---|---:|
| 原盘 | — | Redump CUE/BIN | 基线 | 1,189,034,784 |
| A | 空 | GDI | SUCCESS | 1,187,976,384 |
| B | +100 MiB | GDI | SUCCESS, `FILES_ADDED=1` | 1,187,976,384 |
| C | +1 GiB | GDI | **FAIL** `Disc image is too big for GD-ROM, can't build` | — |
| D | 空 | CUE/BIN | SUCCESS | 1,189,034,784（与原盘差 0） |
| E | 把 `EVX/1END.EVX` 288 B → 8 MiB，同时新增 28 B 文件 | GDI | SUCCESS, `FILES_OVERWRITTEN=1` `FILES_ADDED=1` | 1,187,976,384 |

- A、B、E **字节完全一致**：UDP 恒定填充到固定 `GD_END_LBA = 549150`，输出大小与补丁内容无关。
- 三份 `disc.gdi` 末轨都终止在 LBA 549150。
- C 只留下 3 个音轨文件，没有 `disc.gdi`。
- E 用 `verify_replace.py` 从产物 ISO 读回：`1END.EVX` 是 8,388,608 B、开头为替换标记，且同名条目只有 1 个（覆盖而非并存）；`CHNTEST.TXT` 也在。

## 「改文件」的边界

可以覆盖、可以新增、可以任意变长，但：路径必须与原盘 ISO 内路径一致（否则变成新增，原文件仍占空间）；DCP **不能删除文件**；xdelta 要求源盘文件精确匹配；CDDA 音轨不能改；UDP 是整盘重建、所有文件 LBA 都会变，因此**不能与 `tools/write_dc_disc.py` 的固定 LBA 原地写回混用**。容量口径是重建后紧凑 ISO 内容（本盘真实文件仅 209.5 MiB，上限 984.7 MiB），详见报告第 5.1 节。

## ISO9660 解析注意

`verify_replace.py` 里有两个 GD-ROM 特有的映射细节：目录项的 `extent` 字段是**绝对 FAD/LBA**（本盘 root extent = 45020），不是相对卷起点的逻辑块号，只有 PVD 位置（块 16 → FAD 45016）才需要 `+ 45000`；GDI 数据轨是 MODE1/2352，物理扇区前 16 字节为扇区头，ISO 用户数据在 `[16:2064]`，且要按 `disc.gdi` 把 FAD 映射到 track03 / track05。

## 源码依据

`GDromBuilder.cs`：`GD_START_LBA = 45000`、`GD_END_LBA = 549150`、`_builder.EndSector = GD_END_LBA`、`TruncateData = false`。

`CDBuilder.cs`：

```csharp
long desiredLength = (EndSector - LBAoffset) * SectorSize;
if (totalLength < desiredLength) totalLength = desiredLength;   // 补零填满
else throw new Exception("Disc is too big, exceeds the desired end sector.");
```

即「不足填到标准容量，超出直接拒绝」。
