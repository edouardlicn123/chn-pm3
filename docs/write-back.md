# 回写工具与镜像大小约束

日期：2026-11-30

## 1. 结论先说

| 问题 | 答案 |
|---|---|
| 有工具能把更新内容写回镜像吗？ | 有。三类可用：**本项目自研 `tools/write_dc_disc.py`**（同尺寸 CUE/BIN 扇区级写回）、**GDIbuilder `-rebuild`**（GDI 文件级替换/新增并重建数据轨）、**Universal Dreamcast Patcher 的 `.dcp`**（文件级补丁，应用时重建镜像）。 |
| 镜像可以和原版大小不一致吗？ | **可以**，但不能靠“原地多写几个扇区”实现，必须重建 ISO9660 目录/路径表/GDI TOC，让 LBA 和文件大小重新对齐。GDIbuilder 和 UDP 都支持。模拟器对尺寸不敏感；刻录真实 GD-R 时还要受 GD-ROM 约 1.2 GB 容量和高密度区布局限制。 |
| 本项目推荐哪条路？ | 文本和字库都尽量做到**不超过原文件 extent**，用 `write_dc_disc.py` 同尺寸写回；只有确实需要新增文件或扩容时才转 GDI 走 GDIbuilder/UDP 重建。发布只提供 `.dcp`/脚本，不发布整镜像。 |

## 2. 本项目的 CUE/BIN 为什么需要专门工具

`reference/dc-game/` 是 Redump 风格 CUE/BIN，5 轨：

```
Track 1  MODE1/2352   450 扇区
Track 2  AUDIO        942 扇区
Track 3  MODE1/2352   356,764 扇区   LBA 45000 起
Track 4  AUDIO        792 扇区       LBA 401764 起
Track 5  MODE1/2352   146,594 扇区   LBA 402556 起
```

关键细节：

- 每个扇区是 **2352 字节**，前 16 字节是扇区头（地址 + mode），ISO 用户数据只有随后的 **2048 字节**；写错偏移会破坏扇区头。
- Track03 与 Track05 属于**同一个 ISO9660 卷**，文件 LBA 是全局编址；`data/file_manifest.csv` 已记录 1041 个文件的 `size` 和 `lba`，全部 extent 校验在范围内。
- 简单覆盖整段文件会踩到相邻文件和目录表；所以写回必须严格限制在原 extent 内，或做完整重建。

## 3. `tools/write_dc_disc.py`：同尺寸写回

```bash
# 0. 自检（不碰真实镜像）
python3 tools/write_dc_disc.py selftest

# 1. 检查清单覆盖
python3 tools/write_dc_disc.py check \
  --disc reference/dc-game \
  --manifest data/file_manifest.csv

# 2. 把改好的文件按原目录结构放进 patches/
#    patches/EVX/2EVENT.EVX
#    patches/FONT/G32ZN1.GFT
#    ...

# 3. 预演（只打印计划）
python3 tools/write_dc_disc.py patch \
  --disc reference/dc-game \
  --manifest data/file_manifest.csv \
  --patches patches \
  --out out --dry-run

# 4. 实际写入（默认复制到 out/，原盘不动）
python3 tools/write_dc_disc.py patch \
  --disc reference/dc-game \
  --manifest data/file_manifest.csv \
  --patches patches \
  --out out

# 5. 确认后再可选原地写（危险，需 --out 指向原目录）
python3 tools/write_dc_disc.py patch ... --out reference/dc-game --inplace
```

规则：

- **新文件 ≤ 原 extent 大小**：接受；不足部分补 `0x00`。ISO 目录项仍记录原大小，游戏读到的尾部是零填充。`ABP_` 流以 `off=0` 结束，尾部零不影响解码。
- **新文件 > 原 extent 大小**：直接报错并给出溢出字节数。此时需要缩短内容，或走第 4 节重建。
- 只写 ISO 用户区，跳过 16 字节扇区头；写入后会按同一映射回读校验。
- 默认复制 5 个轨道文件（约 1.18 GB）到新目录再改；`--inplace` 才会改原盘。磁盘需预留约 1.2 GB。

