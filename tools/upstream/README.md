# 参考项目工具（上游代码快照）

本目录保存从 GitHub 下载的现成汉化工具，供本项目参考与复用。**这些代码属于各自上游作者，授权见各子目录的 LICENSE / README；不要当作本项目自有代码修改后对外发布。**

可用 `bash tools/upstream/download.sh` 重新下载（已存在文件会跳过）。

| 目录 | 上游仓库 | 分支 | 授权 | 用途 |
|---|---|---|---|---|
| `prism_dc_cn/` | [BSoD123456/prism_dc_cn](https://github.com/BSoD123456/prism_dc_cn) | master | MIT（字体 OFL） | 完整字体工具链：13-bit 可扩展码表、TTF→24×24 位图渲染、同形沿用+空槽分配、GDI 重打包。本项目的槽位分配思路源于此。 |
| `RentAHeroNo1-ChinesePatch-Dreamcast/` | [FibrizoReturns/RentAHeroNo1-ChinesePatch-Dreamcast](https://github.com/FibrizoReturns/RentAHeroNo1-ChinesePatch-Dreamcast) | main | 见仓库 README | `docs/技术说明.md` 详述 3,292 字简中字库重建工艺（48px 渲染→墨迹包围盒→21 格缩放→24×24 居中→三级量化、墨量一致、同形沿用原码位、专字占空槽）。 |
| `deSPIRIA-ReWrite-CN/` | [zhaohuahua7-web/deSPIRIA-ReWrite-CN](https://github.com/zhaohuahua7-web/deSPIRIA-ReWrite-CN) | main | 见仓库 LICENSE | DSPatch 补丁制作/应用脚本，佐证 DC 中文字体与动态文本适配的可行性；无字体生成源码。 |
| `UniversalDreamcastPatcher/` | [DerekPascarella/UniversalDreamcastPatcher](https://github.com/DerekPascarella/UniversalDreamcastPatcher) | main (2.1.9) | 见仓库 LICENSE | UDP 完整源码；为验证 GDI 重建与镜像大小而克隆。其 `Core` 库被 `tools/udp-size-test/` 无头调用。 |
| `udp-release/` | 同上 release 2.1.9 | — | 见仓库 LICENSE | Linux x64 发布包（含自带 .NET 运行时），用于核对版本与发布形态；`.tar.gz` 可再下载，不入库。 |

## 关键文件索引

- `prism_dc_cn/charset.py` — 可扩展码表（`c_charset_extendable`），自动扩槽与缺字填充
- `prism_dc_cn/fonfile.py` — 位图字库读写，`repack_with()` 实现同形沿用 + 空槽分配
- `prism_dc_cn/fonmkr.py` — Pillow + TTF 渲染 24×24 1bit 字形
- `prism_dc_cn/maker.py` — 文本与字库同源生成的流程编排
- `prism_dc_cn/assets/ResourceHanRoundedCN-Regular.ttf` — OFL 开源繁中 TTF（缺字补绘备用字形源）
- `RentAHeroNo1-ChinesePatch-Dreamcast/docs/技术说明.md` — 字库重建工艺与排版经验
- `UniversalDreamcastPatcher/src/UniversalDreamcastPatcher.Core/Patching/PatchApplier.cs` — 文件级补丁应用与 GDI 重建入口
- `UniversalDreamcastPatcher/src/UniversalDreamcastPatcher.Core/DiscUtilsGD/DiscUtils.Iso9660/GDROM/GDromBuilder.cs` — `GD_START_LBA=45000` / `GD_END_LBA=549150` 固定容量
- `UniversalDreamcastPatcher/src/UniversalDreamcastPatcher.Core/DiscUtilsGD/DiscUtils.Iso9660/CDBuilder.cs` — 「不足补零填满、超出抛异常」的容量判定

实测结论与复现方法见 [docs/udp-size-investigation.md](../../docs/udp-size-investigation.md) 与 [tools/udp-size-test/README.md](../../tools/udp-size-test/README.md)。
