#!/usr/bin/env python3
"""生成隐藏区回填的实机核对清单（HTML）。

输入 work/hidden-align/verify/checklist.csv（verify_applied_segments.py 产出），
按屏幕分组、合并 46 个职业文件里的重复副本，输出可直接勾选的 HTML。

用法：python tools/make_verify_checklist.py
"""
from __future__ import annotations

import csv
import html
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "work/hidden-align/verify/checklist.html"

# 容器 → (分组, 画面说明)
GROUPS = [
    ("main", "① 育成主画面：状态栏与学习菜单", "开新游戏或读档后进入育成画面，看顶部/底部状态栏与「学习」菜单",
     range(0, 47)),
    ("shop", "② 商店与道具", "去商店（或道具一览）看商品名",
     {47, 80}),
    ("status", "③ 状态画面（_Z）", "状态/服装/职业一览",
     {99}),
    ("config", "④ 配置画面", "选项 → 语音模式（只有声音 / 文字和声音）",
     {90}),
    ("report", "⑤ 成长报告", "结局后或年度报告，看身高/体重/能力值增减",
     {94}),
    ("sched", "⑥ 日程 / 生日设定", "开新游戏设定生日；或日程画面（时间回溯确认）",
     {74, 53}),
    ("ending", "⑦ 结局相关", "结局画面/结局一览",
     {91, 89, 43, 44, 28}),
    ("story", "⑧ 剧情台词抽查", "对应打工/课程/事件触发",
     {48, 58, 50, 65, 46, 76, 81, 56, 57, 59, 60, 63, 66, 67, 68, 72, 73, 84, 87, 49, 51, 52, 33, 13, 55, 79}),
    ("debug", "⑨ 调试画面（实机可能看不到）", "PCCTEST/TEST 类容器，正常流程不出现",
     {69, 62}),
]
CONTAINER_GROUP = {}
for gid, _, _, conts in GROUPS:
    for c in conts:
        CONTAINER_GROUP[c] = gid

# 需要留意的手工标注（按日文原文）
NOTES = {
    "       所持金  ‥‥ ": "「‥‥」列可能比原版左移 2 列，看数值列是否整齐",
    " \u3000娘の誕生日  ": "左边距来自 XP，可能比原版左移，看整行是否偏",
    "\u3000アニメ ": "空格为半角/全角混用，看是否对齐",
    " 項目を選んでください。": "居中提示，看是否仍在框内居中",
    "家紋入りのテーブルクロス": "字面较长（10 字），看是否超框",
    "『ああ、教祖様！』って。": "译文『啊∼∼！教祖！』语感存疑，读起来是否自然",
    "が病や貧困に苦しんでいるかを。": "日文是半句（承接上一段），译文也应是半句",
    " \x1b[01さくら祭に参加する": "菜单两行，看两行是否都完整、未被裁切",
}

# ESC 控制码：菜单开 \x1b[NN / 菜单关 \x1b] / 装饰 \x1b#NN / 宏 \x1b%MACRO / 命令+参数（d/f/等）——只剥控制码本身，保留菜单内的可见文字
ESC_RE = re.compile(r"\x1b(?:\[\d*|\]|#[0-9A-Fa-f]{0,2}|%[A-Za-z0-9_]*|[A-Za-z][0-9,;.\-]*)")


def show(t: str) -> str:
    t = ESC_RE.sub("", t)
    t = t.replace("\n", "<br>")
    t = html.escape(t)
    return t.replace("&lt;br&gt;", "<br>")


def main() -> None:
    rows = list(csv.DictReader(open(ROOT / "work/hidden-align/verify/checklist.csv", encoding="utf-8")))
    uniq = {}
    for r in rows:
        key = (r["ja_text"], r["zh_hant"])
        if key in uniq:
            uniq[key]["copies"] += 1
            uniq[key]["conts"].add(int(r["container_idx"]))
        else:
            uniq[key] = {"ja": r["ja_text"], "zh": r["zh_hant"], "copies": 1,
                         "conts": {int(r["container_idx"])}, "verdict": r["verdict"],
                         "flags": r["flags"], "xp": r["xp_file"]}

    grouped = defaultdict(list)
    for v in uniq.values():
        gid = CONTAINER_GROUP.get(min(v["conts"]), "debug")
        note = ""
        for ja_key, n in NOTES.items():
            if v["ja"].startswith(ja_key):
                note = n
                break
        v["note"] = note
        grouped[gid].append(v)

    total = sum(len(v) for v in grouped.values())
    sec_html = []
    for gid, title, hint, _ in GROUPS:
        items = grouped.get(gid, [])
        if not items:
            continue
        items.sort(key=lambda v: (-v["copies"], v["ja"]))
        trs = []
        for i, v in enumerate(items):
            idx = f"{gid}-{i}"
            copies = f"{v['copies']} 处副本" if v["copies"] > 1 else "1 处"
            note = f'<div class="note">⚠ {html.escape(v["note"])}</div>' if v["note"] else ""
            trs.append(f"""
      <tr data-text="{html.escape(v['ja'] + v['zh']).lower()}">
        <td class="idx">{i + 1}</td>
        <td class="ja">{show(v['ja'])}</td>
        <td class="zh">{show(v['zh'])}{note}</td>
        <td class="loc">{copies}</td>
        <td class="pick">
          <button class="ok" data-k="{idx}">对</button>
          <button class="bad" data-k="{idx}">不对</button>
        </td>
      </tr>""")
        sec_html.append(f"""
  <section id="{gid}">
    <h2>{html.escape(title)} <span class="cnt">{len(items)} 项</span></h2>
    <p class="hint">{html.escape(hint)}</p>
    <table>
      <thead><tr><th>#</th><th>日文原文</th><th>期望显示</th><th>出现</th><th>判定</th></tr></thead>
      <tbody>{''.join(trs)}
      </tbody>
    </table>
  </section>""")

    nav = " · ".join(f'<a href="#{gid}">{html.escape(t)}</a>'
                     for gid, t, _, _ in GROUPS if grouped.get(gid))

    doc = f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PM3 隐藏区回填实机核对清单</title>
