# 007 实施记录：字符集标准制 + 繁盘管线落地

日期: 2026-12-03 · 状态: **繁盘已出镜像，待实机验收**（简盘延后）
上游计划: [007-PLAN-pipeline-split.md](007-PLAN-pipeline-split.md)（数字偏差见其 ERRATA）

## 1. 结论

- 繁体盘（zht）按 007 Step 1–6 全链路落地：译文整理 → 冻结集 5,599 字 →
  全量分配 5,599 字 → 10 个 GFT 分册重制 → 44 EVX + 4 TALK + 隐藏区 100 容器 +
  EXE 标签同代重建 → 写盘 `out/pm3-zht/`。
- 数据层校验全部通过：verify_disc 54/54、扇区差异 unexpected=0、
  借字码同代 0 真实不一致、EVX 行宽 0 风险、控制符 0 破坏、宏占位符 0 变化。
- 一个**既往存在**的 verifier FAIL（#99.75 fuzzy 配对，ctrl/digit 同时不符）在
  hant 基线镜像上逐字复现，不是本轮回归；保留到下一轮 DB 修稿。

## 2. 落地产物

| 类别 | 路径 |
|---|---|
| 配置 | `pm3.toml`、`tools/config.py` |
| 字符集 | `data/text/charset_zht.json`（5,599 字 + 来源标签 + capacity + gate） |
| 分配表 | `data/text/alloc_zht.csv` / `alloc_zht.json` |
| 字体补丁 | `patches/FONT-zht/`（H24/M24/M22/N24/G32 × ZN1/ZN2 共 10 册） |
| EVX 补丁 | `patches/EVX-zht/`（44 个） |
| 闲聊补丁 | `patches/TALK-zht/`（NAMEIN / _talk0 / _talk1 / _talk2） |
| 标签 | `data/text/exe_labels_zht.json`（繁）、`exe_labels_zhs.json`（简，延后盘用） |
| 镜像 | `out/pm3-zht/`（Track 1–5） |
| 报告 | `work/t2z-report-2026-12-03/`、`work/hidden-align/verify-zht/`、`work/dbg/sector-diff-zht.json` |
| 门禁 | `tools/gate_charset.py`（+ `SjisEncoder` 自动加载冻结集） |

## 3. 实测数字（对照 007 原估计）

| 项 | 007 估计 | 实测 | 说明 |
|---|---|---|---|
| 繁盘冻结集 | 5,123 | **5,599** | 日语残留比估计大（EXE 扫描串 2,751 字） |
| 原生槽 / 借位 | 4,450 / 673 | **4,926 / 673** | 借位需求与估计一致 |
| 可捐槽位 | 953 | **1,803**（空白 320） | 富余 1,130，不碰噪声槽 |
| 旧借位冲突 | 143 | **348** | 旧表是繁+简并集，冲突面更大 |
| 简化专用借字退役 | 15 | **401** | 同上 |
| exe 标签简体字 | 23 | **0** | 全量 t2z 扫描：译文本身无简化专用字 |
| t2z 实际改动 | — | **2 条** | `防御力→防禦力` 及其 placeholder fix |
| 字体源 | SC/TC 待定 | **Noto Sans TC Medium** | `reference/fonts/NotoSansTC-Medium.otf` |

## 4. 执行链（可复现命令）

