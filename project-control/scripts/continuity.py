"""Read-only snapshot transfer and version-aware, redacted incident references."""
import json,sqlite3,re,contextlib
from core import check,stamp,sha,dump,Path,local,Project,atomic
import mission

def snapshot(root):
    root=root.resolve()
    db=root/'.control/data.sqlite'
    check(db.is_file() and db.resolve()==db,'无有效项目库')
    with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as con:
        con.execute('BEGIN')
        s=json.loads(con.execute('select data from state').fetchone()[0])
        events=[(seq,op,sha(detail.encode())) for seq,op,detail in con.execute('select seq,op,detail from log order by seq')]
    check(s['version'] in ('2.0.0-rc.2','2.0.0-rc.3','2.0.0-rc.3.1','2.0.0-rc.9','2.0.0-rc.10','2.0.0-rc.18','2.0.0-rc.24','2.0.0-rc.25','2.0.0-rc.26','2.0.0-rc.34','2.0.0-rc.35','2.0.0-rc.36','2.0.0-rc.37','2.0.0-rc.38','2.0.0-rc.39','2.0.0-rc.40','2.0.0-rc.41','2.0.0-rc.42','2.0.0-rc.48','2.0.0-rc.54') and s['root']==str(root),'源版本或路径不支持')
    check([x[0] for x in events]==list(range(1,s['seq']+1)),'源事件缺口')
    check(not s.get('journal') and not s.get('window') and not any(a['state']=='执行中' for a in s['attempts'].values()),'源工程未静止')
    check(s['head'] and stamp(root,s['head'])==s['head'],'源工程缺少稳定版本')
    check(s['rounds'] and (s['rounds'][-1].get('published') or s['rounds'][-1]['state'] in ('已回退','已放弃')),'存在未收尾轮次')
    rounds=[dict(rev=r['rev'],plan=r['hash'],version=r.get('versionId'),rolledBack=bool(r.get('rolledBack')),modules={k:t['module'] for k,t in r['plan']['tasks'].items()}) for r in s['rounds']]
    return dict(project=s['project'],version=s['versionId'],files=s['head'],events=events,rounds=rounds,source=s['version'])

def inherit(c,root,expected):
    check(not root.resolve().is_relative_to(c.root) and not c.root.is_relative_to(root.resolve()),'必须分开源与目标')
    snap=snapshot(root)
    check(mission.digest(snap)==expected,'源快照变化')
    with c.tx('继承只读历史') as s:
        check(s.get('mission') and not s['rounds'] and not s.get('origin') and not s.get('window'),'仅限新建目标工程')
        check(stamp(c.root,snap['files'])==snap['files'],'请核对已复制文件，目标与源不一致')
        check(mission.digest(snapshot(root))==expected,'迁移时源工程变化')
        s.update(origin=snap,head=snap['files'],versionId=snap['version'])
        s.pop('exam',None)
        s['_detail']=dict(origin=snap['project'],hash=expected,version=snap['version'])
    return expected

def diagnose(s,event):
    check(set(event)=={'version','module','code','trace','source'},'仅接受脱敏索引字段')
    check(all(isinstance(x,str) and re.fullmatch('[A-Za-z0-9_.-]{1,80}',x) for x in event.values()),'索引字段只允许短标识')
    r=next((r for r in s['rounds'] if r.get('versionId')==event['version'] and r.get('published')),None)
    tasks=[] if not r else [k for k,t in r['plan']['tasks'].items() if t['module']==event['module']]
    tickets=[a['ticket'] for a in s['attempts'].values() if tasks and a['rev']==r['rev'] and a['task'] in tasks]
    return dict(index=event,revision=r['rev'] if tasks else None,related=tickets,assessment='仅关联版本，根因待查' if tickets else '无可核对变更')

def incident(c,event):
    with c.tx('运行排障索引') as s:
        item=diagnose(s,event)
        uid=mission.digest(event)
        check(uid not in s.setdefault('incidents',{}),'重复索引')
        s['incidents'][uid]=item
        s['_detail']=item
        return item

def tables(s):
    result={}
    if s.get('mission'):
        m=mission.brief(s)
        result['长期目标']=[['项目方向','验收目标','最近合入','当前认知核对']]+[[m['goal'],k+' · '+v,m['lastIntegrated'].get(k,'未覆盖'),'已通过' if m['reviewed'] else '待核对'] for k,v in m['outcomes'].items()]
        result['体验记录']=[['轮次','视觉','操作','依据']]+[[r['rev'],r['review']['visual'],r['review']['controls'],r['review']['ref']] for r in s['rounds'] if r.get('review')]
    if s.get('incidents'):
        result['运行索引']=[['错误码','版本','模块','追踪号','日志入口','关联派单']]+[[*(v['index'][k] for k in ('code','version','module','trace','source')),','.join(v['related']) or '待核实'] for v in s['incidents'].values()]
    if s.get('origin'):
        result['继承历史']=[['原项目','轮次','版本','计划摘要指纹']]+[[s['origin']['project'],r['rev'],r.get('version') or '未合入',r['plan']] for r in s['origin']['rounds']]
    return result

