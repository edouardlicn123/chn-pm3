# DC 简繁汉字显示方案：现有汉化项目调研

> 背景：[font-coverage.md](font-coverage.md) 已证实 DC 原版 `FONT/*.GFT` 是纯 JIS X 0208 / CP932 日文字形集：XP 繁中 1,966 字缺 160 个高频字，简体覆盖率仅 64%。本文调研此前找到的 GitHub 汉化项目，看业界如何解决「日文字库显示中文」，并评估哪些做法能迁移到本作的 GFT。

## 1. 调研对象与结论速览

| 项目 | 中文显示方案 | 公开可复用程度 |
|---|---|---|
| `FibrizoReturns/RentAHeroNo1-ChinesePatch-Dreamcast` | 按原规格重建 3,292 字简体码表，逐字校对，**同形沿用原码位、简体专字占空槽**，无缺字不借槽 | 只有技术说明文档，无字形工具代码 |
| `BSoD123456/prism_dc_cn` | 13-bit 自定义槽位码表 + Pillow 渲染开源 TTF → 重打包 `FONT.DAT` | **完整工具链源码**（`charset.py` / `fonmkr.py` / `fonfile.py` / `maker.py`），可直接改造 |
| `zhaohuahua7-web/deSPIRIA-ReWrite-CN` | "中文字体与动态文本显示适配" | 仅补丁二进制与发布说明，无字体生成代码 |
| 传统 DC 汉化教程（CrystalTile + TBL） | 用 CrystalTile 打开位图字库，载入新 TBL 批量替换汉字区字形 | 手工流程，工具旧但思路通用 |

**最有价值的是 `prism_dc_cn`**：它的字库是 4bit/1bit、24×24 位图，与我们的 GFT 24×24 1bit 几乎同构；而且它解决了最关键的问题——**缺字时码位怎么分配**。

---

## 2. 方案 A：按原规格重建字库（Rent-A-Hero No.1）

来源：`docs/技术说明.md` 第 3 节「字库」。原文要点：

> 字库文件按原版规格重建，流程是：
> `48px 渲染单字 → 取墨迹包围盒 → 缩放到 21 格 → 24×24 居中 → 三级量化`
> 关键是"墨量与原版一致"：量化级别照抄原字库，避免中文看起来比日文更淡或更糊。
> 与日文同形的字沿用原码位，简体专有的字分配空槽；早期版本因槽位不够而"借近义字顶替"的那些字，后来按上述流程补绘进空槽后改回本字，已有码位一格未动，所以对白与界面文本不受影响。

可直接借鉴的三条工艺原则：

1. **同形沿用**：字形与日文一致的字（如「夢」「工場」「學級委員」）保持原码位不变，文本无需改动——这正是我们 GFT 里 91.9% 的繁中字可以直接显示的原因。
2. **专字占空槽**：缺字不硬塞进已有码位，而是找字库里的未用槽位补绘。已有码位一格不动，避免连锁改动。
3. **墨量匹配**：中文位图比日文更密，量化阈值必须照抄原字库，否则中文看起来更淡/更糊。我们 GFT 是 1bit，对应的是**笔画粗细阈值**要向原字形看齐。

排版经验也值得记：该作把单行从 20~21 格改到 **19 格 × 最多 3 行**，中文全角占两格，用「／」强制换行、【】标人名、＠标道具名。

**局限**（其技术说明第 4 节）：菜单「参数」页是**多边形几何文字**（每字一组顶点坐标），不是字库也不是贴图，无法用字库方案处理，本版未做。我们项目里若有标题画面/贴图字，同理需要单独处理。

---

## 3. 方案 B：可扩展码表 + TTF 自动渲染（prism_dc_cn）

这是唯一有完整源码的可复用方案，文件结构：

```
charset.py    码表：日文基础槽位 + GB2312 扩展 + 自动扩槽
fonfile.py    位图字库读写（shape=(bits,width,height,planes)）
fonmkr.py     Pillow 渲染 TTF → 位图字形 → 写回码位
maker.py      流程编排：解包 GDI → 改脚本 → 生成字库 → 重打包 GDI
assets/ResourceHanRoundedCN-Regular.ttf   （OFL 开源中文字体）
tools/buildgdi.exe                        （GDIbuilder，重建 GDI）
```

### 3.1 码表设计（`charset.py`）

游戏文本里存的是 **13-bit 槽位号**（`0x2000` 是控制位），不是 Shift-JIS/GBK 字节：

- `c_charset_jp`：基础字符（标点、假名、日文汉字）从 code 0 顺序排列；
- `c_charset_zh_gb2312`：GB2312 汉字（0xB0A1–0xD7F9）**追加到日文之后**；
- `c_charset_zh_ext._chk_extend()`：**遇到 GBK 扩展区字符自动分配新槽位**（`code = max(keys)+1`），无法编码的字用「？」填充并告警。