## 4. `tools/pack_dc_evx.py`：EVX/ABP 重压缩

改写 `EVX0` 解压后的 `.bin` 后，用它压回 `.EVX`：

```bash
python3 tools/pack_dc_evx.py pack \
  reference/dc-game-extracted/EVX/2EVENT.EVX \
  work/2EVENT.EVX.bin \
  patches/EVX/2EVENT.EVX

# 验证全部 44 个 EVX 可无损往返
python3 tools/pack_dc_evx.py selftest reference/dc-game-extracted/EVX
```

实测 44/44 往返一致，且本编码器比原版略优（每个 EVX 小 68–788 字节），因此译文即使略长，通常仍能塞回原 extent。若中文码表导致文本膨胀超过原 compressed size，则必须重建或压缩措辞。

> 注意：本工具只负责 ABP 容器层压缩；`EVX0` 内部的指针表/控制码长度变化仍需文本结构解析器配合，不能把任意长的新字符串直接塞进旧槽位。

## 5. 变大 / 新增文件：重建路线

### 5.1 GDIbuilder（参考项目自带的 `buildgdi.exe`）

上游工具：`tools/upstream/prism_dc_cn/tools/buildgdi.exe`（v2.1.1，Windows x64；本环境无 wine/dotnet，未在本机运行）。它支持：

```bash
# 从 GDI 提取数据区文件（也支持 -cue 提取）
buildgdi.exe -gdi disc.gdi -extract -output extract_dir -ip IP.BIN

# 重建：以原 GDI 为基础，data_dir 中同名文件替换、新文件追加
buildgdi.exe -rebuild -gdi disc.gdi -data data_dir -output out_dir \
             [-ip IP.BIN] [-cdda track04.raw] [-date "2001-06-16 00:00:00"]
```

`-rebuild` 会用 `ImportReader` 读原盘，再用 `ImportFolder(data, "", true)` 覆盖/追加，最后重新生成高密度数据轨和 `disc.gdi`，**文件大小可以变化**。`-truncate` 可关闭按 GD-ROM 标准填充；`-iso` 输出 2048 字节扇区而非 2352。

补充：`prism_dc_cn` 实际用的是 build mode（`buildgdi.exe -gdi 目标.gdi -data data_dir -ip IP.BIN -output out_dir`），把源 GDI 复制成目标 GDI 当模板，再按 data_dir 重建数据轨；效果与 `-rebuild` 接近，但命令参数不同。

限制：输入必须是 **GDI**，不能是 CUE。本项目镜像需先用 UDP 转成 GDI，或按已知 LBA 手写 GDI 描述文件（track3=45000、track4=401764、track5=402556；track1/2 用 DAT 值）。

### 5.2 Universal Dreamcast Patcher（`.dcp`）

UDP 2.x 接受 GDI / CUE-BIN / CHD 源镜像，补丁是**文件级**的：

- 手动 DCP 就是一个 ZIP 改扩展名，根目录放被修改或新增的文件，保持原目录结构；可选 `bootsector/IP.BIN`。
- 应用时提取源盘 → 应用文件变更 → 重建数据轨，可输出 GDI/CUE-BIN/CHD。
- 因此**可以新增文件、改变文件大小、改变数据轨长度**；当前不支持通过 DCP 修改 CDDA 音轨。
- 发布补丁只给 `.dcp`，不给整镜像，符合合规要求。
- UDP 自身走的是**文件级补丁 + 重建数据轨**，既不是同尺寸整镜像字节差分（deSPIRIA 那种），也不是调用 GDIbuilder；2.x 已原生实现提取/重建/文件级 diff，可对单个文件用 xdelta，并保证输出确定性。

## 6. 大小不一致时要检查什么

