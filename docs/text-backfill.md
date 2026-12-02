# EVX 文本回填：变长替换 + 重压缩

> 日期：2026-12-01。工具：`tools/patch_evx_text.py`（可重复运行）。
> 前置：`docs/translation-matching.md`（译文）、`docs/slot-allocation.md`（槽位分配与字形写入）。

## 1. 结论先说

| 问题 | 答案 |
|---|---|
| EVX0 能变长替换文本吗？ | **能**。格式是扁平 NUL 分隔段表，无指针表；XP 官方繁中版本身就是同格式变长替换的实证。 |
| 换长度后要改什么？ | 只有两个头字段：`+4 u32 = 解压总长-8`、`+8 u32 = 0x100000+字节码入口偏移`（平移 delta）。 |
| 字节码里有数据指针吗？ | 没有。DC/XP 双版本对照：字节码内 0x0c 记录与文本长度无关；扫描全部 u32 无指向文件内的指针。 |
| 压缩后放得回原 extent 吗？ | **全部 44 个文件 FIT**（本编码器压缩率略优于原版，中文文本反而更短）。 |

## 2. EVX0 结构（实证）

```
偏移   内容
0x00   'EVX0'
0x04   u32  = 解压总长 - 8
0x08   u32  = 0x100000 + 字节码区入口偏移（landmark）
0x0C   4×00
0x10   扁平段表：字符串（NUL 结尾）与二进制事件记录混排，
       尾部为字节码区（+8 字段指向其中某条指令）
```

关键实证（脚本见本文末尾复现节）：

1. **f8 是内容锚点**：DC 与 XP 的 f8 位置不同但指向内容相同的字节码；
   段序号不同（EN 系列差 8-40 段），说明它是按内容定位的入口指针。
2. **可译单元全部在 f8 之前**（44 个文件逐一验证）；
   导出器曾把头部 16 字节误收为垃圾单元（garbled/skip，zh 恒空，回填时跳过）。
3. **XP 侧字节码与 DC 不同**（公共后缀多数 0-2 字节），不能照抄 XP 的
   布局，只能复用其"变长可行"的结论。DC 字节码保持原样不动。

## 3. SJIS 编码映射（`SjisEncoder`）

| 字符类型 | 编码 | 字库分册 |
|---|---|---|
| 汉字 keep/borrow | 分配表 sjis_code | ZN1/ZN2（keep 沿用原字形，borrow 用写入的思源黑 Medium 字形） |
| JIS 记号/假名/全角数字（lead 0x81-0x84） | cp932 码 | **ZNN**：槽位 = (JIS区-1)×94+(列-1)，8区截断到32列 |
| NEC 记号（0x8740-0x879C） | cp932 码 | **ZNG**：块内密集序号（92 槽） |
| ASCII / `\x1b` / `\n` 等 | 原样单字节 | HAN / 引擎控制码 |

ZNN/ZNG 映射经**全表字形比对实证**（690 槽中 167 个空白=JIS 未分配位，
非空槽与 523 个可解码记号一一对应；31 种译文用记号全部落在非空字形上，
唯一"空白"是全角空格本身）。详见 `work/fontcmp/znn_formula.png`、
`ZNG_sheet.png`、`ZNN_sheet.png`。

## 4. 回填流程（每文件）

1. 解压参考 EVX → 按 16 字节头 + 载荷分段；
2. DB 单元（byte_offset-16 → 段号），校验段内容 == raw_hex；
3. `status=matched 且 zh 非空` → 编码替换（其余段原样保留）；
4. 重建载荷 → 重写 f4/f8 → 校验：
   段数不变、未替换段逐字节一致、f8 锚点内容指纹平移验证、
   替换段按映射表解码回读 == 译文；
5. `pack_dc_evx.pack_evx` 重压缩 → `patches/EVX-{hant,hans}/`。

## 5. 实测结果（2026-12-01）

| 版本 | 替换段数* | 解压字节 | 压缩后 | extent 校验 |
|---|---:|---:|---:|---|
| 繁体 zh_hant | 5,351 | 396,436→368,036 | 369,072→354,576 | **44/44 FIT** |
| 简体 zh_hans | 5,351 | 同量级 | →353,360 | **44/44 FIT** |

*替换数 = matched 且 zh 非空的单元；garbled_ja 60、no_source_file 44、
skip_non_cjk 2,323 保留日文/原样（实机不显示或非文本）。

产物：

- `patches/EVX-hant/*.EVX`、`patches/EVX-hans/*.EVX`（各 44 个）
- `patches/FONT/*.GFT`（508 借字字形，繁简共用）
- 样张 `work/fontcmp/ingame_mock.png`（真实字库渲染的游戏效果）

## 6. 复现

```bash
# 繁体
python3 tools/patch_evx_text.py --version hant --out-dir patches/EVX-hant
# 简体
python3 tools/patch_evx_text.py --version hans --out-dir patches/EVX-hans
# 单文件试跑
python3 tools/patch_evx_text.py --version hant --only 2EVENT --dry-run
```

依赖：`data/text/slot_allocation.csv`（与译文字符集一致；译文改动后需先
重跑分配表 + `write_gft_glyphs.py` 再回填）、`reference/dc-text/*.EVX.bin`。

## 7. 下一步

1. `write_dc_disc.py` 把 `patches/EVX-<version>/` 与 `patches/FONT/`
   同尺寸写回镜像（或生成 `.dcp`）；
2. Flycast 实测截图：菜单/对话/数值屏/名字输入，重点核对
   借字显示、全角标点、`%frstname` 宏、`\x1b` 菜单高亮；
3. 若实机对 f8 锚点有额外校验（理论风险已排除），回退方案是
   只换字体不改文本长度的等长填充模式。
