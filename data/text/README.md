# 统一文本数据库（DC 日文 + DOS 繁中 + XP 繁中）

`pm_text.sqlite3` 收录了三个版本的**全部文本单元**，供翻译对照与回填使用。

## 统计

| 来源 | 语言 | 文件数 | 文本单元 | 含 CJK |
|---|---|---:|---:|---:|
| DC（Dreamcast 合集） | 日文 Shift-JIS → UTF-8 | 54 | 7,777 | 5,454 |
| DOS（精讯繁中 PM2） | 繁体中文 Big5 → UTF-8 | 264 | 66,268 | 7,842 |
| XP（繁中 PM3 Windows 版） | 繁体中文 Big5 → UTF-8 | 143 | 19,263 | 16,199 |

DC 来源细分：剧情 6,192（44 个 EVX）、安装字符串 2、安装清单 1,527、备注/批处理 56。
DOS 的 66,268 行含脚本代码与数据行，其中 7,842 行含汉字（真正的对白/词条）；两者都保留，便于脚本级回填。

## 生成方式

```bash
# 1) 从 PM3XP_V_25.img 提取 FPA 内的 EVX/IBD
python3 tools/extract_pm3xp_disc.py file reference/pm3winxp/PM3XP_V_25.img Pm3w/PM3SYS0.FPA reference/pm3winxp-extracted/Pm3w/PM3SYS0.FPA
python3 tools/extract_pm3xp_fpa.py evx reference/pm3winxp-extracted/Pm3w/PM3SYS0.FPA reference/pm3xp-text

# 2) 导出 XP 繁中字符串（产出 pm3xp_text.jsonl）
python3 tools/export_pm3xp_text.py /home/edo/chn-pm3

# 3) 汇总建库（DC + DOS + XP）
python3 tools/export_all_text.py /home/edo/chn-pm3 data/text
```

产物：
- `dc_text.jsonl` / `dos_text.jsonl` / `pm3xp_text.jsonl` — 规范化中间格式，每行一个文本单元
- `pm_text.sqlite3` — SQLite 数据库（含 FTS5 trigram 全文索引）

重新生成会覆盖数据库，但不会改动 `reference/` 下的原始提取文本。

## 数据来源与取舍

DC 盘上所有可能含文本的容器都已检查：

- `EVX/*.EVX`（44 个）：`ABP_` 解压后是 `EVX0` 空字符分隔字符串表 —— **游戏对白主体**。
- `INST/INST.ABP`、`INST/INST.IBD`：安装程序字符串表。
- `GSP/*.ARG`、`GSP/*.BAT`、`MIDI/PM3MIDI.TXT`：安装清单/注释（纯文本）。
- `WIC/*.WIC`：虽是 `ABP_`，解压后是图标图形数据，**非文本**，已排除。
- `*.EXE`：扫描到的"日文字符串"均为机器码误判，已排除。
- `EVX0` 内以 `0x0C` 开头的段是事件操作码记录（汉字标签 + 二进制参数），不是可翻译文本，已排除。

DOS 来源是 `reference/dos-cn/` 下 264 个由 `extract_pm2_dos.py` 解出的 TXT（Big5 → UTF-8），保留脚本控制码。

## Schema

```sql
sources(source_id, code, title, platform, language, region, note)
files(file_id, source_id, rel_path, category, container,
      original_bytes, decoded_bytes, unit_count)
units(unit_id, file_id, seq, byte_offset, lang, text,
      text_display, raw_hex, has_cjk, kind,
      zh_hant, zh_hans)     -- 译文列，由 match_translations.py 写入
dc_translation(unit_id, source_code, source_file, source_seq,
               method, confidence, status, note)  -- 匹配状态明细
meta(key, value)
units_fts      -- FTS5 trigram，中文/日文子串检索
v_dc / v_dos / v_pm3xp / v_dialogue
```

- `text`：解码后的原文（保留控制字节），可直接回填。
- `zh_hant` / `zh_hans`：繁体 / 简体译文。当前 `zh_hant` 已回填 4,924 条，`zh_hans` 已建立但留空。
  重新运行 `export_all_text.py` 会重建 `units` 并清除这两列，需再跑一次 `match_translations.py`。
