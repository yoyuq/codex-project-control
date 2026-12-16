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
    if p.get('newProject') or p.get('unrelated'):r['reasons'].append('New or cross-project work')
    if size is None or size>24000:r['reasons'].append('Current window unknown or too long')
    if t.get('complexity')=='deep' or t.get('role')=='visual' or len(t['writes'])>2:r['reasons'].append('Independent project')
    if r['reasons']:r['route']='fresh'
    r['recentInput']=size
    return r

def packet(c,p):
    r=route(c,p)
    check(r['route']!='managed' and p.get('confirmed') is True,'Full management required or unconfirmed')
    t=next(iter(p['tasks'].values()))
    # Only fields selected for this module may cross the session boundary.
    refs=t.get('refs',[])
    req=p.get('requirements',{})
    check(isinstance(req,dict) and type(refs)==list and set(p.get('hard',[]))<=set(refs)<=set(req),'Hard constraint omitted or undefined')
    check(all(type(x)==str and x.strip() for x in [p['goal'],t['module'],*t['tests'],*(req[k] for k in refs)]),'Empty task description')
    check(type(t.get('reads',[]))==list and type(refs)==list,'Invalid path or reference')
    paths=t['writes']+t.get('reads',[])
    for k in paths:
        local(c.root,k)
        check(not k.lower().startswith('.workflow/'),'Management directory excluded')
    check(len(set(k.casefold() for k in paths))==len(paths),'Path conflict')
    code=dict(goal=p['goal'],module=t['module'],writes=t['writes'],reads=t.get('reads',[]),constraints={k:req[k] for k in refs},accept=t['tests'])
    note=light40.intent(t.get('role')=='visual')+'Use existing tools only in the specified directory. No external network, subagents, extra environments or Codex CLI. Do not edit tests. Verify independently, Summarize results and open issues. '
    msg=note+'Directory '+str(c.root)+'\n'+dump(code)
    check(len(msg.encode())<=4800,'Card too large, Reduce scope, Do not truncate')
    return dict(**r,body=msg,digest=sha(msg.encode()),bytes=len(msg.encode()),plan=sha(dump(p).encode()),fork_turns='none' if r['route']=='fresh' else None)

def delta(prev,end):
    check(end and end.get('model') and (not prev or prev.get('model')==end['model']),'Usage or model anomaly')
    d={k:end[k]-(prev or {}).get(k,0) for k in ('input','cached','output','total')}
    check(all(type(x)==int and x>=0 for x in d.values()) and d['cached']<=d['input'] and d['total']==d['input']+d['output'] and d['total']>0,'Inconsistent usage or duplicate window')
    return dict(**d,uncachedPlusOutput=d['total']-d['cached'])

def receipt(parent,sid,msg):
    check(parent!=sid and str(uuid.UUID(sid))==sid,'Invalid session ID')
    path=runner.session_file(sid)
    check(path,'Independent session missing')
    with path.open(encoding='utf8') as stream:
        meta=json.loads(next(stream))['payload']
        source=meta.get('source')
        spawn=source.get('subagent',{}).get('thread_spawn',{}) if isinstance(source,dict) else {}
        check(meta['id']==sid and spawn.get('parent_thread_id')==parent,'Parent session mismatch')
        prompts=[]
        for raw in stream:
            j=json.loads(raw);v=j.get('payload',{})
            if j.get('type')=='response_item' and v.get('role')=='user':
                prompts.extend(x['text'] for x in v['content'] if x.get('type')=='input_text')
    check(msg in prompts and not any(len(x)>12000 for x in prompts),'Missing original card or unrelated history')
    end=window(sid)
    return dict(sid=sid,promptHash=sha(msg.encode()),model=end['model'],usage=delta(None,end),authority=False)

