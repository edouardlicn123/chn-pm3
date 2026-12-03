# tools/pm2

PM2（Dreamcast《美少女夢工场 2》，WinCE / SH-4）的只读探针与文本提取工具。

本目录是 **PM2 专属**目录。工具只读取 `reference/` 与 `data/file_manifest.csv`，默认不写
`patches/`、`out/pm3-*`、`data/text/pm_text.sqlite3` 或任何 PM3 文件。需要落盘时，输出路径由
调用者显式指定；建议使用 PM2 独立文件：

- 文本：`data/text/pm2_text.sqlite3` / `data/text/pm2_text.jsonl`
- 统计：`data/text/pm2_string_stats.json`
- 字模/图片：`out/pm2-*` 或 `/tmp/pm2-*`

推荐的 Python：

```bash
PY=/home/edo/.workbuddy/binaries/python/versions/3.13.12/bin/python3
```

所有脚本都可从项目根目录直接运行；默认路径由 `pm2_common.py` 自己的位置推导，不依赖当前
工作目录。脚本只依赖标准库（BMP 读取与 PNG 导出均为内置实现，不需要 Pillow）。

---

## 1. 快速自检

```bash
cd "$(git rev-parse --show-toplevel)"   # 仓库根
PY=/home/edo/.workbuddy/binaries/python/versions/3.13.12/bin/python3

# P0-6：字符表 A/B
$PY tools/pm2/pm2_charset.py check

# P0-7：只加载 pm2font.bmp / pm2font3.bmp
$PY tools/pm2/probe_pm2_refs.py --check

# P0-8：字符串统计
$PY tools/pm2/extract_pm2_strings.py --sweep

# P0-9：占位符/控制字节/资源路径清单
$PY tools/pm2/inventory_pm2_controls.py --check

# Phase 2 准备：DOS ↔ PM2 内容对齐候选（只读，不翻译）
$PY tools/pm2/align_pm2_text.py --show 10

# Phase 2 准备：翻译工作清单（不翻译，不写库）
$PY tools/pm2/build_pm2_worklist.py

# 字库图集（默认直接从 CUE/BIN 读取两个 BMP）
$PY tools/pm2/inspect_pm2_fonts.py

# Phase 3：借用码位分配表（终态规划视图）
$PY tools/pm2/build_pm2_slot_allocation.py --assume-todo-translated --dry-run

# Phase 3：字模渲染（需要 Pillow，用系统 python3）
python3 tools/pm2/render_pm2_glyphs.py --dry-run

# Phase 4：译文回填（先 dry-run，再实写）
$PY tools/pm2/patch_pm2_strings.py --dry-run

# 回归测试
$PY -m unittest discover -s tools/pm2/tests -v
```

预期关键数字：

| 项目 | 预期 |
|---|---:|
| 表 A / 表 B 有效字符数 | 1,834 / 1,834 |
| A、B 序列关系 | 逐字相同 |
| 表 A 块 | 28×64 + 1×42 |
| 表 B 块 | 43×42 + 1×28 |
| 表 A 图集 | `PM2FONT.BMP` 1024×512，16×16，64 列 |
| 表 B 图集 | `PM2FONT3.BMP` 1024×1024，20×20，42 列 |
| 字符串候选（minlen=4） | 8,682 条 / 353,060 B |
| 成功解码 | 8,680 条 / 353,046 B（2 条二进制误判） |
| 不同字符 | 1,935 = 1,834 表内 + 101 表外 |
| 起点 4 字节对齐 | 8,674 / 8,682（99.91%） |
| 占位符总数 | 2,534（其中 `%s` 2,444） |
| 翻译工作清单 | 7,430 行 = 7,352 `todo` + 78 `keep` |
| DOS↔PM2 对齐候选 | 82 / 7,352（1.12%） |
| 字体名引用 | EXE 内 `pm2font.bmp`、`pm2font3.bmp` 各 1 处；`pm2font1/2.bmp` 0 处 |
| 借用码位（终态视图） | 317 个待借字 / 1,776 个可释放原字；**现状可释放 = 0** |
| 字模墨量（渲后 vs 原图集） | PM2FONT 117.27 / 117.43；PM2FONT3 112.15 / 112.10 |
| 回填（724 条已译） | 692 写入（226 短扩）/ 32 超长；输出 EXE **1,652,736 B 与原版一致** |