也就是说，它把「文本编码」和「字符字形」彻底解耦：文本里写 UTF-8 中文，构建时按码表转成槽位号；新字只要追加槽位 + 追加字形即可。

### 3.2 字库生成（`fonfile.py` / `fonmkr.py`）

- `font_src()` 解析原字库：`shape=(4,24,24,1)`；`font_hzk()` 解析参考字库：`shape=(1,24,24,1), rvsbyt=True`——**和我们的 H24 GFT 同为 24×24 1bit**。
- `make_font_ttf()`：Pillow 加载 TTF，`23px` 渲染到 `(24,24,1)`，`colorbw=4` 灰度量化，再叠描边/阴影（`DEF_PARTS`：center / shadow / outline，`dcolors=[15,5,10]`）。
- `repack_with(finfo, perms)` 是核心：**`perms` 是「新槽位 → 旧槽位」映射表，同形字沿用旧字形，剩余空槽放新绘字；空槽不够时追加到尾部并告警字体变大**。
- `compact_info('，')` 只提取**译文中实际用到的字符**，按需生成字库，避免全字库膨胀——这对槽位紧张的游戏很关键。

### 3.3 全流程（`maker.py` rules）

```
SCRIPT.BIN → 解包 → dialog.txt → 替换 dialog_zh.txt → 重编码 → SCRIPT.BIN@mod
                                   ↓（用到的字符集合 chrset）
FONT.DAT → font_src.dat → make_font_ttf(TTF, chrset) → font_mod.dat → FONT.DAT@mod
两者一起替换 → buildgdi.exe 重建 GDI
```

**这套"文本与字库同源生成"的做法正是我们需要的**：缺字表可以直接从译文用字自动生成，不用手工维护。

---

## 4. 迁移到本作 GFT 的适配分析

### 4.1 关键差异

| | prism_dc_cn | 我们的 PM2+PM3 DC |
|---|---|---|
| 文本编码 | 13-bit 自定义槽位，可自由扩展 | **Shift-JIS 双字节**，由引擎按 JIS 区点映射到字形 |
| 字形排列 | 按自定义码表顺序 | **按 JIS 区点顺序，无独立码表**（已渲染验证 glyph 0~4 = 仝亜唖娃阿） |
| 字库格式 | `FONT.DAT`，4bit/24×24 | `FONT/*.GFT`，1bit/24×24，`size = 16 + count×72` |
| 扩槽能力 | 直接追加槽位 | **追加字形易，让引擎寻址到新字形难**——需逆向 SJIS→GFT index 的映射函数 |

### 4.2 关键实证：XP 字形可直接取用，空闲槽位绰绰有余

我实抽了 XP 版 `K0CHIN`，结论比原预期乐观：

- **它是裸 GFT，未压缩**，不在 `ABP_` 块内（所以 `--type GFT` 解压提取会失败，需按索引偏移直接切片）。头部 `10 00 | 26 33 | 48 00 | 18 00 | 18 00` 即 count=13,095、glyph_bytes=72、24×24 1bit——与 DC `H24*.GFT` **完全同构**。
- 渲染 glyph 0/1/2 依次是「一 / 乙 / 丁」，正是 Big5 `0xA440 / 0xA441 / 0xA442`。精确公式是**字形索引 = Big5 汉字（trail byte 0x40–0xFD，从 0xA440 起）的密集序号**（「一」=0、「夢」=3396、「妳」=828）。注意 trail=0xFE 的字（全/呵/哪/殺/類…）不在字体收字范围内——把 0xFE 计入会导致索引错位。详见 [slot-allocation.md](slot-allocation.md)。
- 三档字号：`K0`=24×24、`K1`=22×22、`K2`=32×32，各 13,095 字。DC 的 `H24/M24/M22/G32` 与之可一一对上。

**决定性数字**：DC 汉字槽位 6,682 个，译文只用 1,966 字（1,806 在库 + 160 缺失），**译文用不到的槽位有 4,876 个**。160 个缺字仅占空闲槽位的 **3.28%**；简体场景粗估缺约 897 字，也远小于 4,876。

由此得到一条**不需要改引擎**的路径——它是 Rent-A-Hero「专字占空槽」的精确工程版：

```
1. 选一个译文中不出现的 JIS 汉字（如「亜」，SJIS 0x8141），记其槽位为空闲
2. 从 XP K0CHIN 按 Big5 密集索引取出「妳」的字形（glyph 828）
3. 把该字形写进 DC GFT 的 0x8141 对应槽位
4. 译文里「妳」就编码为 0x8141
5. DC 引擎按原逻辑用 0x8141 索引 → 显示「妳」
```

引擎、文本解析器、指针表**全部不动**，只改字形位图与译文编码。约束：只借汉字槽位（假名区要留给名字输入）；必须全局校验被借字符在最终译文中 0 出现。

### 4.3 路径清单（成本从低到高）