```bash
# Step 1 译文繁体化（opencc 用 workbuddy python）
PYTHONPATH=/home/edo/.local/lib/python3.13/site-packages \
  python3 tools/t2z_convert.py            # dry-run 报告
PYTHONPATH=/home/edo/.local/lib/python3.13/site-packages \
  python3 tools/t2z_convert.py --apply    # DB/标签入库（有备份）

# Step 2 冻结集
python3 tools/build_charset.py --lang zht

# Step 3 全量分配
python3 tools/alloc_full.py --lang zht

# Step 4 字体重制（10 册，含回读校验）
python3 tools/write_gft_glyphs.py --lang zht --all-chars

# Step 5 重建与写盘
python3 tools/patch_evx_text.py --version hant \
  --allocation data/text/alloc_zht.csv --out-dir patches/EVX-zht
python3 tools/patch_hidden_talk.py --version hant \
  --allocation data/text/alloc_zht.csv --out-dir patches/TALK-zht --equal-length NAMEIN
# 组装 work/stage-zht/{EVX,FONT} 后：
python3 tools/write_dc_disc.py patch --disc reference/dc-game \
  --manifest data/file_manifest.csv --patches work/stage-zht --out out/pm3-zht
# Track5 后处理（注意 --disc 直接改新镜像）
python3 tools/patch_hidden_talk.py --version hant --allocation data/text/alloc_zht.csv \
  --disc "out/pm3-zht/Princess Maker Collection (Japan) (Track 5).bin" --equal-length NAMEIN
python3 tools/patch_hidden_fill.py --disc "out/pm3-zht/Princess Maker Collection (Japan) (Track 5).bin" \
  --allocation data/text/alloc_zht.csv --version hant -w
python3 tools/patch_hidden_ui.py --disc "out/pm3-zht/Princess Maker Collection (Japan) (Track 5).bin" \
  --allocation data/text/alloc_zht.csv --version hant -w
python3 tools/patch_exe_labels.py --lang zht --disc-dir out/pm3-zht --write

# Step 6 门禁 + 审计
python3 tools/gate_charset.py --lang zht
python3 tools/audit/verify_disc.py out/pm3-zht work/stage-zht
python3 tools/audit/disc_sector_diff.py --orig reference/dc-game --patched out/pm3-zht \
  --expected work/stage-zht --extra PRIMA2.EXE PM3.EXE --out work/dbg/sector-diff-zht.json
python3 tools/audit/evx_decode_audit.py patches/EVX-zht
python3 tools/audit/evx_line_width_audit.py --version zht
python3 tools/audit/evx_control_diff.py --patch patches/EVX-zht
python3 tools/audit/macro_placeholder_check.py --patch patches/TALK-zht/NAMEIN.ABP \
  --slot-allocation data/text/alloc_zht.csv
python3 tools/audit/verify_applied_segments.py \
  --disc "out/pm3-zht/Princess Maker Collection (Japan) (Track 5).bin" \
  --out work/hidden-align/verify-zht
python3 tools/audit/borrow_code_consistency.py \
  --disc "out/pm3-zht/Princess Maker Collection (Japan) (Track 5).bin" \
  --alloc data/text/alloc_zht.csv --limit 0
```

## 5. 校验结果

| 检查 | 结果 |
|---|---|
| gate_charset | PASS：冻结集/分配表 5,599 字全对齐，文本越界 0，字形空 0 |
| patch_evx_text | 44 文件全 FIT，压缩 369,072 → 354,664 B，未分配字 0 |
| TALK | NAMEIN 94 段等长（补格 50），_talk0/1/2 全 FIT，镜像校验 PASS |
| hidden_fill | applied 1,339 / identical 2,544 / overlong 172 / overflow 0 / encode-fail 0；82 容器回读 PASS |
| hidden_ui | 73 容器 488 次标签替换，回读 73/73 PASS |
| exe 标签 | 23/23 词条生效；PRIMA2 命中 19 类 482 次（含 歳→歲 41）、PM3 命中 8 类 12 次，均写回校验 OK |
| verify_disc | 54 OK / 0 FAIL |
| sector diff | 2,071 扇区变化，61 文件，**unexpected 0**（全部落在 stage/EXE/隐藏 gap） |
| EVX decode | 44 OK / 0 FAIL |
| 行宽审计 | 124,743 段（菜单段 50），溢出风险 0 |
| 控制符 | 0 破坏（25 对装饰字形属既定意译省略） |
| 宏占位符 | 94 段，0 不一致 |
| 借字同代 | 1,247 逐字节一致 / 92 仅空格排版（UI 标签重排）/ **0 真实不一致** |
| verify_applied | OK 1,297 / WARN 41 / FAIL 1（#99.75 既往 fuzzy 配对，hant 基线同结果） |

附注：Track5 头 75 个扇区 mode=0 是原版全零填充，非本轮写坏；扇区审计 bad_mode=75
range=(0,74) 为预期。

## 6. 待用户实机验收

1. 状态屏数值/标签行（体力/氣質/道德/壓力/戰鬥技術/身高/胸圍…，宏行 %kiryoku2 等）；
2. 配置菜单与商店（體貼/體力/壓力/感受/信賴度/打工）；
3. 剧情关键字：甦醒、大駕光臨、鏟子；
4. NAMEIN 姓名输入与确认（「全部正確/稍微改一下」、名字/姓氏 4 段）；
5. 日程/战斗提示（戰鬥開始、沒有可在戰鬥中使用的道具）；
6. 菜单折行（行宽审计为 0 风险，但仍需目视复核）。

