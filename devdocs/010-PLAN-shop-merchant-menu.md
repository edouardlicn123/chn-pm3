# 商店 / 招呼菜单 / 行商人 / 商品描述 — 实施计划（zht r6）

日期: 2026-12-03 · 状态: **已执行（审计通过，待实机验收）** · 基座: `out/pm3-zht`（Track5 sha256 前缀 `72c005a6…`）

> 承接 [009](009-IMPL-zht-pipeline.md) §9.3 的遗留。用户指令：写 devdoc 后执行。
> 本轮只动 PM3 侧；PM2 盘（PRIMA2.EXE）与 PM2 字模（PATTERN/PM2FONT*.BMP）不动。

## 0. 结论与证据

### 0.1 与 PM2 的边界

- 字节级不共享：PM2 文本内嵌于 `PRIMA2.EXE`（LBA 402998），字模为 `PATTERN/PM2FONT*.BMP`；
  PM3 的商店/菜单容器（074/047/075/080）、`PM3.EXE` 描述表、`FONT/*.GFT` 均在 PM3 侧。
- 资源级共享三处，均有既有防护：
  1. `FONT/*.GFT`：PRIMA2.EXE 的硬编码 UI 也经 GFT 渲染（[slot-allocation §6.4](../docs/slot-allocation.md) 血型事故）。
     冻结集 5,599 已含 PRIMA2 2,659 + MENU 388 字，673 个借槽不覆盖 PM2 原文。
     若 PM2 线将来也要写 GFT，必须与本盘借位统一分配。
  2. `MENU.EXE`：合集启动器，冻结集内，两线均未改。
  3. 最终 Track5 镜像装配：PM2 线只产 `out/pm2/PRIMA2.EXE` 与 `out/pm2-glyphs/*.BMP`，
     不写 `patches/`、`out/pm3-*`（[tools/pm2/README](../tools/pm2/README.md) 362–363）。

### 0.2 关键对齐（r6 新结论）

| 位置 | 原结论 | r6 实证 | 依据 |
|---|---|---|---|
| 容器 075 商店 | ↔ CNTST2（pair 0.523，设计性排除） | **↔ SCDLSUB.EVX** | 商品名 45 条与 XP 2M20 seq 2–48 同名同序；欠款/微笑/招呼/购买 75:57–92 ↔ SCDLSUB 72–118 逐段对应 |
| 容器 047 | ↔ 2M20（0.554） | 复合容器：商品表 ↔ 2M20；商店段 ↔ SCDLSUB；行商人 ↔ EVTPHASE | 47:61–68 ↔ SCDLSUB 72–79；47:69–104 ↔ EVTPHASE 84–119 |
| 容器 080 | ↔ TEST2（0.752） | 生日礼物屏：商品表 ↔ 2M20；38/40 ↔ 2M20 xp-only 两行 | 「這是我送給妳的生日禮物。」/「您要送禮物給她嗎？」 |
| 容器 074:raw99 | 未入 DB（keep-filter 丢弃） | **↔ SCDL.EVX seq 87** | 日文 3 选项菜单；XP 官方繁中「打招呼/溫柔地/嚴厲地」 |
| 商品描述表 PM3.EXE 0x3941c | 未汉化 | **官方繁中在 XP `PM3WIN.exe` 0x5f6f0+** | 24 条同序：可愛的熊寶寶布娃娃。…漂亮的外出服。 |
| dc-only 商人行 | 无 XP 译文 | 全部有源（除度假地标签） | 12:118/119↔EN063 140/141；32:97↔EN123 111；33:67↔EN124 77；47:70↔EVTPHASE 85；84:214 人工 |

### 0.3 涉及容器与段

- **074**：raw 99 菜单（插入 DB 行；raw 99 不在 kept 列表，按 raw 定位回填）。
- **075**：商品名 2–38、赠送反应 42–53、欠款 57–64、微笑/招呼 65–81、购买流程 82–92。
- **047**：商品名 2–38、赠送反应 42–53、欠款 61–68、行商人首访 69–87、再访 88–104。
- **080**：商品名 0–37、生日 38/40。
- **012 / 032 / 033 / 084**：5 条商人剧情行（12 另补 116/117 上下文）。

## 1. 目标

1. 074 招呼菜单、075/047 商店与行商人、080 生日礼物、5 条商人剧情行全部回填官方繁中。
2. PM3.EXE 24 条商品描述等长回填官方繁中（描述栏不再显示日文）。
3. 不改 EVX/TALK/GFT 字形；无新增越界字。