---

## 2. 工具说明

### 2.1 `pm2_common.py`

共享库，不放 CLI：

- PE32 解析：段表、ImageBase、entry、`VA ↔ RVA ↔ 文件偏移`。
- 字符表 A/B：NULL 结尾块指针数组、块内 NUL 结尾 2 字节 SJIS、线性扫描语义、格位坐标。
- SJIS 规则：lead `0x81–0x9F` / `0xE0–0xEF`，trail `0x40–0x7E` / `0x80–0xFC`；ASCII 与
  半角假名单字节。
- 字符串提取：NUL 分隔、严格合法 SJIS、控制字节排除、占位符识别。
- BMP：4bpp BI_RGB、调色板、4bpp 行填充、上下翻转；PNG 导出。
- 盘上文件读取：通过 `data/file_manifest.csv` + `tools/extract_dc_disc.py` 的 `Disc` 按 LBA
  读取，不修改共享提取工具。

### 2.2 `pm2_charset.py`

```bash
$PY tools/pm2/pm2_charset.py summary
$PY tools/pm2/pm2_charset.py check
$PY tools/pm2/pm2_charset.py list --table A --limit 20
$PY tools/pm2/pm2_charset.py lookup 前 戻 る
$PY tools/pm2/pm2_charset.py export --format csv -o /tmp/pm2_charset.csv
$PY tools/pm2/pm2_charset.py export --format json --table B -o /tmp/pm2_charset_b.json
```

`check` 断言：SH-4、ImageBase、entry、`.data` 文件后备范围、表 A/B 指针数组与终止符、
1,834 项、块大小、无重复、组成分类、A==B、首块「前に戻る…」、末项坐标。
`export` 的列包含 `table/index/block/column/char/codepoint/sjis/a_x/a_y/b_x/b_y`。

### 2.3 `extract_pm2_strings.py`

```bash
# 只打印统计
$PY tools/pm2/extract_pm2_strings.py

# 固化 P0-8 统计 / 导出 JSONL
$PY tools/pm2/extract_pm2_strings.py \
  --stats-json data/text/pm2_string_stats.json \
  --jsonl data/text/pm2_text.jsonl

# 写入 PM2 独立 SQLite（推荐独立库，避免碰 PM3）
$PY tools/pm2/extract_pm2_strings.py \
  --sqlite data/text/pm2_text.sqlite3 --table pm2_units --replace

# 同时看 minlen=3/4/5
$PY tools/pm2/extract_pm2_strings.py --sweep
```

默认规则（P0-8 暂定口径）：

1. `.data` 文件后备区 raw `0xE3000–0x145A00`；
2. 按 NUL 切分；
3. 保留长度 ≥ 4 的段；
4. 段内字节必须构成完整、无控制字节的 SJIS（ASCII 与半角假名允许）；
5. 用严格 `shift_jis` 解码；解码失败的段仍计入“候选/字节”，但不计字符。

JSONL 字段：`seq/raw_offset/raw_offset_hex/raw_len/end_offset/sjis_hex/text/decode_ok/
decode_error/start_aligned/placeholders`。

SQLite `pm2_units` 字段：

```sql
seq INTEGER PRIMARY KEY,
raw_offset INTEGER, raw_len INTEGER, end_offset INTEGER,
sjis_hex TEXT, text TEXT, decode_ok INTEGER, start_aligned INTEGER,
placeholders TEXT,          -- JSON array
zh_hant TEXT, zh_hans TEXT, -- 留给后续翻译
status TEXT DEFAULT 'todo'
```

工具不会修改目标库里 PM3 的表；`--replace` 也只删除目标 `--table` 的行。

### 2.4 `inspect_pm2_fonts.py`