1. **文件系统层**：ISO9660 目录记录里的 extent LBA 和 data length 必须随新布局更新；不能只改二进制。
2. **轨道布局**：Track05 的起始 LBA 会随 Track03 增长而右移，GDI TOC 必须同步。
3. **IP.BIN / TOC**：GDIbuilder 会按新轨长重写 TOC；若改了游戏名/区域/VGA 标志，用 UDP 的 IP.BIN 编辑器。
4. **容量**：模拟器通常不吃这一限制，但真实 GD-R 有容量上限；本盘数据轨按 2352 B/扇区计约 1.18 GB，其中大部分是补零 padding。**原地写回不能挪动文件，单文件受限于原 extent，因此这条路线余量很小，优先保持同尺寸**。若改用 UDP / GDIbuilder 整盘重建，padding 会被回收重排，真实内容仅约 209.5 MiB、可用余量约 775 MiB（见 [udp-size-investigation.md](udp-size-investigation.md) 第 5.1 节）；两种口径不要混用。
5. **启动文件位置**：标准 GD-ROM 要求主执行文件位于最后一个数据轨末尾；GDIbuilder 会处理，手写 ISO 时要留意。
6. **CDDA**：Track02/Track04 是音轨，本项目文本补丁不需要动；重建时原样保留即可。

## 7. 推荐工作流

```
提取 EVX → 翻译/改字库 → pack_dc_evx.py 压回 ABP_
        → write_dc_disc.py 同尺寸写回 CUE/BIN
        → Flycast 测试
        → 若需扩容：CUE→GDI → GDIbuilder -rebuild → 生成 .dcp → 验证可复现
```

当前阶段先用同尺寸路径，改动范围可控、无需重建整盘；扩容能力作为备用方案保留。

## 8. 其他汉化组实际用哪种

结合三个参考仓库的公开文档与脚本，结论如下：

| 项目 | 实际方式 | 证据 | 是否公开构建脚本 |
|---|---|---|---|
| `prism_dc_cn` | **GDIbuilder 重建路线**。`buildgdi.exe` 解包 GDI → 改 `SCRIPT.BIN`/`FONT.DAT` → 再调用 buildgdi 重建数据轨并更新 `.gdi` | `maker.py` 中 `c_maker_rule_extract` / `c_maker_rule_package` 的命令行；`tools/buildgdi.exe` 随仓库发布 | 是（完整 Python 流程） |
| `RentAHeroNo1-ChinesePatch-Dreamcast` | **发布者侧成品盘 / 数据轨替换**。只发 GDI，明确只有 `track03.bin` 被改动，音轨原样；不提供 CDI，也未公开构建链 | `INSTALL.md` 文件清单、`checksums.txt`（track03 唯一变化，三轨 GDI 布局固定） | 否（只有说明文档与校验值） |
| `deSPIRIA-ReWrite-CN` | **同尺寸整镜像字节差分补丁**。自研 `DSP43P1` 格式，要求源镜像与目标镜像等长；应用时复制源 CDI、按 offset 覆写字节段，并校验 SHA-256 | `tools/create_patch.py` 明确拒绝不同大小；`apply_patch.ps1` 的 `Copy-Item` + `SetLength(targetSize)` + 逐段写入 | 是（补丁生成/应用脚本） |

补充：

- Universal Dreamcast Patcher 的 `.dcp` 是**通用文件级补丁格式**，支持新增/改大小/重建数据轨；但在本项目调研的这三个汉化项目里**没有被使用**。它是比 deSPIRIA 自研 DSP 更通用、更适合公开发布的替代方案。
- `dreamcast-translation-kit` 因不支持压缩文本，与本项目无关，也没有采用上述写盘方式。
- Rent-A-Hero 的汉化组没有公开“怎么把改完的 track03 塞回 GDI”，所以无法断言是原地写扇区还是 GDIbuilder 重建后刚好填充到同样大小；从产物形态看属于“发布者侧整盘成品”，不是用户侧补丁工具。

**对本项目的启示**：同尺寸写回（本项目 `write_dc_disc.py`）对应 deSPIRIA 的保守路线与 Rent-A-Hero 的产物形态；GDIbuilder 重建对应 prism_dc_cn 的完整工具链路线。若要公开发布且希望支持变长文件，优先用 UDP `.dcp`，不要自研整盘差分格式。

