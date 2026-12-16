"""Derive accepted architecture from versioned plans. Never execute project code."""
from core import check,ident,local,dump,sha,summarize
import json,re,posixpath
from collections import defaultdict

def catalog(s):
    modules={}
    links={}
    owners={}
    for r in s['rounds']:
        if not r.get('published') or r.get('rolledBack'):continue
        p=r['plan']
        for t in p['tasks'].values():
            m=t['module']
            d=modules.setdefault(m,{k:set() for k in ('reads','writes','tests','contracts','up')})
            for k in ('reads','writes','tests','contracts'):d[k].update(t.get(k,[]))
            d['up'].update(p['tasks'][k]['module'] for k in t['deps'])
            d['up'].discard(m)
            for f in t['writes']:owners[f.casefold()]=m
        links.update(p.get('links',{}))
    for key,v in links.items():
        for m in [v['provider'],*v['consumers']]:
            modules[m]['contracts'].add(key)
        for m in v['consumers']:modules[m]['up'].add(v['provider'])
    for m,d in modules.items():
        for f in d['reads']:
            other=owners.get(f.casefold())
            if other and other!=m:d['up'].add(other)
    return modules,links,owners

def closure(modules,start):
    found=set(start)
    while True:
        more={m for m,d in modules.items() if d['up'] & found}-found
        if not more:return sorted(found)
        found.update(more)

def impact(s,files):
    mods,links,_=catalog(s)
    keys={f.casefold() for f in files}
    direct={m for m,d in mods.items() if any(f.casefold() in keys for f in d['reads']|d['writes'])}
    affected=closure(mods,direct)
    return dict(direct=sorted(direct),affected=affected,
                contracts=sorted(k for k,v in links.items() if v['provider'] in affected),
                tests=sorted({f for m in affected for f in mods[m]['tests']}))

def contract_guard(s,p):
    mods,existing,owners=catalog(s)
    tasks=p['tasks']
    known=set(mods)|{t['module'] for t in tasks.values()}
    check(len(known)==len({m.casefold() for m in known}),'模块大小写冲突')
    links=dict(existing)
    check(isinstance(p.get('links',{}),dict),'links 应为对象')
    for k,v in p.get('links',{}).items():
        ident(k)
        check(isinstance(v,dict) and set(v)=={'provider','consumers','rule','tests'},'契约字段错误')
        a,b=v['provider'],v['consumers']
        check(a in known and isinstance(b,list) and b and set(b)<=known-{a},'契约端点无效')
        check(isinstance(v['rule'],str) and 0<len(v['rule'].strip())<=240,'缺契约规则或过长')
        check(isinstance(v['tests'],list) and v['tests'] and all(isinstance(f,str) for f in v['tests']),'缺契约测试')
        if k in existing and existing[k]!=v:
            check(p['risk'] in ('破坏兼容','迁移','高') and p.get('decision'),'修订既有契约需高风险复核、决策和回退')
            check(a==existing[k]['provider'] and set(b)>=set(existing[k]['consumers']),'禁止静默移除契约端点')
        links[k]=v
    for f in ('decision','incident'):
        if f in p:check(isinstance(p[f],str) and 0<len(p[f].strip())<=500,'请提供简短脱敏记录')
    for t in tasks.values():
        check(isinstance(t.get('contracts',[]),list) and all(ident(k) for k in t.get('contracts',[])),'契约编号错误')
    for t in tasks.values():
        for f in t['writes']:
            check(owners.setdefault(f.casefold(),t['module'])==t['module'],'文件归属冲突 '+f)
    for k,v in links.items():
        participants={v['provider'],*v['consumers']}
        related=[(key,t) for key,t in tasks.items() if t['module'] in participants]
        updated=p.get('links',{}).get(k) and v!=existing.get(k)
        if updated:check(any(t['module']==v['provider'] for _,t in related),'契约新增或修改需提供方参与')
        if related:
            check(set(v['tests'])<={f for _,t in related for f in t['tests']},'遗漏契约复测 '+k)
            for key,t in related:
                check(k in t.get('contracts',[]),'遗漏契约 '+k+' / '+key)
                if t['module']!=v['provider']:
                    for upstream,other in related:
                        if other['module']==v['provider']:
                            check(upstream in t['deps'],'消费者需依赖提供方 '+upstream)
        for t in tasks.values():
            if k in t.get('contracts',[]):check(t['module'] in participants,'契约参与方未登记')
    return {k:v['rule'] for k,v in links.items() if any(k in t.get('contracts',[]) for t in tasks.values())}