```bash
# 默认：从 reference/dc-game 的 CUE/BIN 按 manifest 读两张 BMP
$PY tools/pm2/inspect_pm2_fonts.py

# 已解包的 BMP
$PY tools/pm2/inspect_pm2_fonts.py --font-dir /tmp/pm2pat/PATTERN

# 导出整张图集 / 单个字的 A、B 两套字形（PNG，可放大）
$PY tools/pm2/inspect_pm2_fonts.py \
  --export-atlas /tmp/pm2fonts --export-chars 前戻 --glyph-dir /tmp/pm2glyphs

# JSON 报告
$PY tools/pm2/inspect_pm2_fonts.py --json-out /tmp/pm2_fonts.json
```

校验内容：尺寸、4bpp、BI_RGB、调色板灰度、格尺寸、列数、已用行、末块字符数、右侧/底部
未用区域、表项是否落在图集内、空白字形。

实测补充：`PM2FONT.BMP` 声明 16 个调色板项（16 个不同灰度）；`PM2FONT3.BMP` 声明
15 个调色板项（其中索引 1–5 都是白色，实际使用 11 个不同灰度），像素不使用缺失索引
15。工具接受 15/16 项并如实报告；这不影响 20×20 格位映射。两表唯一的空白字形都是
`U+3000`（全角空格）。

### 2.5 `probe_pm2_refs.py`

```bash
# 字体引用（EXE + reference/dc-game-extracted 全树）
$PY tools/pm2/probe_pm2_refs.py --mode fonts --check

# 可选：扫描 manifest 里全部 1,041 个文件的“内容”（较慢，默认关闭）
$PY tools/pm2/probe_pm2_refs.py --mode fonts --scan-disc --check

# 可选：额外扫描原始 Track 1–5 字节（会命中 ISO 目录记录里的文件名字段）
$PY tools/pm2/probe_pm2_refs.py --mode fonts --scan-disc-raw

# 字符表指针数组/块体/绝对引用
$PY tools/pm2/probe_pm2_refs.py --mode tables

# 字符串绝对指针取证（多 delta、连续 u32 槽位）
$PY tools/pm2/probe_pm2_refs.py --mode strings --min-run 4
```

`fonts` 用 ASCII 与 UTF-16LE 两种编码查找 `pm2font*.bmp`；`--check` 断言 EXE 内只有
`pm2font.bmp` / `pm2font3.bmp` 各一处，`pm2font1/2.bmp` 零处。`--scan-disc` 扫描的是
manifest 中 1,041 个文件的内容，不把 ISO 目录项里的文件名字段当作“程序引用”；
`--scan-disc-raw` 才扫描原始轨道字节，因此会看到 BMP 自己的目录名。

`tables` 输出指针数组 raw/VA、NULL 终止位置、块体范围、每个块指针槽校验结果，以及
指向表基址的绝对引用位置（两张表各有一处 `.text` 字面量，与反汇编的查找函数吻合）。

`strings` 对候选串起点做多 delta 的 u32 连续槽扫描。注意：会看到资源路径表、菜单词表、
字符表自身的指针数组；这些是**局部辅助表**，不是覆盖全部 8,682 条对话串的全局引用表。
这正是 P0-1 “未找到全局字符串绝对指针表”的取证输出。

### 2.6 `verify_pm2_capacity.py`

```bash
# 纯文本 / 直接字符串
$PY tools/pm2/verify_pm2_capacity.py --text translation.txt
$PY tools/pm2/verify_pm2_capacity.py --chars "公主" --keep-chars "樣"

# JSONL
$PY tools/pm2/verify_pm2_capacity.py --jsonl trans.jsonl \
  --field zh_hant --field zh_hans

# PM2 SQLite（只读打开，不会写库）
$PY tools/pm2/verify_pm2_capacity.py \
  --sqlite data/text/pm2_text.sqlite3 \
  --sqlite-table pm2_translation \
  --sqlite-column zh_hant \
  --keep-text still_japanese.txt \
  --list-missing --json-out /tmp/pm2_capacity.json
```

口径：

- `required_table_chars` = 译文用字 ∪ 仍需保留的原字，去掉 ASCII、半角假名、控制/空白；
- `required_han` / `required_non_han` 分别对应 P0-10 的 `N_zh` 与其余占表字符；
- `already_in_charset`：已经存在于 1,834 项表中的字；
- `outside_charset`：表外字，需要借用码位或扩表；
- `headroom = 1834 - required_table_chars`；
- `PASS` 要求 `headroom >= 0`；退出码 0=PASS，1=FAIL，2=输入错误。

