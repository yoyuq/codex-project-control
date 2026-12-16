"""Project snapshot. python -B overview42.py STATE OUT.html [usage.json]"""
import sys,json,sqlite3,html,hashlib
from pathlib import Path
from contextlib import closing
def h(x):return html.escape(str(x))
def read(p):return json.loads(p.read_text('utf-8-sig'))
def render(d,out,meter=None):
    p=read(d/'plan.json')
    with closing(sqlite3.connect((d/'state.db').resolve().as_uri()+'?mode=ro',uri=True)) as con:
        con.execute('BEGIN')
        s=json.loads(con.execute('select data from state where id=1').fetchone()[0])
        rows=con.execute('select data,hash from events order by seq').fetchall()
    prev=s['lock'];events=[]
    for i,(raw,digest) in enumerate(rows,1):
        x=json.loads(raw)
        if x['parent']!=prev or x['seq']!=i or hashlib.sha256(raw.encode()).hexdigest()!=digest:raise ValueError('event chain')
        events.append(x);prev=digest
    if len(events)!=s['seq']:raise ValueError('event count')
    tasks=p['tasks'];done=s['done'];n=len(done);total=len(tasks)
    active=((s.get('active') or {}).get('card') or {}).get('id')
    brief=read(d/'brief.json') if (d/'brief.json').exists() else {}
    page="""<!doctype html><html lang=zh-CN><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1"><title>项目总览 · RC42</title>
<style>*{box-sizing:border-box}body{margin:auto;background:#f4f5f0;color:#18332f;font:15px/1.7 system-ui;max-width:1140px;padding:24px;overflow-wrap:anywhere}header{background:#113d37;color:white;padding:28px;border-radius:20px}h1{margin:10px 0;font-size:clamp(23px,4vw,36px)}small,summary{color:#537069}header small{color:#bfe2d4}progress{accent-color:#efbf64;width:100%}article,section{border:1px solid #d7ded6;background:white;border-radius:14px;padding:18px;margin:9px 0}b{color:#00765e}summary{cursor:pointer}input{width:100%;padding:12px;border:1px solid #c6d4cd;border-radius:10px;font:inherit}div{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(340px,100%),1fr));gap:10px}strong{font-size:25px}li{padding:5px}code{font-size:13px}details{margin-top:7px}label{display:block;margin:15px 0}em{font-style:normal;color:#9c5316}</style>"""
    page+=f"<header><small>RC42　/　项目快照　·　{h(p['commit'][:10])}　·　{h(events[-1]['at'][:19])} UTC</small><h1>{h(p['title'])}</h1>验收 {n} / {total}　 ·　任期 {s['epoch']}　 ·　负责人 {h(s.get('lead') or '初始任期')}　 ·　{len(events)} 条事件<br><progress value={n} max={total}></progress></header>"
    page+='<section><b>项目约束</b>　'+h(' · '.join(p['invariants']))+'<br>排序偏好　'+h(p.get('priority',''))+'<br>归档方式　'+h(brief.get('engine','未生成'))+'　摘要截至事件 '+h(brief.get('status',{}).get('seq','—'))+'<details><summary>交接分类与提示（需核实）</summary>'+h(brief.get('sections',{}))+'<br>'+h(brief.get('alerts',[]))+'</details></section>'
    if meter:
        u=read(meter);page+='<h2>项目会话用量</h2><div>'
        for name,r in u['arms'].items():
            page+=f"<article>{h(name)}　·　{r['all']['sessions']} 会话<br><strong>{r['all']['total']:,}</strong> Token<br>总控 {r['controller']['total']:,}（{r['management']:.1%}）　执行 {r['workers']['total']:,}</article>"
        page+=f"</div>共用研究会话另计 {u['outer']['total']:,} Token。缓存已含在输入中。<details><summary>会话明细</summary>"
        for a in u['tree']['children']:
            for t in [a]+a['children']:page+=f"<code>{h(t['name'])} · {h(t['sid'])} · {t['usage']['total']:,}</code><br>"
        page+='</details>'
    page+='<h2>模块与依赖</h2><label>检索模块、负责人、路径或事件<input type=search placeholder="例如 admin 或 revision" oninput="for(const el of document.querySelectorAll(\'[data-row]\'))el.hidden=!el.textContent.toLowerCase().includes(this.value.toLowerCase())"></label><div>'
    for k,t in sorted(tasks.items(),key=lambda kv:next((j for j,x in enumerate(events) if x.get('id')==kv[0]),999999)):
        r=done.get(k,{});owner=next((x['owner'] for x in reversed(events) if x.get('id')==k and x.get('owner')),'—')
        state='已验收' if r else '处理中' if k==active else '就绪' if set(t['deps'])<=done.keys() else '等待依赖'
        page+=f"<article data-row><b>{h(t['module'])} / {h(k)}</b>　{state}<br>负责人 {h(owner)}　·　依赖 {h(', '.join(t['deps']) or '无')}<p>{h(r.get('note',t['goal']))}</p><details><summary>目标、写入范围和验收证据</summary>{h(t['goal'])}<br>{h(t['checks'])}<br><code>"+'<br>'.join(map(h,t['writes']))+'</code>'
        if r:
            f=d/r['proofName']
            if f.resolve().parent!=d.resolve() or f.suffix!='.log' or f.is_symlink():raise ValueError('proof path')
            data=f.read_bytes()
            if hashlib.sha256(data).hexdigest()!=r['proof']:raise ValueError('proof changed')
            page+='<p>'+h(f.name)+'<br>'+h(r['proof'])+'</p>'+'<br>'.join(h(line) for line in data.decode('utf8','replace').splitlines() if line.startswith(('Ran ','OK','FAILED')))
        page+='</details></article>'
    page+='</div><h2>事件追溯</h2><section>'
    for x in reversed(events):
        page+=f"<details data-row><summary>#{x['seq']}　{h(x['at'][11:19])}　<b>{h(x['event'])}</b>　{h(x.get('id',''))}　{h(x.get('owner',''))}　{h(x.get('via',''))}</summary><code>{h(json.dumps(x,ensure_ascii=False))}</code></details>"
    out.write_text(page+'</section><small>本地快照 · 校验事件链和完成凭证，最终工程状态以 verify 为准。</small></html>',encoding='utf8')
if __name__=='__main__':render(*map(Path,sys.argv[1:]))

