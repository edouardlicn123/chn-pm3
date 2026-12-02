#!/usr/bin/env python3
"""生成隐藏区回填的下一轮待复核清单（HTML）。

来源：hidden_seg_map 中 skip_reason ∈ {low-score, pair-suspect, overlong, encode-fail}。
与 checklist.html（已填 559 段的实机核对）配套，构成本轮的人工复核工作量。

用法：python tools/make_review_checklist.py
"""
from __future__ import annotations

import html
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "work/hidden-align/verify/review.html"

# ESC 控制码：菜单开 \x1b[NN / 菜单关 \x1b] / 装饰 \x1b#NN / 宏 \x1b%MACRO / 命令+参数（d/f/等）——只剥控制码本身，保留菜单内的可见文字
ESC_RE = re.compile(r"\x1b(?:\[\d*|\]|#[0-9A-Fa-f]{0,2}|%[A-Za-z0-9_]*|[A-Za-z][0-9,;.\-]*)")


def show(t: str) -> str:
    t = ESC_RE.sub("", t)
    t = html.escape(t.replace("\n", "<br>"))
    return t.replace("&lt;br&gt;", "<br>")


def bytes_len(t: str) -> int:
    return len(t.encode("cp932", "replace"))


def main() -> None:
    con = sqlite3.connect(ROOT / "data/text/pm_text.sqlite3")
    rows = con.execute(
        """
        SELECT m.skip_reason, m.container_idx, m.kept_idx, hf.xp_file,
               m.status, m.score, m.ja_text, m.zh_hant
        FROM hidden_seg_map m JOIN hidden_files hf ON hf.container_idx = m.container_idx
        WHERE m.skip_reason IN ('low-score','pair-suspect','overlong','encode-fail')
        ORDER BY m.container_idx, m.kept_idx
        """
    ).fetchall()

    # —— 低分 / 超长 / 缺字：按唯一 (ja,zh) 合并副本 ——
    def dedup(reason):
        seen = {}
        for r in rows:
            if r[0] != reason:
                continue
            key = (r[6], r[7])
            if key in seen:
                seen[key]["conts"].add(r[1])
                seen[key]["n"] += 1
                seen[key]["max_score"] = max(seen[key]["max_score"], r[5])
            else:
                seen[key] = {"ja": r[6], "zh": r[7], "conts": {r[1]},
                             "n": 1, "xp": r[3], "status": r[4], "max_score": r[5]}
        return list(seen.values())

    low = dedup("low-score")
    low.sort(key=lambda v: (-v["max_score"], v["ja"]))
    over = dedup("overlong")
    over.sort(key=lambda v: -(bytes_len(v["zh"]) - bytes_len(v["ja"])))
    encf = dedup("encode-fail")

    # —— 配对存疑：按容器分组（只列有拟译文的段；dc-only 无译文，无需复核）——
    ps = defaultdict(list)
    ps_dc_only = defaultdict(int)
    for r in rows:
        if r[0] != "pair-suspect":
            continue
        if not (r[7] or "").strip():
            ps_dc_only[r[1]] += 1
            continue
        ps[(r[1], r[3])].append(r)
    ps_items = []
    for (ci, xp), rs in sorted(ps.items()):
        seen = {}
        for r in rs:
            key = (r[6], r[7])
            if key not in seen:
                seen[key] = {"ja": r[6], "zh": r[7], "status": r[4], "score": r[5]}
        ps_items.append({"ci": ci, "xp": xp, "n": len(rs),
                         "uniq": len(seen), "pairs": sorted(seen.values(), key=lambda v: v["ja"])})

    def conts_label(v):
        cs = sorted(v["conts"])
        return f"{v['n']} 处副本" if v["n"] > 1 else f"#{cs[0]}"

    def row(idx, v, kind, extra=""):
        chip = ""
        if kind == "ps":
            chip = '<span class="chip">配对可能错位</span>'
        note = extra
        return f"""
      <tr data-text="{html.escape(v['ja'] + v['zh']).lower()}">
        <td class="idx">{idx}</td>
        <td class="ja">{show(v['ja'])}</td>
        <td class="zh">{show(v['zh'])}{chip}{note}</td>
        <td class="loc">{conts_label(v) if kind != 'ps' else '#' + str(v.get('ci', ''))}</td>
        <td class="pick">
          <button class="ok" data-k="{kind}-{idx}">对</button>
          <button class="bad" data-k="{kind}-{idx}">不对</button>
          <button class="skip" data-k="{kind}-{idx}">待定</button>
        </td>
      </tr>"""

    secs = []
    # ① 低分
    trs = "".join(row(i + 1, v, "low") for i, v in enumerate(low))
    secs.append(f"""
  <section id="low">
    <h2>① 低分段：有 XP 译文但自动证据不足 <span class="cnt">{len(low)} 组 / 561 段</span></h2>
    <p class="hint">抽样约 8 成正确（多为共享个别词导致分数偏低）。判「对」的项我会放宽阈值填入镜像；判「不对」的会进修复列表。</p>
    <table><thead><tr><th>#</th><th>日文原文</th><th>拟用译文</th><th>出现</th><th>判定</th></tr></thead>
    <tbody>{trs}</tbody></table>
  </section>""")

    # ② 配对存疑容器
    body = []
    skipped_ps = sorted(ps_dc_only.items())
    for gi, it in enumerate(ps_items):
        trs = "".join(row(f"{gi}-{j}", v, "ps") for j, v in enumerate(it["pairs"]))
        body.append(f"""
    <div class="sub">
      <h3>容器 #{it['ci']} ↔ {html.escape(it['xp'])} <span class="cnt">{it['n']} 段 / {it['uniq']} 组</span></h3>
      <p class="hint">此容器与 XP 文件的配对证据不足（可验证匹配 &lt; 5 段），整组译文可能整体错位——先判断下面几对「日文↔中文」语义是否成套。</p>
      <table><thead><tr><th>#</th><th>日文原文</th><th>拟用译文</th><th>容器</th><th>判定</th></tr></thead>
      <tbody>{trs}</tbody></table>
    </div>""")
    ps_note = ""
    if skipped_ps:
        ps_note = ('<p class="hint">另有无 XP 对应、无需复核的段：'
                   + "、".join(f"#{c} {n} 段" for c, n in skipped_ps)
                   + "（多为调试/库容器，如 #88 EVX(Lib)）。</p>")
    secs.append(f"""
  <section id="ps">
    <h2>② 配对存疑容器 <span class="cnt">{len(ps_items)} 容器 / {sum(len(i['pairs']) for i in ps_items)} 组</span></h2>
    <p class="hint">教训：商店（#75）曾以结构分 0.76 错配到比赛文件。这里每容器先抽查 2-3 对，成套才判「对」，之后我按容器放宽准入重跑。</p>
    {ps_note}
    {''.join(body)}
  </section>""")

    # ③ 超长
    trs = ""
    for i, v in enumerate(over):
        b_zh, b_ja = bytes_len(v["zh"]), bytes_len(v["ja"])
        note = f'<div class="note">超 {b_zh - b_ja} 字节（日文 {b_ja}B / 中文 {b_zh}B），需精简译文</div>'
        trs += row(i + 1, v, "ov", note)
    secs.append(f"""
  <section id="ov">
    <h2>③ 超长段：译文放不进原段长度 <span class="cnt">{len(over)} 组 / 79 段</span></h2>
    <p class="hint">等长回填的硬约束。判「对」表示按原样精简后填入（我来改写压缩）；判「不对」则直接弃用该译文。</p>
    <table><thead><tr><th>#</th><th>日文原文</th><th>拟用译文</th><th>出现</th><th>判定</th></tr></thead>
    <tbody>{trs}</tbody></table>
  </section>""")

    # ④ 缺字
    trs = "".join(row(i + 1, v, "ef") for i, v in enumerate(encf))
    secs.append(f"""
  <section id="ef">
    <h2>④ 编码缺字 <span class="cnt">{len(encf)} 组</span></h2>
    <p class="hint">译文含字库没有的字形（鍊/徵/碰/閒/稅/佈等），需补字库或改词。</p>
    <table><thead><tr><th>#</th><th>日文原文</th><th>拟用译文</th><th>出现</th><th>判定</th></tr></thead>
    <tbody>{trs}</tbody></table>
  </section>""")

    total = len(low) + sum(len(i["pairs"]) for i in ps_items) + len(over) + len(encf)
    nav = "".join(f'<a href="#{s}">{{t}}</a>' for s in [])
    doc = f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PM3 隐藏区回填 · 下一轮待复核清单</title>
