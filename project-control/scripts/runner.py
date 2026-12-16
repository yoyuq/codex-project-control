"""Only new isolated threads. Never reload or auto-resend a lost receipt."""
from core import *
LIGHT=['--disable','apps','--disable','plugins','--disable','shell_tool','--disable','multi_agent']

def session_file(sid):
    if not sid:return None
    sid=str(uuid.UUID(sid))
    base=Path(os.getenv('CODEX_HOME',Path.home()/'.codex'))/'sessions'
    created=uuid.UUID(sid)
    dates=[datetime.date.today()]
    if created.version==7:
        try:dates.append(datetime.date.fromtimestamp((created.int>>80)/1000))
        except (ValueError,OSError,OverflowError):pass
    for stamp0 in dict.fromkeys(d+datetime.timedelta(days=i) for d in dates for i in (0,-1,1)):
        for p in (base/stamp0.strftime('%Y/%m/%d')).glob('*'+sid+'.jsonl'):
            return p

def reverse_events(stream,chunk=65536):
    # Work in bytes so a split UTF-8 sequence cannot corrupt an event.
    end=stream.seek(0,2)
    tail=b''
    while end:
        size=min(end,chunk)
        end-=size
        stream.seek(end)
        block=stream.read(size)
        check(len(block)==size,'Native record changed, Check again')
        parts=(block+tail).split(b'\n')
        tail=parts[0]
        for line in reversed(parts[1:]):
            if line.strip():yield line
    if tail.strip():yield tail

def counters(stream):
    context=None
    usage=None
    for line in reverse_events(stream):
        if b'"turn_context"' not in line and b'"token_count"' not in line:continue
        j=json.loads(line);v=j.get('payload',{})
        if context is None and j.get('type')=='turn_context':context=v
        if usage is None and v.get('type')=='token_count' and v.get('info'):
            usage=v['info'].get('total_token_usage')
            check(isinstance(usage,dict),'Native total missing')
        if context is not None and usage is not None:break
    context=context or {}
    return context.get('model'),context.get('sandbox_policy',{}).get('type'),usage

def native(sid,cwd):
    p=session_file(sid)
    if not p:return None,None,None
    with p.open('rb') as stream:return counters(stream)

def execute_group(project,h,epoch):
    return execute(project,None,h,epoch)

def execute(project,key,h,epoch):
    snapshot=project.read()
    if key and snapshot['rounds'][-1]['plan']['tasks'][key]['model']=='local':
        return __import__('lifecycle').execute(project,key,h,epoch)
    raise ValueError('RC41 Isolated launch forbidden CLI, Use approved native path')