1. **字形重排 + 槽位重编码（首推）**：如上，复用 4,876 个空闲槽位；繁中字形源用 XP `K0CHIN`，简体字形源用 OFL TTF + Pillow 渲染（prism 现成代码）。无缺字、不改引擎。
2. **JIS 兼容措辞（零成本，过渡）**：写作时避开缺字，如「說」→「説」、「嗎」→句末改用「呢/吧」。中文味打折，但翻译可先跑起来。
3. **同形沿用 + 原样字形**：91.9% 繁中字本就在库，保持不动；仅在重排方案中替换被借用槽位的字形。
4. **TTF 重渲染 + 码表重定向（备胎）**：若要彻底换成自定义文本编码，照 prism 做，但需逆向字形索引函数。有了路径 1 后一般不必。
5. **借近义字顶替（不推荐）**：Rent-A-Hero 早期用过，后来已全部补绘改回本字。

### 4.4 推荐顺序

```
先做 2（JIS 兼容措辞）让翻译主线不受阻
并行做 1（字形重排 + 槽位重编码）
   ├─ 繁中字形源：XP K0CHIN（Big5 索引已实证）
   ├─ 简体字形源：OFL TTF + Pillow（复用 prism fonmkr.py）
   └─ 槽位分配表：从译文用字自动生成，校验零冲突
回填时按分配表编码，引擎零改动
```

---

## 5. 可复用代码入口

`prism_dc_cn` 仓库（`https://github.com/BSoD123456/prism_dc_cn`，默认分支 `master`，MIT；`trans/dialog_zh.txt` 为 CC0，TTF 为 OFL）：

- `fonfile.py:112-132` — `font_src()` / `font_hzk()`，位图字库解析模板
- `fonfile.py:77-110` — `_repack_with()`，**同形沿用 + 空槽分配的实现**
- `fonmkr.py:113-165` — 1bit / 灰度 TTF 渲染器
- `fonmkr.py:194-315` — `c_font_maker`，描边/阴影与位图打包
- `fonmkr.py:317-349` — `encode_hzk()` / `make_font_ttf()` 入口
- `charset.py:135-197` — `c_charset_extendable`，自动扩槽与缺字填充
- `maker.py:453-467, 540-566` — 文本与字库同源生成的流程编排

`Rent-A-Hero` 仓库：`docs/技术说明.md` 第 2、3、4 节（排版与字库工艺、几何文字局限）。

`deSPIRIA` 仓库：`README.md` build43 条目确认「中文字体与动态文本显示适配」，但无字体工具源码，只能作为"可行性已验证"的旁证。

### XP `K*CHIN` 的正确提取方式

这些 GFT 是**裸数据**，不在 `ABP_` 块内，所以 `extract_pm3xp_fpa.py --type GFT` 会全部失败。按 FPA 索引偏移直接切片即可：

```python
import struct, sys
sys.path.insert(0, 'tools')
from extract_dc_evx import decompress

p = 'reference/pm3winxp-extracted/Pm3w/PM3SYS0.FPA'
d = open(p, 'rb').read()
base = struct.unpack_from('<I', d, 8)[0]
idx = decompress(d[0x10:], data_start=0x18,
                 expected=struct.unpack_from('<I', d, 0x14)[0])
ents = []
for i in range(0, len(idx), 15):
    e = idx[i:i+15]
    if len(e) < 15 or not any(e[:11]):
        continue
    ents.append((e[:8].rstrip(b' ').decode('ascii'),
                 e[8:11].decode('ascii'),
                 struct.unpack_from('<I', e, 11)[0]))
gfts = [(n, base + o) for n, t, o in ents if t == 'GFT']
for j, (name, a) in enumerate(gfts):
    cnt = struct.unpack_from('<H', d, a + 2)[0] + 1
    gb = struct.unpack_from('<H', d, a + 4)[0]
    end = gfts[j + 1][1] if j + 1 < len(gfts) else a + 16 + cnt * gb
    open(f'reference/pm3xp-gft/{name}.GFT', 'wb').write(d[a:end])
```

---

## 6. 结论

业界成熟做法不是「找一套现成中文字库塞进去」，而是**按原字库的位图规格、量化级别和码位规则重绘中文，并让文本编码与字形槽位保持一致**。`prism_dc_cn` 证明了 24×24 位图字库 + TTF 自动渲染 + 可扩展码表这条路在 DC 上完全可行；`Rent-A-Hero` 证明了「同形沿用、专字占空槽、墨量一致」能做出无缺字的 3,292 字简中字库。

本作 GFT 虽按 JIS 区点硬编码、无独立码表，但实测有 4,876 个译文用不到的汉字槽位，而 XP 繁中 `K0CHIN` 是可直接取用的 24×24 1bit 字形源（Big5 索引已验证）。因此**简繁显示都不需要改引擎**：走「字形重排 + 槽位重编码」即可，工作量主要在槽位分配表的自动生成与全局冲突校验，而非底层逆向。