def trace(s,query=None):
    usage=summarize(s['usage'])['parts']
    attempts=defaultdict(list)
    for a in s['attempts'].values():attempts[a['rev'],a['task']].append(a)
    if s.get('repair'):
        x=s['repair']
        if not query or query in (x['ticket'],x['task'],x['sid']):
            yield dict(round='未登记',task=x['task'],module='未登记',refs=[],contracts=[],
                       ticket=x['ticket'],session=x['sid'],controller='未知',executorController='未知',
                       model=x['model'],planned='未知',tokens=usage.get(x['sid'],{}).get('total'),
                       writes=[],tests=[],status='外部返工',acceptance=s.get('external_gate','待核实'),
                       approval='',proof=None,human='')
    for r in reversed(s['rounds']):
        p=r['plan']
        for key,t in p['tasks'].items():
            for a in attempts[r['rev'],key] or [{}]:
                sid=a.get('sid','')
                record=dict(adoptedBy=a.get('adoptedBy'),version=r.get('versionId'),parent=r.get('parent'),rolledBack=r.get('rolledBack'),round='R'+str(r['rev']),task=key,module=t['module'],refs=t['refs'],
                    contracts=t.get('contracts',[]),ticket=a.get('ticket',''),session=sid,
                    controller=r.get('controller','未知'),executorController=a.get('controller','未知'),model=a.get('model','未知'),planned=t['model'],
                    costTicket=a.get('costTicket'),tokens=None if a.get('costTicket') else usage.get(sid,{}).get('total'),writes=t['writes'],tests=t['tests'],
                    status=a.get('state','未领取'),acceptance=r['state'],approval=r.get('approval',''),
                    proof=r.get('proof',{}).get('exit'),human=r.get('human',''))
                if not query or query in [key,*t['reads'],*t['writes'],*t['refs'],*record['contracts'],record['round'],record['module'],record['ticket'],sid,record['controller']]:
                    yield record

def lookup(s,logs,query):
    events=defaultdict(list)
    for seq,at,op,data in logs:
        if seq>s['seq']:continue
        d=json.loads(data)
        events[d['rev'],d.get('ticket','')].append([seq,op])
    for row in trace(s,query):
        n=row['round']
        if n.startswith('R'):
            rev=int(n[1:])
            r=s['rounds'][rev-1]
            a=s['attempts'].get(row['ticket'],{})
            files=a.get('proof',{}).get('files',{})
            row['changes']={f:dict(before=a.get('base',{}).get(f),after=files[f]) for f in row['writes'] if f in files}
            row['planHash']=r['hash']
            row['events']=sorted(events[rev,'']+(events[rev,row['ticket']] if row['ticket'] else []))
        yield row

def hints(root,mods):
    """Unconfirmed import edges from registered JS/TS files only."""
    owners={f:m for m,d in mods.items() for f in d['writes']}
    routes=defaultdict(set)
    for f,m in owners.items():
        try:
            path=local(root,f)
            if not path.is_file():
                yield [m,f,'—','工作区缺失或尚未合入']
                continue
            if path.suffix not in ('.js','.mjs','.ts','.jsx','.tsx','.cjs','.html'):continue
            if path.stat().st_size>262144:
                yield [m,f,'—','文件过大，未扫描']
                continue
            text=path.read_text(encoding='utf8')
            for route in set(re.findall(r'/api/[A-Za-z0-9_/-]+',text)):
                routes[route].add((m,f))
            for rel in set(re.findall(r'''(?:from\s+|import\s*\(?\s*|require\(\s*)["'](\.[^"'\n]+)["']''',text)):
                dest=posixpath.normpath(posixpath.join(posixpath.dirname(f),rel))
                target=owners.get(dest)
                if target!=m and target not in mods[m]['up']:
                    yield [m,f,target or dest,'静态引用待核实']
        except (OSError,ValueError):
            yield [m,f,'—','无法读取']


    for route,pairs in routes.items():
        for m,f in pairs:
            for target,_ in pairs:
                if target!=m and target not in mods[m]['up'] and m not in mods[target]['up'] and m<target:
                    yield [m,f,target,'共享路径 '+route+'，方向待核实']

def suggest(root,s,files):
    mods,_,_=catalog(s)
    hits=set(impact(s,files)['affected'])
    return sorted(line for line in hints(root,mods) if hits.intersection([line[0],line[2]]) or line[2] in files)