## 9. 模拟器 vs 实际机器：哪种更好

先区分“实际机器”的两种用法：

| 场景 | 主要格式 | 说明 |
|---|---|---|
| 模拟器（Flycast 等） | `.gdi` / `.cue`+`.bin` / `.chd` / `.cdi` | Flycast 四种都能加载；`.chd` 只适合模拟器，不能给 ODE 或刻盘 |
| 实际机器 + ODE（GDEMU / MODE） | **`.gdi`** | ODE 原生吃 GDI + 轨道文件；CDI 不是主流 ODE 格式 |
| 实际机器 + 刻录 GD-R | **`.cdi`**（DiscJuggler） | 普通 CD-R 不能原样复制 GD-ROM 高密度区，必须转成 CDI 布局；转换会改 IP.BIN/FAD 常量 |

各方法横向对比：

| 方法 | 模拟器 | ODE 实际机 | 刻盘实际机 | 备注 |
|---|---|---|---|---|
| 同尺寸原地写回（CUE/BIN，本项目 `write_dc_disc.py`） | **最佳**：LBA/轨道大小不变，风险最低 | **好**：转成 GDI 后同样稳定 | **好**：再转 CDI，且同尺寸降低转换风险 | 开发测试首选 |
| GDIbuilder 重建（GDI，大小可变） | **很好**：TOC/IP.BIN 自动一致，Flycast 原生支持 | **很好**：GDI 正是 ODE 标准 | 一般：还需 GDI→CDI 转换并校验 FAD/容量 | prism_dc_cn 路线 |
| UDP `.dcp` 应用 | **很好**：可输出 GDI / CUE-BIN / CHD | **好**：指定输出 GDI 即可 | 一般：输出 GDI 后仍需转 CDI | 最适合公开发布 |
| deSPIRIA 式同尺寸 CDI 差分 | 可用：Flycast 支持 CDI，但 CDI 本身已是转换布局 | 不推荐：ODE 通常要 GDI | **最佳**：CDI 就是烧录格式，同尺寸最稳 | 只面向刻盘群体时选它 |

结论：

1. **开发/测试**：同尺寸 CUE/BIN 写回 → Flycast，改动最小、最容易回滚。
2. **发布给模拟器玩家**：用 UDP `.dcp`，让玩家输出 GDI（也支持 CHD/CUE-BIN）。
3. **发布给 ODE 玩家**：给 GDI（由 GDIbuilder 或 DCP→GDI 生成），保持标准 track 命名与 LBA 布局。
4. **发布给刻盘玩家**：再额外产出 CDI，并优先保持同尺寸；必须校验转换后的 IP.BIN/FAD、容量和启动文件位置。
5. 如果只能做一套成品：**GDI + `.dcp`** 覆盖模拟器和 ODE 绝大多数用户；CDI 作为可选烧录版。

澄清：UDP 是 **PC 端工具**，不会在 Dreamcast 实体机上运行；上表说它“支持 ODE”是指它输出的 **GDI 能被 GDEMU/MODE 等 ODE 加载**。UDP 不输出 CDI，所以不能直接生成刻录盘镜像；刻盘仍需把 GDI 转 CDI 并校验 IP.BIN/FAD。

**UDP 输出 GDI 的方法**：可以，而且是原生支持。

- **应用补丁时**：Apply Patch 页面有一项 *Patched disc image format*，选 **GDI**；点 Apply Patch 后，输出文件夹里会生成 `<补丁名> [GDI]/` 子目录，里面是 `.gdi` + 若干 track 文件。
- **格式转换时**：Converter 页面可在 GDI / CUE-BIN / CHD 之间互转，同样能输出 GDI。
- 源镜像本身可以是 GDI、CUE-BIN 或 CHD；UDP 2.x 会重建数据轨并写出对应的 GDI 描述文件。
- 注意：它输出的是 TOSEC 风格 GDI；给 GDEMU/MODE 用之前，核对 track 文件命名与 `.gdi` 里的路径一致即可。