## 7. 遗留与下一轮

1. t2z 异体建议 19 类（了/瞭 40、只/隻 13、污/汙 8、台/臺 7、托/託 5…）——
   属译文质量决策，未自动替换，清单在 `work/t2z-report-2026-12-03/suggestions.csv`；
2. `#99.75`（_Z.EVX）fuzzy 配对：日文「王子3回会う」vs 译文「與王子相遇」，
   数字与菜单号 [02/[01 均不符，需人工重译或改配对；
3. hidden_fill 仍 172 段超长未填（XP 译文容量），清单见 `work/hidden-align/fill_report.md`；
4. 简盘（zhs）：标准已定，按本记录 Step 2–6 复用即可（`--lang zhs`）。

## 8. 门禁与加字迁移流程

`SjisEncoder` 在分配表登记于 `pm3.toml` 时自动加载该盘冻结集，编码越界字直接
`ValueError`；`tools/gate_charset.py` 另行全量核对 manifest / 分配表 / 译文 /
标签 / 字形。新增用字必须走：**改 manifest（含来源标签）→ 重分配（只增不改位）→
重渲染 GFT → 重编码写盘 → gate + 审计**，禁止直接往分配表塞字。

## 9. 实机回修 r2 / r3（2026-12-03 用户截图反馈后）

用户首轮实机截图报告「字符缺失（□）」与「部分内容未翻译」。定位与修复如下，
最终镜像仍为 `out/pm3-zht/`（Track5 sha256 前缀 `a7810e51…`）。

### 9.1 r2：字形缺失（□）

- 根因：Noto Sans TC 缺 270 个日文汉字（覚/録/乗/黒…），Step 4 重制时整册
  覆盖写入豆腐块；借字字「呐」主字体亦缺。
- 修复：`write_gft_glyphs.py` 加 tofu 判定——原生字缺字**保留原版字形**，借字
  缺字回退 SC（`font_sc`）渲染；`gate_charset.py` 同步加 tofu 检测。
- 结果：保留原版 270 字、SC 回退 1 字、原版即空 1 字（髙，未改动）；gate PASS。
- 用户截图的「記□日期」「呼び□まそう」属此类，r2 起消失。

### 9.2 r3：状态屏与存档提示未翻译

- 状态屏（0xa6000 活容器）实测标签：`ｽﾀﾐﾅ` `ﾓﾗﾙ` `ｾﾝｽ` `ｽﾄﾚｽ` `ﾌﾟﾗｲﾄﾞ` 为
  **半角片假名**，`知力/気力` 为无空格全角，均不在 `ui_labels.json`，故整行
  未译；`ﾊﾞｽﾄ/ｳｴｽﾄ/ﾋｯﾌﾟ/猫の名前` 同理。
- 修复：补 11 条标签（體力/道德/感受/壓力/自尊心/智力/氣力/胸圍/腰圍/臀圍/
  貓的名字）；`patch_hidden_ui.py` 允许中文比日文长时**就地吃掉补格空格**
  （半角 1 字节/字、中文 2 字节/字，屏幕列宽不变）。27 容器 182 次替换，
  回读 27/27 PASS。
- 存档提示（容器 74/92，dc-only 无 XP 对照）：人工补译
  「來吧，喚醒刻劃於此地的記憶吧。」/「是 / 打消念頭」；`patch_hidden_fill.py`
  允许 dc-only 行携带 DB 人工译文（仍走控制码/长度/编码硬门）。
- 对照 `out/pm3-zht-r2/`：v2 撤销；r2 保留为上一版备份，r1（豆腐字版）可删。

### 9.3 明确不在 PM3 线内的截图项

- 商店（075 容器）与部分选择菜单（あいさつ/やさしく/きびしく）属商店/PM2
  线：075 因配对存疑（商店↔CNTST2）被设计性排除，需单独对齐后再译；
  PM2 由另一 AI 分线推进，本轮不动。
- 仍待实机复核：状态屏标签列宽/冒号对齐（自尊心 行 +2 列）、存档提示改译后
  的菜单高亮宽度。

### 9.4 r4：存档确认菜单偏移回归（2026-12-03）

- 现象：存档/读档确认菜单只剩高亮项「打消念頭」，首项「是」被裁出窗口
  顶部——即 2026-12-02 记录过的「幻影折行」菜单偏移。
- 根因：人工译文第二行可见宽度 15 列（`打消念頭` 8 列 + 6 补格空格），
  原版 `思いとどまる` 行仅 13 列；菜单窗口按可见宽度折行并底部锚定，
  末行超宽折出幻影空行，整体上移一行。
- 修复：重写为两行均 13 列、总字节仍 44B：
  ` \x1b[01     是     \x1b]\n \x1b[02打消念頭    \x1b]\x1bs02.`
  应用于容器 74（kept 43）与 92（kept 6），回读两容器 `[13,13]` 与原版一致。
- 工具：`patch_hidden_fill.py` 新增 `--force-keys 容器:kept`（人工改译后覆盖
  镜像里已是中文的段，绕过 already-zh）；`--only-idx` 的 DB 标记重置改为
  只作用于本次处理的容器，不再清空其余容器 applied。
- 审计提示：`borrow_code_consistency.py` 对 zht 盘必须显式加
  `--alloc data/text/alloc_zht.csv`，否则默认 hant 分配表会产生假不一致。

### 9.5 r5：状态屏错字「道檔 / 信嚙度」= GFT 槽位映射错位（2026-12-03）

- 现象：r4 实机状态屏中「道德」显示为「道檔」、「信賴度」显示为「信嚙度」；
  其余标签（體力/氣質/感受/魅力/武勇/壓力…）正常。
- 字节证据：标签段字节本身正确——道德=`93b9 ed9e`（德=原生 0xED9E）、
  信賴度=`90 4d ee92 9378`（賴=原生 0xEE92）；问题不在文本编码。
- 根因：`gft_slots.enumerate_cp932_kanji_codes()` 的 ext 区按 `_is_kanji`
  （U+4E00–U+9FFF）过滤，但 DC 字库的 NEC-IBM 区**另有单元**：
  - 48 个兼容表意字/数字（﨎 U+FA0E、﨑 U+FA11、ⅰ U+2170 …）；
  - cp932 未定义、字库仍占位的 0xEEED/0xEEEE 两格。
  过滤后其后的槽位全部前移，字形写到错误单元：德 0xED9E 前移 **4** 格
  （真单元 3483 被借字「檔」占用）、賴 0xEE92 前移 **22** 格（真单元 3659
  被借字「噙」占用）。
- 映射实证：H24ZN2 count=3766 = 主区剩余 1410 + ext 2356；参比字库末 4 格
  3762..3765 字形依次为 ￢ ￤ ＇ ＂（0xEEF9–0xEEFC）；德/賴/遧/嵓/嵂 的
  IoU 峰值分别落在 +4/+22/+25/+3/+4，与"跳过的兼容字数量"逐一吻合。
- 修复：
  1. `gft_slots`：ext 区改为 0xE0–0xEE 全部已定义码 + `EXT_HOLE_CODES`
     (0xEEED/0xEEEE)；SlotMap 对两空位用占位符，不进字符表。
  2. `alloc_full`：donor 禁用两个空位（E7 断言）；重新生成 `alloc_zht.csv`
     —— 673 个借字中 624 个码位重排，36 个原落在 0xFA40+（字库无单元）的
     借字迁到 0xEEC8+ 等有效槽；醒/駕 现为原生 0x90C1/0x89ED。
  3. `write_gft_glyphs --lang zht --all-chars` 重制 10 册，回读校验：
     H24/M24/N24/M22/G32 的 ZN2#3483=德、#3659=賴、#3481=檔。
  4. 全链路重建：EVX 44 + TALK 4 + FONT 10 → `out/pm3-zht`，再跑
     hidden_talk/hidden_fill/hidden_ui/EXE 标签；镜像内解码实测标签段为
     「 道 德 : …」「信賴度 : …」，全盘无「道檔/信嚙/信噙」序列。
- 审计（r5）：gate_charset PASS；verify_disc 54 OK / 0 FAIL；sector diff
  unexpected 0；EVX decode 44 OK、行宽风险 0、控制符 0 破坏；宏占位 0；
  借字同代 1251 一致 / 92 仅空格排版 / 0 真实不一致；verify_applied
  1299 OK / 43 WARN / 1 FAIL（#99.75 既往 fuzzy 配对，与 hant 基线一致）。
  hidden_fill applied 1343（较 r4 +2，即 74:43/92:6 由"已中"改为实填）。
- 备份：`out/pm3-zht-r4-20261203/`、`data/text/alloc_zht.csv.bak-20261203-idxfix`、
  `data/text/pm_text.sqlite3.bak-20261203-idxfix`、`work/dbg/FONT-zht-bak-20261203-idxfix/`。
- 复跑顺序（仅在分配/字库变更后需要）：Step 3 → Step 4 → Step 5 全链 → Step 6。

### 9.6 r5 同类问题巡检：槽位/空字形/文本码位一次收口（2026-12-03）

§9.5 之后对同一失效面做了全量巡检，并固化为常驻审计
`tools/audit/font_slot_audit.py`（失败退出非 0）。检查项与结论：

| # | 同类风险 | 结论 |
|---|---|---|
| 1 | 10 册 GFT 头 count / glyph_bytes / 文件大小 | 5 字号 × ZN1/ZN2 全部 2965/3766，补丁与参考同大小 |
| 2 | 分配表码位索引与枚举不同代（本次事故本体） | alloc_zht 5,599 行：码均在 cp932 序列、book 与 glyph_index 全对、无空位/0xEF00+ 码；借位原字全不在冻结集 |
| 3 | 补丁字形在某个字号下为空 | 673 借字 × 5 字号全部非空；5,329 个合成槽（含 4,926 原生重写）全部非空 |
| 4 | 三个 24px 分册（H24/M24/N24）同槽不同字形 | 5,329 合成槽逐字节一致；270 个“保留原版日文字形”条目（乗/乱/髙 等 Noto TC 缺字）三册本就不同，已按原版保留，审计单独计数不误报 |
| 5 | 编码器只查 H24 空字形是否足够 | 原版 H24 空白集 ⊇ G32/M22/M24/N24（ZN1 0、ZN2 362、ZNN 167、ZNG 13、HAN 1），所以 H24 非空 ⇒ 其余字号非空，只查 H24 安全；该不变量已入审计 |
| 6 | 文本里出现无单元/无分册/半角单字节码 | 已应用面（EVX 匹配单元、TALK 4 文件、隐藏区 applied=1、UI/EXE 标签）共 71,987 汉字（1,550 种）+ 14,468 记号，全部落在有字形槽位；无 0xEEED/0xEEEE、无 0xEF00+、无半角单字节 |

唯一 WARN：`髙`(U+9AD9) 分配在 H24ZN2#3737，原版 H24 该格即空且 Noto TC
缺字（日文专用形）→ 保留原版空白。该字仅出现在 `DAIKU.EVX` 一个
`garbled_ja` 源片段（`\x1c\n\x01\x0c髙\x03`，未应用、不显示），故不构成
可见问题；gate_charset 同样以“原版字形即空（未改动）”提示。

本轮顺带加固（均不改变 zht 镜像输出，无需重建）：

- `write_gft_glyphs`：写入前断言分配表 `glyph_index` 与
  `build_book_index()` 序列一致，不同代直接报错并提示重跑 `alloc_full`
  （防止旧枚举再次静默写错格）。
- `data/text/slot_allocation.csv`（hant 旧表，仅索引列）校正 11 行——
  德 3479→3483、賴 3637→3659、增 3451→3454 等，均为 §9.5 同一漂移；
  备份 `slot_allocation.csv.bak-20261203-idxfix`。该列不参与写入，仅
  防止旧工具链重跑时复现错位。

审计入口（建议加入每轮 Step 6）：

```bash
python3 tools/audit/font_slot_audit.py --lang zht
```

已知遗留（非本类问题）：`out/pm3-hant`/`patches/FONT`/`patches/EVX-hant`
为 §9.5 修复前的旧代产物，若需 hant 盘验收必须按本链重生成；`zhs`
分配/字库尚未生成（延后盘），直接用现行工具生成即可，无历史包袱；
4 个 PM3.EXE 未译标签与店铺/あいさつ菜单仍按 §9.3 留在 PM2/店铺线。