## 2. 执行方案

### Phase 0 — 只读对齐与可行性（不改 DB/镜像）

新增 `tools/apply_shop_alignment.py --dry`：

- 从 DB + 当前镜像取每条目标段的原始字节；校验 `decoded == ja_text`；
- 按映射表取 XP 官方译文（units.source_id=3）或人工文本；
- 逐段预检：SjisEncoder 编码缺字、字节长度 ≤ 原段、`ctrl_sig` 与日文段一致、
  菜单行可见宽度 ≤ 原行（§9.4 幻影折行）；
- 输出 `work/shop-align/report.md` + `rows.csv`，列出来源/长度/宽度/缺字。

### Phase 1 — DB 写入（不直接改镜像）

`--apply-db`（先备份 `data/text/pm_text.sqlite3`）：

- 写 `hidden_seg_map.zh_hant/xp_file/xp_seq/status/score`，置 `applied=NULL`；
- 074 插入菜单行（kept=99, raw=99, status=dc-only, src=SCDL:87）；
- `review_verdicts`：为每条人工/改写行写 `seg/ok`；为容器 075 写 `ps/ok`（放开准入）；
- `hidden_files` #075 更正为 `SCDLSUB.EVX / method=manual / matched=实际可验证段数`。

### Phase 2 — 镜像回填

```bash
python3 tools/patch_hidden_fill.py \
  --disc "out/pm3-zht/Princess Maker Collection (Japan) (Track 5).bin" \
  --allocation data/text/alloc_zht.csv --version hant -w
```

复用既有门禁：容器准入、逐段长度、控制码指纹、编码缺字、重压缩回读。

### Phase 3 — PM3.EXE 商品描述

新增 `tools/patch_exe_item_desc.py`：

- 解析 DC 表 0x3941c 起 24 个 4 字节对齐槽（文本 + NUL + 对齐补零）；
- 从 XP `PM3WIN.exe` 0x5f6f0 区解析 24 条官方繁中描述（按名称表后顺序）；
- 逐条：编码 → 控制码（`\x1bn`）一致 → 字节 ≤ 槽文本长 → 空格补齐；
- 写 `out/pm3-zht/PM3.EXE`（先备份），回读逐字节校验，仅目标槽变化。

### Phase 4 — 重建与审计

- `verify_applied_segments` / `hidden_segment_diff`
- `gate_charset --lang zht`、`audit/font_slot_audit.py`
- `audit/verify_disc.py out/pm3-zht work/stage-zht`
- `audit/disc_sector_diff.py --extra PRIMA2.EXE PM3.EXE`
- 新增描述表回读审计（工具内建）

## 3. 门禁（硬性）

1. 译文只来自 DB/官方 XP，禁止手改二进制；仅 `apply_shop_alignment.py` 写 DB、
   `patch_hidden_fill.py` 写容器、`patch_exe_item_desc.py` 写 EXE。
2. 菜单段：逐行可见宽度 ≤ 原版（本作取等宽）；控制码序列逐字节一致。
3. 描述表：槽长不变、NUL 位置不变、`\x1bn` 原样保留。
4. 所有新用字必须在 alloc_zht/冻结集内；缺字即改词，不扩集。
5. 不改 PM2 文件；不动 2EVENT 特殊 recode。
6. 每步有备份、回读 PASS；任一门禁失败即停并报告。

## 4. 回滚

- DB：`data/text/pm_text.sqlite3.bak-shop-<时间>`；
- 镜像：`patch_hidden_fill` 自动备份到 `work/dbg/Track5-before-hidden-fill-*.bin`；
- EXE：`out/pm3-zht/PM3.EXE.bak-shop-<时间>` + `work/dbg/PM3-before-itemdesc.exe`。

## 5. 执行记录

（按阶段追加；数字以实测为准）

### 5.1 Phase 0 — 对齐预检 + DB 写入（2026-12-03 12:29）

- `apply_shop_alignment.py --dry`：目标 207 行，ok=148 / identical=9 / already=50 / **fail=0**；
  报告 `work/shop-align/report.md`、`rows.csv`。
- `--apply-db`：备份 `data/text/pm_text.sqlite3.bak-shop-20261203-122920`；
  update=156 / insert=1（074 raw99 菜单）、verdict seg/ok 157 条、ps/ok（75,-1）；
  `hidden_files` #75 更正 `SCDLSUB.EVX / manual / matched=69`。