<style>
  :root {{ --bg:#f6f7f9; --card:#fff; --ink:#1b1f24; --sub:#5c6672; --line:#e3e6ea;
          --ok:#1a7f4b; --bad:#c0392b; --skip:#8a6d3b; --accent:#2d5be3; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:28px 32px 80px; background:var(--bg); color:var(--ink);
         font:15px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif; }}
  h1 {{ font-size:24px; margin:0 0 6px; }}
  .meta {{ color:var(--sub); font-size:13px; }}
  .bar {{ position:sticky; top:0; z-index:5; background:rgba(246,247,249,.94);
          backdrop-filter:blur(6px); padding:12px 0; border-bottom:1px solid var(--line); margin:16px 0 8px; }}
  .bar input {{ width:280px; padding:7px 10px; border:1px solid var(--line); border-radius:8px; font-size:14px; }}
  .prog {{ display:inline-block; margin-left:14px; font-size:13px; color:var(--sub); }}
  .prog b {{ color:var(--ink); }}
  nav {{ font-size:13px; margin:6px 0 18px; }}
  nav a {{ color:var(--accent); text-decoration:none; }}
  section {{ background:var(--card); border:1px solid var(--line); border-radius:12px;
             padding:16px 18px; margin:0 0 18px; }}
  h2 {{ font-size:17px; margin:0 0 4px; }}
  h3 {{ font-size:15px; margin:14px 0 4px; }}
  .cnt {{ font-size:12px; color:var(--sub); font-weight:400; margin-left:6px; }}
  .hint {{ color:var(--sub); font-size:13px; margin:0 0 12px; }}
  .sub {{ border-top:1px dashed var(--line); margin-top:14px; padding-top:6px; }}
  table {{ width:100%; border-collapse:collapse; font-size:14px; }}
  th {{ text-align:left; font-weight:600; color:var(--sub); font-size:12px;
        border-bottom:1px solid var(--line); padding:6px 8px; }}
  td {{ border-bottom:1px solid #f0f2f4; padding:8px; vertical-align:top; }}
  td.idx {{ width:34px; color:var(--sub); }}
  td.ja {{ width:34%; color:var(--sub); font-size:13px; }}
  td.zh {{ width:36%; font-weight:500; }}
  td.loc {{ width:90px; font-size:12px; color:var(--sub); }}
  td.pick {{ width:150px; white-space:nowrap; }}
  .note {{ font-size:12px; color:#a86b00; background:#fff8e6; border-radius:6px;
           padding:3px 7px; margin-top:5px; display:inline-block; }}
  .chip {{ font-size:11px; color:#b3261e; background:#fdecea; border-radius:6px;
           padding:2px 6px; margin-left:6px; }}
  button {{ font:inherit; font-size:12px; padding:4px 9px; border-radius:6px; cursor:pointer;
            border:1px solid var(--line); background:#fff; color:var(--sub); }}
  button.ok.on {{ background:#e6f6ec; border-color:var(--ok); color:var(--ok); font-weight:600; }}
  button.bad.on {{ background:#fdecea; border-color:var(--bad); color:var(--bad); font-weight:600; }}
  button.skip.on {{ background:#f7efe2; border-color:var(--skip); color:var(--skip); font-weight:600; }}
  tr.done {{ background:#fafbfc; }}
  footer {{ color:var(--sub); font-size:12px; margin-top:24px; }}
</style></head><body>
<h1>PM3 隐藏区回填 · 下一轮待复核清单</h1>
<div class="meta">上一轮已填 559 段（83 组）已实机确认。本清单是剩余可复核量：{total} 组。注：配对存疑 725 段中 {sum(ps_dc_only.values())} 段本就没有 XP 译文（dc-only，含 #88 调试库等），无需复核；另有 6222 段无 XP 对应需新翻译，不在此列。</div>
<div class="bar">
  <input id="q" placeholder="搜索日文或中文…">
  <span class="prog">对 <b id="n-ok">0</b> / 不对 <b id="n-bad">0</b> / 待定 <b id="n-skip">0</b> / 共 <b>{total}</b> 组</span>
  <button id="exp" style="margin-left:14px">⬇ 导出判定</button>
</div>
<div id="expbox" style="display:none;margin:10px 0;">
  <textarea id="expjson" style="width:100%;height:150px;font-family:monospace;font-size:12px;
    border:1px solid var(--line);border-radius:8px;padding:8px;"></textarea>
  <p class="hint">全选上面的文本复制后直接发给 AI 即可。</p>
</div>
<nav><a href="#low">① 低分段</a> · <a href="#ps">② 配对存疑</a> · <a href="#ov">③ 超长</a> · <a href="#ef">④ 缺字</a></nav>
{''.join(secs)}
<footer>勾选保存在本机浏览器（localStorage）。全部判完后把文件标记告诉我，我按判定批量回填/修复（低分→放宽阈值；配对存疑→按容器准入；超长→自动精简重写）。</footer>
<script>
const KEY='pm3-review-v1';
const state=JSON.parse(localStorage.getItem(KEY)||'{{}}');
function save(){{ localStorage.setItem(KEY, JSON.stringify(state)); }}
function paint(){{
  document.querySelectorAll('button.ok').forEach(b=>b.classList.toggle('on', state[b.dataset.k]==='ok'));
  document.querySelectorAll('button.bad').forEach(b=>b.classList.toggle('on', state[b.dataset.k]==='bad'));
  document.querySelectorAll('button.skip').forEach(b=>b.classList.toggle('on', state[b.dataset.k]==='skip'));
  document.querySelectorAll('tr[data-text]').forEach(tr=>{{
    const k=tr.querySelector('button').dataset.k;
    tr.classList.toggle('done', !!state[k]);
  }});
  const v=Object.values(state);
  document.getElementById('n-ok').textContent=v.filter(x=>x==='ok').length;
  document.getElementById('n-bad').textContent=v.filter(x=>x==='bad').length;
  document.getElementById('n-skip').textContent=v.filter(x=>x==='skip').length;
}}
document.addEventListener('click',e=>{{
  const b=e.target.closest('button'); if(!b||!b.dataset.k) return;
  const k=b.dataset.k, val=b.classList.contains('ok')?'ok':(b.classList.contains('bad')?'bad':'skip');
  state[k] = state[k]===val ? null : val;
  if(!state[k]) delete state[k];
  save(); paint();
}});
document.getElementById('q').addEventListener('input',e=>{{
  const q=e.target.value.trim().toLowerCase();
  document.querySelectorAll('tr[data-text]').forEach(tr=>{{
    tr.style.display = !q || tr.dataset.text.includes(q) ? '' : 'none';
  }});
}});
paint();
document.getElementById('exp').addEventListener('click',()=>{{
  const out=[];
  document.querySelectorAll('tr[data-text]').forEach(tr=>{{
    const btn=tr.querySelector('button'); if(!btn) return;
    const k=btn.dataset.k, v=state[k];
    if(!v) return;
    const ja=tr.querySelector('td.ja').textContent.trim();
    const zh=tr.querySelector('td.zh').textContent.trim();
    out.push({{k,v,ja,zh}});
  }});
  const box=document.getElementById('expbox');
  const ta=document.getElementById('expjson');
  ta.value=JSON.stringify(out);
  box.style.display='block';
  ta.focus(); ta.select();
  if(navigator.clipboard) navigator.clipboard.writeText(ta.value).catch(()=>{{}});
}});
</script>
</body></html>"""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(doc, encoding="utf-8")
    print("写出", OUT, f"（{total} 组 / {len(rows)} 段）")


if __name__ == "__main__":
    sys.exit(main())