<style>
  :root {{ --bg:#f6f7f9; --card:#fff; --ink:#1b1f24; --sub:#5c6672; --line:#e3e6ea;
          --ok:#1a7f4b; --bad:#c0392b; --accent:#2d5be3; }}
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
  .cnt {{ font-size:12px; color:var(--sub); font-weight:400; margin-left:6px; }}
  .hint {{ color:var(--sub); font-size:13px; margin:0 0 12px; }}
  table {{ width:100%; border-collapse:collapse; font-size:14px; }}
  th {{ text-align:left; font-weight:600; color:var(--sub); font-size:12px;
        border-bottom:1px solid var(--line); padding:6px 8px; }}
  td {{ border-bottom:1px solid #f0f2f4; padding:8px; vertical-align:top; }}
  td.idx {{ width:34px; color:var(--sub); }}
  td.ja {{ width:34%; color:var(--sub); font-size:13px; }}
  td.zh {{ width:38%; font-weight:500; }}
  td.loc {{ width:90px; font-size:12px; color:var(--sub); }}
  td.pick {{ width:110px; white-space:nowrap; }}
  .note {{ font-size:12px; color:#a86b00; background:#fff8e6; border-radius:6px;
           padding:3px 7px; margin-top:5px; display:inline-block; }}
  button {{ font:inherit; font-size:12px; padding:4px 9px; border-radius:6px; cursor:pointer;
            border:1px solid var(--line); background:#fff; color:var(--sub); }}
  button.ok.on {{ background:#e6f6ec; border-color:var(--ok); color:var(--ok); font-weight:600; }}
  button.bad.on {{ background:#fdecea; border-color:var(--bad); color:var(--bad); font-weight:600; }}
  tr.done {{ background:#fafbfc; }}
  footer {{ color:var(--sub); font-size:12px; margin-top:24px; }}
</style></head><body>
<h1>PM3 隐藏区回填 · 实机核对清单</h1>
<div class="meta">镜像 <code>out/pm3-hant-ui-dev/c-ui-labels</code> · 559 段填入 / 83 组唯一文本（46 个职业文件各带一份相同标签副本）</div>
<div class="bar">
  <input id="q" placeholder="搜索日文或中文…">
  <span class="prog">已确认 <b id="n-ok">0</b> / 对不上 <b id="n-bad">0</b> / 共 <b>{total}</b> 组</span>
  <button id="exp" style="margin-left:14px">⬇ 导出判定</button>
</div>
<div id="expbox" style="display:none;margin:10px 0;">
  <textarea id="expjson" style="width:100%;height:150px;font-family:monospace;font-size:12px;
    border:1px solid var(--line);border-radius:8px;padding:8px;"></textarea>
  <p class="hint">全选上面的文本复制后直接发给 AI 即可。</p>
</div>
<nav>{nav}</nav>
{''.join(sec_html)}
<footer>勾选状态保存在本机浏览器（localStorage）。标 ⚠ 的是排版/语感需要特别看的项；点「不对」的项请记下编号，便于回到数据库改。</footer>
<script>
const KEY='pm3-verify-v1';
const state=JSON.parse(localStorage.getItem(KEY)||'{{}}');
function save(){{ localStorage.setItem(KEY, JSON.stringify(state)); }}
function paint(){{
  document.querySelectorAll('button.ok').forEach(b=>b.classList.toggle('on', state[b.dataset.k]==='ok'));
  document.querySelectorAll('button.bad').forEach(b=>b.classList.toggle('on', state[b.dataset.k]==='bad'));
  document.querySelectorAll('tr[data-text]').forEach(tr=>{{
    const k=tr.querySelector('button').dataset.k;
    tr.classList.toggle('done', !!state[k]);
  }});
  const v=Object.values(state);
  document.getElementById('n-ok').textContent=v.filter(x=>x==='ok').length;
  document.getElementById('n-bad').textContent=v.filter(x=>x==='bad').length;
}}
document.addEventListener('click',e=>{{
  const b=e.target.closest('button'); if(!b||!b.dataset.k) return;
  const k=b.dataset.k, val=b.classList.contains('ok')?'ok':'bad';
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
    print("写出", OUT, f"（{total} 组唯一文本）")


if __name__ == "__main__":
    main()