**输出大小是否与原盘一致？——已实测，结论要分格式看，见 [UDP 工具链实测报告](udp-size-investigation.md)。**

之前判断「不保证一致」偏保守。实跑 UDP 2.1.9（无头 CLI harness，源为本盘 Redump CUE/BIN）后发现，源码里 `GD_END_LBA = 549150` 是**固定常量**，且 `CDBuilder` 对 ISO 长度采取「不足则补零填满、超出则抛异常」。因此：

- **输出大小恒定，与补丁内容无关**：空补丁与「新增 100 MiB 文件」两次重建，全盘字节数**完全相同**（均为 1,187,976,384 B），末轨都终止在 LBA 549150；只是 T3/T5 分界与内部 padding 随内容重排。
- **输出 CUE/BIN 时与原盘严格同尺寸**：空补丁重建后总字节 1,189,034,784 B，与原盘**差 0 字节**。
- **输出 GDI 时比原盘 CUE/BIN 少 450 扇区**（1,058,400 B）：这是 GDI 不把音轨 pregap 计入 `.raw` 的**格式差异**，不是容量变化，两种格式的总字节本就不该直接比较。
- **文件变长不会撑大镜像**：UDP 是文件级重建，变长的只是盘内文件，镜像总大小仍填满到标准上限。这比同尺寸扇区写回更宽松。
- **替换已有文件实测生效**：把 `EVX/1END.EVX` 从 288 B 改成 8 MiB 并同时新增一个文件，`FILES_OVERWRITTEN=1 / FILES_ADDED=1`，从产物 ISO 读回确认内容已覆盖、同名条目唯一，全盘字节数与基线差 0。
- **超过标准容量会被拒绝**：新增 1 GiB 文件时 `SUCCESS=False`，报 `Disc image is too big for GD-ROM, can't build`，且不产出 `disc.gdi`。风险在构建期就暴露，不会流到玩家端。

UDP 所说的 *deterministic / byte-identical output* 是「相同源盘 + 相同补丁 → 相同输出」；本轮进一步证实它对所有不超容量的补丁都输出**同一尺寸**。若确实需要「小于标准」的裁剪版 GDI，UDP 给不了（它总是填满），要用 GDIbuilder `-truncate` 或 trimmed 工具；若需要**逐扇区**严格同尺寸的原地改写，仍用 `tools/write_dc_disc.py`。

**「只要不超容量就能改文件」成立，但有边界**（详见 [udp-size-investigation.md](udp-size-investigation.md) 第 5.1 节）：容量按**重建后紧凑 ISO 内容**算（本盘真实文件仅约 209.5 MiB，上限 984.7 MiB，UDP 回收约 774 MiB padding 后余量约 775 MiB），不是原盘轨道大小；补丁路径必须与原盘 ISO 内路径一致，否则变成新增、原文件仍占空间；DCP 不能删除文件、不能改 CDDA 音轨；UDP 整盘重建会改变所有文件 LBA，**不可与固定 LBA 的原地写回混用**。

## 10. 执行记录（2026-12-01）

- `selftest` OK；`check`：manifest 1041 文件，extent 全部在范围内。
- 补丁暂存：`work/patch-hant/`、`work/patch-hans/`（EVX/ 44 + FONT/ 10，按盘内目录结构摆放）。
- dry-run 54 文件全部 `新 ≤ 原 extent`，无溢出。
- 实际写回：`out/pm3-hant/`、`out/pm3-hans/`（完整 CUE + 5 轨，各 1.2 GB，原盘未动）。
- 独立校验 `work/verify_disc.py`（自写，按 manifest LBA 逐扇区读回 + 与补丁逐字节比对）：两版均 54/54 OK。
- 五轨尺寸与原盘完全一致（同尺寸路线达成）；未补丁文件随机抽 6 个零改动。
- 工具内置校验（写后回读）+ 独立校验（不同实现路径）双保险通过。