`--include-ascii` / `--include-halfwidth` 可把单字节字符也计入表容量（默认不计，因为游戏
走单字节渲染分支）。`U+3000` 是全角空格，默认计入表容量。

### 2.7 `inventory_pm2_controls.py`

```bash
$PY tools/pm2/inventory_pm2_controls.py --check
$PY tools/pm2/inventory_pm2_controls.py \
  --json-out data/text/pm2_controls.json \
  --csv-out data/text/pm2_unit_classes.csv
```

P0-9 产物：

- 2,534 个 printf 占位符（`%s` 2,444、`%4d` 43、`%02d` 16…），**没有** `%name` 脚本宏；
- 解码单元不含 C0/DEL 控制字节（P0-8 严格过滤保证）；
- 原始 `.data` 另有 4,847 条带控制字节的 NUL 段；它们不是翻译单元，报告给出字节分布；
- 单元分类：`japanese_text` 7,407、`resource_path` 1,230、`placeholder` 23、`ascii_label` 20、`binary_fp` 2。

已生成摘要：`data/text/pm2_controls_summary.json`（5 KB，不含 8,682 条明细）。

### 2.8 `align_pm2_text.py`

```bash
$PY tools/pm2/align_pm2_text.py --show 10
$PY tools/pm2/align_pm2_text.py --min-score 0.65 --min-shared 5 \
  --out data/text/pm2_align.jsonl --stats-json data/text/pm2_align_stats.json
```

Phase 2 的**候选**工具，不做翻译、不写数据库。用汉字 bigram 倒排索引 + 集合/长度/占位符
评分，对 PM2 日文与 DOS 繁中做一对一贪心分配。实测清干净后仅 82/7,352（1.12%）候选，
高置信 4 条；这验证了“DC 版与 DOS 版 PM2 不是同版脚本”，DOS 只能作术语参考，不能整段
套用。输出字段含 `score`、`shared_hanzi`、`confidence`、`method`、`status`。

### 2.9 `build_pm2_worklist.py`

```bash
$PY tools/pm2/build_pm2_worklist.py
$PY tools/pm2/build_pm2_worklist.py \
  --csv-out data/text/pm2_worklist.csv \
  --jsonl-out data/text/pm2_worklist.jsonl
```

Phase 2 的交接清单，不做翻译、不调用模型、不写数据库。只收 `japanese_text` 与
`placeholder` 两类；`resource_path` / `ascii_label` / `binary_fp` 不进入清单。

实测 7,430 行：

- 7,352 行 `status=todo`（含汉字/假名，待翻译）；
- 78 行 `status=keep`（23 条纯占位符 + 55 条全角 HP/MP/AB 等无假名标签，保留原样，
  其中占位符行需核对 token 顺序）；
- 82 行附带 DOS 候选，覆盖率按 `todo` 行计为 1.12%；
- `zh_hant` / `zh_hans` 保持空列，等待确定语言变体后填写。

CSV 使用 UTF-8-SIG，便于电子表格直接打开；JSONL 便于脚本消费。

---

### 2.10 `build_pm2_slot_allocation.py`

```bash
# 现状盘点（不写任何槽位：未译串还占着原字）
$PY tools/pm2/build_pm2_slot_allocation.py --dry-run

# 终态规划视图（假设 todo 全部翻完，原字可回收）
$PY tools/pm2/build_pm2_slot_allocation.py --assume-todo-translated \
    --out-csv data/text/pm2_slot_allocation.csv \
    --json-out data/text/pm2_slot_allocation.json
```

产出借用码位分配表：`kind=keep` 用字符自己的槽位，`kind=borrow` 借用一个「所有出现都在已译串
内」的原字。**污染安全**：烤字资源（`DEFAULT_RESERVED_TEXT`）与 keep 串用到的字永不借出；
JSON 里的 `codes` 是「字 → SJIS 码」映射，供回填工具编码译文。