- `text_display`：控制字节转义为 `\xNN`，便于阅读。
- `raw_hex`：DC 原始字节的十六进制，可无失真还原以计算回填偏移。
- `byte_offset`：文本单元在解压流中的字节偏移（纯文本文件为 -1）。
- `kind`：`dialogue` / `label` / `code` / `comment` / `blank`。

## 查询示例

```bash
python3 tools/query_text.py stats
python3 tools/query_text.py search --source dc 学級委員
python3 tools/query_text.py search --source dos 神秘商店
python3 tools/query_text.py file EVX/2EVENT.EVX --limit 50
python3 tools/query_text.py dump dc dc_all.txt

# 直接 SQL
sqlite3 data/text/pm_text.sqlite3 \
  "SELECT rel_path,seq,text FROM v_dialogue WHERE source='dc' LIMIT 10;"

# 生成/刷新繁体译文与匹配状态（可重复运行）
python3 tools/match_translations.py

# 译文与搁置统计
sqlite3 data/text/pm_text.sqlite3 \
  "SELECT status,COUNT(*) FROM dc_translation GROUP BY status;"
sqlite3 data/text/pm_text.sqlite3 \
  "SELECT f.rel_path,u.seq,u.text,u.zh_hant FROM units u \
   JOIN files f ON f.file_id=u.file_id WHERE u.zh_hant IS NOT NULL LIMIT 20;"
```

## 译文匹配

`tools/match_translations.py` 按 XP 繁中 PM3 的序列对齐，把繁体译文写入 `units.zh_hant`：

| 状态 | 数量 | 说明 |
|---|---:|---|
| `matched` | 4,924 | 已写入 `zh_hant`，全部来自 `pm3xp` |
| `no_match` | 429 | 段数差异处未能可靠配对，DOS 严格检索亦 0 命中 |
| `garbled_ja` | 57 | DC 侧 EVX0 二进制操作码残留，按乱码搁置 |
| `no_source_file` | 44 | 安装清单/注释，DOS/XP 无同名对应文件 |
| `skip_non_cjk` | 2,323 | 纯标签/ASCII，无需翻译 |

完整方法、策略取舍、质量抽检与逐文件明细见 [docs/translation-matching.md](../../docs/translation-matching.md)；
逐条可复核清单见 `translation_matches.csv`（`review=Y` 为建议人工复核的 1,196 条）。
统计原始数据在 `translation_stats.json`。

## PM3 XP 繁中版与 DC 的对齐关系

XP 版 `PM3XP_V_25.img`（`美少女夢工場∼夢幻妖精∼` 繁中版，for Win98/Me/2000/XP）与 DC 合集里的 PM3 是**同一游戏的日文/繁中双版本**：

- 44 个 EVX 文件名与 DC 完全对应（`2EVENT`、`2M00`…`3EVENT`…），XP 侧共 143 个（多出 99 个事件文件）。
- 逐条对白顺序一致：`今日は新しい学級委員を選びたいと思います。` ↔ `我們今天要選一位新的班長。`；`奨学金／資金援助／授業料減免` ↔ `獎學金／資金援助／學費減免`。控制符 `%frstname` 位置也一致。
- 17/44 文件的 CJK 段数完全一致，其余有少量增删（平台差异），**不能直接整文件硬套，需按段对齐**。

因此翻译 DC 版时，XP 繁中是比 DOS PM2 更可靠的中文参照（DOS PM2 与 DC PM2 文本不对齐：`學級委員` 等 0 命中）。跨源对照示例：

```sql
SELECT f.rel_path, u.seq, u.text
FROM units u JOIN files f ON f.file_id=u.file_id
WHERE f.source_id=1 AND f.rel_path='EVX/2EVENT.EVX' AND u.has_cjk=1
ORDER BY u.seq LIMIT 10;
-- 换成 f.source_id=3 AND f.rel_path='2EVENT.EVX' 取 XP 繁中对应行
```
