"""Local routing. No transcript export, session creation or authority."""
import os,json,uuid
from core import local,dump,sha,check
import light40,runner

def window(sid):
    if not sid:return None
    model,mode,u=runner.native(sid,None)
    if not u:return None
    return dict(model=model,total=u['total_tokens'],input=u['input_tokens'],cached=u['cached_input_tokens'],output=u['output_tokens'])

def recent_size():
    sid=os.environ.get('CODEX_THREAD_ID')
    if not sid:return None
    f=runner.session_file(sid)
    if not f:return None
    with f.open('rb') as stream:
        for raw in runner.reverse_events(stream):
            if b'token_count' not in raw:continue
            v=json.loads(raw).get('payload',{})
            if v.get('type')=='token_count':
                n=((v.get('info') or {}).get('last_token_usage') or {}).get('input_tokens')
                if type(n)==int and n>0:return n
    return None

def route(c,p):
    r=light40.route(c,p)
    if r['route']=='managed':return r
    size=recent_size()
    t=next(iter(p['tasks'].values()))
    if p.get('newProject') or p.get('unrelated'):r['reasons'].append('跨项目或全新项目')
    if size is None or size>24000:r['reasons'].append('当前窗口未知或过长')
    if t.get('complexity')=='deep' or t.get('role')=='visual' or len(t['writes'])>2:r['reasons'].append('独立工程')
    if r['reasons']:r['route']='fresh'
    r['recentInput']=size
    return r

def packet(c,p):
    r=route(c,p)
    check(r['route']!='managed' and p.get('confirmed') is True,'需完整管理流程或尚未确认')
    t=next(iter(p['tasks'].values()))
    # Only fields selected for this module may cross the session boundary.
    refs=t.get('refs',[])
    req=p.get('requirements',{})
    check(isinstance(req,dict) and type(refs)==list and set(p.get('hard',[]))<=set(refs)<=set(req),'遗漏强约束或缺少定义')
    check(all(type(x)==str and x.strip() for x in [p['goal'],t['module'],*t['tests'],*(req[k] for k in refs)]),'任务说明为空')
    check(type(t.get('reads',[]))==list and type(refs)==list,'路径或引用错误')
    paths=t['writes']+t.get('reads',[])
    for k in paths:
        local(c.root,k)
        check(not k.lower().startswith('.workflow/'),'管理目录不可派单')
    check(len(set(k.casefold() for k in paths))==len(paths),'路径冲突')
    code=dict(goal=p['goal'],module=t['module'],writes=t['writes'],reads=t.get('reads',[]),constraints={k:req[k] for k in refs},accept=t['tests'])
    note=light40.intent(t.get('role')=='visual')+'仅在指定目录使用已有工具。禁外网、子代理、额外沙盒及 Codex CLI。不得改测试。自行验证，简报结果与未决问题。'
    msg=note+'目录 '+str(c.root)+'\n'+dump(code)
    check(len(msg.encode())<=4800,'卡片超限，需缩小范围，不可截断')
    return dict(**r,body=msg,digest=sha(msg.encode()),bytes=len(msg.encode()),plan=sha(dump(p).encode()),fork_turns='none' if r['route']=='fresh' else None)

def delta(prev,end):
    check(end and end.get('model') and (not prev or prev.get('model')==end['model']),'计量或模型异常')
    d={k:end[k]-(prev or {}).get(k,0) for k in ('input','cached','output','total')}
    check(all(type(x)==int and x>=0 for x in d.values()) and d['cached']<=d['input'] and d['total']==d['input']+d['output'] and d['total']>0,'用量不守恒或窗口重复')
    return dict(**d,uncachedPlusOutput=d['total']-d['cached'])

def receipt(parent,sid,msg):
    check(parent!=sid and str(uuid.UUID(sid))==sid,'会话标识错误')
    path=runner.session_file(sid)
    check(path,'缺少独立会话')
    with path.open(encoding='utf8') as stream:
        meta=json.loads(next(stream))['payload']
        source=meta.get('source')
        spawn=source.get('subagent',{}).get('thread_spawn',{}) if isinstance(source,dict) else {}
        check(meta['id']==sid and spawn.get('parent_thread_id')==parent,'父会话不符')
        prompts=[]
        for raw in stream:
            j=json.loads(raw);v=j.get('payload',{})
            if j.get('type')=='response_item' and v.get('role')=='user':
                prompts.extend(x['text'] for x in v['content'] if x.get('type')=='input_text')
    check(msg in prompts and not any(len(x)>12000 for x in prompts),'缺少原始卡片或混入长历史')
    end=window(sid)
    return dict(sid=sid,promptHash=sha(msg.encode()),model=end['model'],usage=delta(None,end),authority=False)