坐标一律由**表项号**推导（A 表 64 列、B 表 42 列，块结构不同，不能用 A 的 block/column
去算 B 的坐标）。

### 2.11 `render_pm2_glyphs.py`

```bash
$PY tools/pm2/render_pm2_glyphs.py --dry-run
$PY tools/pm2/render_pm2_glyphs.py --out-dir out/pm2-glyphs
```

把借用字渲成 16×16 / 20×20 的 4bpp 字模写回两张 BMP，**不扩表**、只改借用格。

- 渲染模型：4× 超采样 → 像素网格吸附（邻域最大值，权重 `--dilate-weight`）→ 硬阈值 +
  122–255 斜坡量化 → 阈值按原图集墨量自动标定（`--threshold` 可手动覆盖）。
- 调色板斜坡直接取自图集本身，不引入新灰阶；索引 0 为背景。
- 输出 `PM2FONT.BMP` / `PM2FONT3.BMP` + `*_borrow_sheet.png` 抽检图 + `render_report.json`。
- **需要 Pillow**：用系统 `python3`（3.12，自带 PIL 12.x）；3.13 工具链没有 PIL。

### 2.12 `patch_pm2_strings.py`

```bash
$PY tools/pm2/patch_pm2_strings.py --dry-run
$PY tools/pm2/patch_pm2_strings.py --out out/pm2/PRIMA2.EXE
```

把 `pm2_translation.zh_hant` 回填进 `PRIMA2.EXE` 的 `.data`。

- 译文按**借用码**编码，EXE 字符表不动；ASCII/半角假名单字节编码。
- 策略：`等长 → 译文 + NUL + 填充至原长度`（默认 0x20 空格，`--pad 0x00` 可换成 NUL）；
  放不下时最多吃 `--max-extension`（默认 3）字节的 NUL 空隙，**绝不移动任何字符串**。
- 输出 `out/pm2/PRIMA2.EXE` + `*.patch-report.json`（应用数/跳过原因/前后串数）。
- 自检：回读字节逐条比对（`mismatched` 必须为 0），文件尺寸必须与原版一致。

---

## 3. 与 PM3 的隔离

- 所有工具在 `tools/pm2/`，不修改 `tools/` 根目录的共享工具。
- 字体/字符串工具只读 `PRIMA2.EXE`、`reference/dc-game*`、`data/file_manifest.csv`。
- 容量门禁以只读 URI 打开 SQLite：`file:...?mode=ro`。
- 需要写文本库时，推荐 `data/text/pm2_text.sqlite3`；若写共享 `pm_text.sqlite3`，只操作
  `pm2_*` 表，并且不要使用 PM3 的表名。
- Phase 3/4 的产物一律落在 PM2 专属位置：`data/text/pm2_slot_allocation.*`、`out/pm2-*`、
  `out/pm2/`；**不写** `patches/`、`out/pm3-*`、`data/text/slot_allocation.csv`（PM3 的）。

---

## 4. 测试

```bash
$PY -m unittest discover -s tools/pm2/tests -v
```

测试覆盖：

- PE 头/段表/VA 换算；
- 表 A/B 1,834 项、A==B、块大小、组成、坐标、指针数组；
- P0-8 默认统计、minlen=3/4/5、两条解码失败样本、占位符计数；
- BMP 尺寸/格位/调色板/未用区域/空白字形/PNG 写出；
- 字体名引用（EXE 与解包树）；
- 容量门禁：满表 PASS（headroom=0）、多一字 FAIL、ASCII/半角默认排除、保留字并集；
- 借用码位：槽位唯一、借出的原字不被 keep 串占用、A/B 坐标由表项号推导、译文用字全覆盖；
- 字模写入：4bpp **自底向上**行序回读一致、借用格以外 0 字节被改、覆盖率→调色板映射；
- 回填：借用码编码、缺码报错、NUL 空隙计算、写入后字节回读一致且**文件尺寸不变**。

如果 `reference/dc-game-extracted/PATTERN/` 不存在且 CUE/BIN 也不存在，字体相关测试会自动
跳过；其余测试仍可运行。