### 5.2 Phase 1 — Track5 隐藏区回填

- `patch_hidden_fill.py -w`：applied=148、enc-fail=0、compress-overflow=0、stale=2（#68 既有，非本轮）；
  容器：#12×4、#32×1、#33×1、#47×51、#74×1、#75×77、#80×12、#84×1，**8/8 回读 PASS**。
  备份 `work/dbg/Track5-before-hidden-fill-1203-1230.bin`。
- `verify_applied_segments`：148 段，OK 53 / WARN 95 / **FAIL 0**
  （WARN 均为 len-outlier / zero-overlap，属译文比日文短与汉字不重叠的正常情况）。
- `borrow_code_consistency`：148 逐字节一致 / 排版差异 0 / 控制码差异 0 / 真实不一致 0。

### 5.3 Phase 2 — PM3.EXE 商品描述

- `patch_exe_item_desc.py --write`：24/24 槽，变化 934 字节，槽外泄漏 0，回读 PASS；
  备份 `work/dbg/Track5-before-itemdesc-20261203-123411.bin`、
  抽取件 `work/dbg/PM3-before-itemdesc.exe`，报告 `work/dbg/itemdesc-report.json`。
- 官方繁中 15 条原样、9 条人工收紧（7/10/11/14/15/17/19/20/23，超原文本或槽容量）；
  不足原文本长度的以半角空格补齐，**NUL 位置与槽长不变**；`ESC n`/`0x0A` 换行数量保持。

### 5.4 Phase 3 — 审计

| 检查 | 结果 |
|---|---|
| gate_charset --lang zht | PASS：冻结集/分配表 5,599、文本越界 0 |
| font_slot_audit --lang zht | PASS 0 fail（`髙` 原版空字形，既有） |
| verify_disc out/pm3-zht work/stage-zht | 54 OK / 0 FAIL |
| disc_sector_diff（extra PRIMA2.EXE PM3.EXE） | 2,076 扇区 / 61 文件 / **unexpected 0** |
| verify_applied_segments | FAIL 0（见 5.2） |
| borrow_code_consistency | 0 真实不一致 |

## 6. ERRATA / 实测修正（不改上文结论，仅追加）

1. **XP 描述表起点**：官方繁中 24 条实际自 `PM3WIN.exe 0x5f6e4` 起（§0.2 写 0x5f6f0 是第二条起）；
   4 字节对齐槽，DC 侧 `0x3941c` 起 24 槽与之同序。
2. **第 25 槽分叉**：DC 在 `0x39824` 另有第 25 条「非人間少女に人気のイカス服」（兔女郎装）；
   XP 第 25 条为「叛逆少女最喜歡的辣妹服。」（对应 SCDLSUB 48「皮衣」），语义不对应，
   故仍按 §0.2 只回填 24 条，第 25 槽不动。
3. **换行控制码**：DC 描述表槽 7/20 用裸 `0x0A`，槽 8/17 用 `ESC n`；XP 槽 7 无换行。
   槽 7 因此采用人工两行文本（官方句 + 「嘻，笑一個。」），其余保持各自原控制码型。
4. **NUL 位置策略**：译文短于原文本时以半角空格补齐后再写 NUL（非零填充），
   从而同时满足「槽长不变 / NUL 位置不变」；零填充仍在其后保留。
5. **EXE 落盘位置**：PM3.EXE 不在 `out/pm3-zht/PM3.EXE`，而在 Track5 数据区
   （manifest LBA 402867，LBA_T5=402556）；备份与回读均按 Track5 扇区进行（§4 相应以本节为准）。
6. **审计脚本修正**：`tools/audit/verify_applied_segments.py` 的 `%` 宏解析原先用
   Unicode `isalnum()`，会把 `\x1b%100Ｇ` 后的全角字符吞进签名，造成 47:80 / 47:97 误报
   ctrl-mismatch；改为仅 ASCII 字母数字后与 `patch_hidden_fill.ctrl_sig` 的字节语义一致，FAIL 0。
7. **32:97 措辞**：DC 原文「モウ何モ要ラナイアルカ？」（不再需要任何东西吗？）与
   XP EN123:111 官方「哦？我倒是聽說大部份的商人都是視錢如命的……」不是同一句；
   按 §0.2 取官方对应段，保留 XP 措辞。