def export(s,root,tables,write,render):
    mods,links,_=catalog(s)
    from knowledge import states
    life=states(s)
    tables['生命周期']=[['模块','状态']]+[[m,v] for m,v in sorted(life.items())]
    write('architecture/LIFECYCLE.md',render(tables['生命周期']))
    arch=tables['架构'][:1]
    rows=list(trace(s))
    join=lambda items:','.join(sorted(items)) or '—'
    chain=[['轮次','需求','模块','任务','派单','会话','模型','执行','验收','写入','测试']]
    for x in rows:
        chain.append([x['round'],join(x['refs']),x['module'],x['task'],x['ticket'],x['session'],
                      x['model'],x['status'],x['acceptance'],join(x['writes']),join(x['tests'])])
    tables['追溯']=chain
    tables['契约']=[['编号','提供方','消费方','规则','必测']]+[
        [k,v['provider'],join(v['consumers']),v['rule'],join(v['tests'])] for k,v in links.items()]
    tables['待核实']=[['模块','文件','引用','状态'],*sorted(hints(root,mods))]
    write('TRACE.md',render(chain))

    req=[['轮次','状态','编号','内容','强制','任务']]
    decisions=[['轮次','状态','目标','决策说明','回退','计划总控']]
    diag=[['轮次','派单','状态','说明']]
    for r in s['rounds']:
        n='R'+str(r['rev'])
        p=r['plan']
        for k,v in p['requirements'].items():
            req.append([n,r['state'],k,v,'是' if k in p['hard'] else '',join(t for t,d in p['tasks'].items() if k in d['refs'])])
        decisions.append([n,r['state'],p['goal'],p.get('decision','未登记'),p.get('rollback','—'),r.get('controller','未知')])
        if p.get('incident'):diag.append([n,'—','登记',p['incident']])
        for k,t in p['tasks'].items():
            write('tasks/'+n+'/'+k+'.md',t['result']+'\n\n'+dump(t))
    for a in s['attempts'].values():
        if a['state'] not in ('执行中','复验通过','待复验'):
            diag.append(['R'+str(a['rev']),a['ticket'],a['state'],a.get('feedback','未知')])
    write('diagnostics/INDEX.md',render(diag))
    write('requirements/INDEX.md',render(req))
    write('requirements/PREFERENCES.md',dump(s['prefs']))
    write('architecture/DECISIONS.md',render(decisions))
    write('architecture/CONTRACTS.md',render(tables['契约']))
    write('architecture/REVIEW.md',render(tables['待核实']))
    write('RISKS.md',render(tables['风险'])+'\n\n'+render(diag))
    edges=[['提供方','下游','关系']]
    for m,d in sorted(mods.items()):
        if life.get(m)!='archived':arch.append([m,*[join(d[k]) for k in ('reads','writes','contracts','up')]])
        for up in sorted(d['up']):
            edges.append([up,m,join(k for k,v in links.items() if v['provider']==up and m in v['consumers'])])
        base='modules/'+m+'/'
        tasks=[chain[0]]+[row for row in chain[1:] if row[2]==m]
        rules=[tables['契约'][0]]+[row for row in tables['契约'][1:] if row[0] in d['contracts']]
        write(base+'README.md','## '+m+' · 已合入范围累计\n\n'+life[m]+'\n\n'+render([arch[0],[m,*[join(d[k]) for k in ('reads','writes','contracts','up')]]])+
              '\n\n影响范围 '+join(set(closure(mods,[m]))-{m})+'\n\n'+render(rules)+'\n\n## 按轮维护与当前任务\n\n'+render(tasks))
        write(base+'TESTS.md',join(d['tests']))
    tables['架构']=arch
    tables['依赖']=edges
    write('architecture/DEPENDENCIES.md',render(edges))
    write('architecture/DATAFLOW.md','已登记契约提供方与消费方。实际数据方向需结合规则判断。\n\n'+render(tables['契约']))
    for who in {a['sid'] for a in s.get('controllers',[])}|{s['controller'],*(a.get('controller') for a in s['attempts'].values()),*(r.get('controller') for r in s['rounds'])}-{None}:
        write('sessions/controller-'+sha(who.encode())[:16]+'/work.md','总控 '+who+'\n\n登记用量 '+str(summarize(s['usage'])['parts'].get(who,{}).get('total','未知'))+'\n\n'+render([decisions[0]]+[line for line in decisions[1:] if line[-1]==who])+'\n\n'+render([chain[0]]+[line for line,x in zip(chain[1:],rows) if x['executorController']==who]))
